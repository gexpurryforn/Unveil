"""Shared inbound-mail pipeline (M8, spec §5.4-§5.7).

Used by BOTH mailbox paths — per-user connections and the legacy
operator env-var mailbox — so the privacy rules hold everywhere:

- Linking is owner-scoped and evidence-based: a subject reply token
  (``[UVR-<token>]``, RFC2047-decoded) or Message-ID threading against a
  stored ``SubmissionAttempt.delivery_ref``. Sender address or subject
  content alone NEVER links.
- Unlinkable mail is the caller's to drop: this module persists nothing
  for it (spec §5.5 — "do not store unrelated correspondence").
- Persistence stores classification + confidence + a redacted snippet
  (≤500 chars; emails and phone-like digit sequences scrubbed) + message
  id + UID provenance. Raw bodies and attachments are never stored.
- Automatic state transitions fire ONLY for ``confidence == "high"``
  (spec §5.6, owner-confirmed); ``removal_confirmed`` maps to
  BROKER_CLAIMS_REMOVED — an email alone never establishes
  VERIFIED_REMOVED.
- ``enqueue_mailbox_poll`` is guarded against duplicate pending jobs.
"""

import dataclasses
import logging
import re
import uuid

from django.db.models import Q
from django.utils import timezone

from core.lifecycle import can_transition, transition
from core.models import (
    InboundMessage,
    RemovalRequest,
    ScheduledJob,
    SubmissionAttempt,
)

from .classify import classify

logger = logging.getLogger(__name__)

# Reply-token pattern embedded in outbound subjects: [UVR-<token>].
TOKEN_RE = re.compile(r"\[UVR-([A-Za-z0-9_\-]+)\]")

# classification -> lifecycle state (M5 map, unchanged; owner-confirmed
# that email alone reaches no state past BROKER_CLAIMS_REMOVED).
TRANSITION_MAP = {
    "auto_ack": "ACKNOWLEDGED",
    "rejected": "DENIED",
    "identity_verification_required": "NEEDS_USER",
    "info_requested": "NEEDS_USER",
    "processing": "PROCESSING",
    "removal_confirmed": "BROKER_CLAIMS_REMOVED",
}

OVERSIZED_SNIPPET = "Message exceeds retrieval size limit; not stored."

_SNIPPET_LIMIT = 500


@dataclasses.dataclass
class PollStats:
    """Counters for one poll pass (logged, never persisted)."""

    fetched: int = 0
    linked: int = 0
    dropped_unlinked: int = 0
    persisted: int = 0
    transitions: int = 0
    oversized: int = 0


def _subject_text(message) -> str:
    """Subject as plain text, decoding RFC2047 encoded words.

    Header-only messages from the production client are parsed with the
    legacy parser, so an encoded-word subject arrives raw; brokers
    routinely encode subjects, and the token must still match.
    """
    if message is None:
        return ""
    try:
        raw = message.get("Subject", "")
    except Exception:
        return ""
    if raw is None:
        return ""
    text = raw if isinstance(raw, str) else str(raw)
    if "=?" not in text:
        return text
    try:
        from email.header import decode_header

        parts = []
        for chunk, enc in decode_header(text):
            if isinstance(chunk, bytes):
                parts.append(chunk.decode(enc or "utf-8", errors="replace"))
            else:
                parts.append(chunk)
        return "".join(parts)
    except Exception:
        return text


def _owner_ok(req, owner) -> bool:
    return owner is None or req.profile.owner_id == owner.id


# Bounded thread inspection (adversarial review fix #2): In-Reply-To and
# References are attacker-controllable, and every token examined becomes
# a DB lookup. The direct parent is In-Reply-To (usually one token) or
# the LAST token of References, so we inspect the HEAD of In-Reply-To and
# the TAIL of References, capping each header at
# MAX_THREAD_TOKENS_PER_HEADER tokens and tail-truncating each raw value
# to MAX_REF_HEADER_CHARS. Parents beyond the window are not examined —
# real broker reply chains are short, and the subject token remains the
# primary link. (delivery_ref is also indexed — migration 0022.)
MAX_THREAD_TOKENS_PER_HEADER = 10
MAX_REF_HEADER_CHARS = 2000


def _thread_tokens(message):
    """Bounded threading tokens: In-Reply-To head + References tail."""
    if message is None:
        return []
    try:
        irl = str(message.get("In-Reply-To", "") or "")[-MAX_REF_HEADER_CHARS:]
        refs = str(message.get("References", "") or "")[-MAX_REF_HEADER_CHARS:]
    except Exception:
        return []
    tokens = irl.split()[:MAX_THREAD_TOKENS_PER_HEADER]
    tokens += refs.split()[-MAX_THREAD_TOKENS_PER_HEADER:]
    return tokens


def link_message(message, owner=None):
    """Link an inbound message to a RemovalRequest, or None.

    Evidence order (M5 logic, M8 hardening — fixes the undefined
    ``_TOKEN_RE`` latent NameError by defining TOKEN_RE here):

    1. Subject reply token ``[UVR-<token>]`` (RFC2047-decoded) →
       ``RemovalRequest.reply_token``.
    2. ``In-Reply-To``/``References`` tokens (bounded window, see
       ``_thread_tokens``) → ``SubmissionAttempt.delivery_ref``.

    Owner-scoped: when ``owner`` is given, only that owner's requests can
    match. A token/threading hit that belongs to someone else falls
    through and ultimately yields None — sender address or subject prose
    alone never links.
    """
    subject = _subject_text(message)
    match = TOKEN_RE.search(subject)
    if match:
        try:
            req = RemovalRequest.objects.get(reply_token=match.group(1))
        except RemovalRequest.DoesNotExist:
            req = None
        if req is not None and _owner_ok(req, owner):
            return req

    for token in _thread_tokens(message):
        token = token.strip("<>")
        if not token:
            continue
        # delivery_ref may be stored with or without angle brackets
        # (Django's make_msgid includes them); normalize both forms so
        # threading matching actually works. M5's stripped-token-only
        # lookup could never match its own bracketed storage — a latent
        # mismatch no test exercised; pinned by test_mail_pipeline.
        #
        # M9 B-3: delivery_ref is NOT unique. The old unordered .first()
        # on the global query could pick another user's attempt and
        # silently fail to link the legitimate reply (integrity, not
        # exposure — the owner post-filter prevented leaks). The owner
        # scope is now enforced in SQL and the pick is deterministic.
        qs = SubmissionAttempt.objects.filter(
            Q(delivery_ref=token) | Q(delivery_ref=f"<{token}>")
        )
        if owner is not None:
            qs = qs.filter(removal_request__profile__owner=owner)
        attempt = qs.order_by("id").first()
        if attempt is None:
            continue
        req = attempt.removal_request
        if _owner_ok(req, owner):
            return req
    return None


def gate_transition(request, classification, confidence):
    """Return the target state, or None.

    None unless ``confidence == "high"`` (spec §5.6): medium/low are
    recorded for review but never auto-transition. Then the fixed
    TRANSITION_MAP, then the lifecycle legality check.
    """
    if confidence != "high":
        return None
    target = TRANSITION_MAP.get(classification)
    if target is None:
        return None
    if not can_transition(request.state, target):
        return None
    return target


def persist_inbound(message, *, request, connection=None, uid="", uid_validity=""):
    """Classify, dedupe, persist, and (high-confidence only) transition.

    Returns the InboundMessage row, or None when the message duplicates an
    already-persisted one for the same (connection, message_id) scope.
    Raw bodies are never stored; the snippet is redacted and ≤500 chars.
    """
    classification, confidence, snippet = classify(message)
    if message is not None:
        try:
            message_id = str(message.get("Message-ID", "") or "")[:255]
        except Exception:
            message_id = ""
    else:
        message_id = ""

    if message_id:
        existing = InboundMessage.objects.filter(message_id=message_id)
        if connection is not None:
            existing = existing.filter(mailbox_connection=connection)
        else:
            existing = existing.filter(mailbox_connection__isnull=True)
        if existing.exists():
            return None

    row = InboundMessage.objects.create(
        removal_request=request,
        mailbox_connection=connection,
        classification=classification,
        confidence=confidence,
        snippet=snippet[:_SNIPPET_LIMIT],
        message_id=message_id,
        source_uid=uid,
        uid_validity=uid_validity,
    )

    target = gate_transition(request, classification, confidence)
    if target is not None:
        current = request.state
        transition(request, target, actor=None, now=timezone.now())
        logger.info(
            "request %s: %s -> %s via email (%s)",
            request.pk, current, target, classification,
        )
    return row


def persist_oversized(*, request, connection=None, uid="", uid_validity=""):
    """Persist the linked-but-oversized marker row (spec §5.4).

    The mail IS relevant (it linked), but its body never crossed the wire.
    Recorded as ambiguous/low so it surfaces for review without driving
    any state change.
    """
    return InboundMessage.objects.create(
        removal_request=request,
        mailbox_connection=connection,
        classification="ambiguous",
        confidence="low",
        snippet=OVERSIZED_SNIPPET,
        source_uid=uid,
        uid_validity=uid_validity,
    )


def enqueue_mailbox_poll(connection, *, run_at=None, dedupe_key=None, exclude_job=None):
    """Enqueue an email_poll job for a connection; guarded, idempotent.

    Returns False (creating nothing) when a pending/running job for this
    connection already exists: transient-failed jobs retry the SAME row
    via scheduler backoff, so a second job would double-schedule; and the
    unique dedupe key (derived from the successor's run window by the
    caller, or a uuid here) prevents the stall-collision a coarse time
    bucket would cause.

    ``exclude_job`` omits the currently-executing job from the guard —
    a running handler rescheduling its own successor must not see itself.
    """
    queued = ScheduledJob.objects.filter(
        job_type="email_poll",
        status__in=[ScheduledJob.Status.PENDING, ScheduledJob.Status.RUNNING],
        payload__connection_id=connection.pk,
    )
    if exclude_job is not None:
        queued = queued.exclude(pk=exclude_job.pk)
    if queued.exists():
        return False
    ScheduledJob.objects.create_dedupe(
        job_type="email_poll",
        payload={"connection_id": connection.pk},
        dedupe_key=dedupe_key or f"mailpoll:{connection.pk}:{uuid.uuid4().hex[:12]}",
        run_at=run_at or timezone.now(),
        owner=connection.user,
    )
    return True
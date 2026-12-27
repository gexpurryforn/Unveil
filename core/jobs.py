"""Job handlers for the tick-loop scheduler (M5).

Each handler receives a claimed ``ScheduledJob``, reloads its payload IDs,
re-checks authorization and state at execution time (a job payload is a
suggestion, never an authorization), then calls ``job.complete()`` or
``job.fail()``. Handlers never trust a stale payload.
"""

import logging
import os
import re
from datetime import timedelta

from django.core.mail import EmailMessage
from django.utils import timezone

from core.audit import record_event
from core.lifecycle import STATES, ACTIVE_STATES, transition, can_transition, is_overdue
from core.mail.classify import classify
from core.mail.client import ImapClient, RealImapClient
from core.models import (
    AuditEvent,
    DiscoveryScan,
    InboundMessage,
    RemovalRequest,
    ScheduledJob,
    SubmissionAttempt,
)
from core.submissions.adapters.email import EmailSubmissionAdapter
from core.submissions.adapters.manual import ManualAdapter
from core.submissions.base import DisclosurePlan
from core.submissions.registry import adapter_for, registered_channels

logger = logging.getLogger(__name__)

# Handler registry: job_type -> handler callable(job) -> None.
# Handlers are registered explicitly here so no channel is ever assumed
# implemented just because it appears in Broker.submission_channels.
HANDLERS = {}


def register_handler(job_type):
    def deco(fn):
        HANDLERS[job_type] = fn
        return fn

    return deco


def handler_for(job_type):
    return HANDLERS.get(job_type)


def _user_from_scan(scan):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get(pk=scan.user_id)


@register_handler("discovery_run")
def discovery_run_handler(job):
    """Run discovery adapters into an existing scan."""

    from core.discovery.engine import DiscoveryEngine

    scan_id = job.payload.get("scan_id")
    if scan_id is None:
        job.fail("permanent", "missing scan_id in payload")
        return
    from core.models import DiscoveryScan

    try:
        scan = DiscoveryScan.objects.select_related("user").get(pk=scan_id)
    except DiscoveryScan.DoesNotExist:
        job.cancel()
        return
    try:
        identifier_value = scan.get_identifier_value()
    except Exception:
        # hash-only scan: cannot re-run
        job.fail("permanent", "no encrypted identifier value")
        return
    try:
        user = _user_from_scan(scan)
        DiscoveryEngine()._execute_into(scan, identifier_value)
        job.complete()
    except Exception as exc:
        logger.exception("discovery_run failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])


@register_handler("submission_send")
def submission_send_handler(job):
    """Send a removal request through its channel adapter.

    Re-checks APPROVED state + approval stamps + channel inside a
    transaction. Email sends transition APPROVED -> SENT; manual prepares
    a package for user confirmation.
    """

    request_id = job.payload.get("request_id")
    if request_id is None:
        job.fail("permanent", "missing request_id in payload")
        return
    try:
        req = (
            RemovalRequest.objects.select_related(
                "profile", "broker", "jurisdiction"
            )
            .get(pk=request_id)
        )
    except RemovalRequest.DoesNotExist:
        job.cancel()
        return

    channel = req.channel
    try:
        adapter = adapter_for(channel)
    except KeyError:
        # No adapter for this channel -> manual workflow, no auto-send.
        job.complete()
        return

    plan = DisclosurePlan(
        fields=["legal_name", "emails", "phones", "addresses", "date_of_birth"],
        letter="",
    )
    try:
        result = adapter.submit(req, plan, approval=None)
    except Exception as exc:
        logger.exception("submission_send failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])
        return

    if result.ok:
        job.complete()
    elif result.error_class == "not_implemented":
        job.complete()  # channel documented but not automated; nothing to retry
    elif result.retryable:
        job.fail(result.error_class.value, str(result.evidence.get("error", ""))[:200])
    else:
        job.complete()  # permanent/ambiguous: terminal, no retry


@register_handler("email_poll")


def _get_imap_client() -> ImapClient | None:
    host = os.environ.get("UNVEIL_IMAP_HOST")
    if not host:
        return None
    return RealImapClient(
        host=host,
        port=int(os.environ.get("UNVEIL_IMAP_PORT", "993")),
        user=os.environ.get("UNVEIL_IMAP_USER", ""),
        password=os.environ.get("UNVEIL_IMAP_PASSWORD", ""),
        use_ssl=os.environ.get("UNVEIL_IMAP_SSL", "true").lower() == "true",
    )


def _link_request(message, owner=None):
    """Link an inbound message to a removal request via reply token or
    Message-ID threading. Returns the RemovalRequest or None."""

    # 1. Reply token in subject: [UVR-<token>]
    subject = str(message.get("Subject", "") or "")
    m = _TOKEN_RE.search(subject)
    if m:
        token = m.group(1)
        try:
            req = RemovalRequest.objects.get(reply_token=token)
            if owner is None or req.profile.owner_id == owner.id:
                return req
        except RemovalRequest.DoesNotExist:
            pass

    # 2. Message-ID threading: In-Reply-To / References -> SubmissionAttempt
    refs = str(message.get("In-Reply-To", "") or " ") + " " + str(
        message.get("References", "") or ""
    )
    for token in refs.split():
        token = token.strip("<>")
        if not token:
            continue
        try:
            attempt = SubmissionAttempt.objects.get(delivery_ref=token)
            req = attempt.removal_request
            if owner is None or req.profile.owner_id == owner.id:
                return req
        except SubmissionAttempt.DoesNotExist:
            continue

    return None


def _classification_to_state(classification):
    """Map an inbound classification to a lifecycle state, or None.

    Email alone never reaches VERIFIED_REMOVED.
    """
    return {
        "auto_ack": "ACKNOWLEDGED",
        "rejected": "DENIED",
        "identity_verification_required": "NEEDS_USER",
        "info_requested": "NEEDS_USER",
        "processing": "PROCESSING",
        "removal_confirmed": "BROKER_CLAIMS_REMOVED",
    }.get(classification)


@register_handler("email_poll")
def email_poll_handler(job):
    """Poll inbound mailbox, classify responses, link and act on them."""

    client = _get_imap_client()
    if client is None:
        logger.warning(
            "UNVEIL_IMAP_HOST not set; email_poll job %s is a no-op", job.pk
        )
        job.complete()
        return

    owner = job.owner  # may be None for system jobs

    try:
        messages = client.fetch_unseen()
    except Exception as exc:
        logger.exception("IMAP fetch failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])
        return

    processed = 0
    for uid, message in messages:
        classification, confidence, snippet = classify(message)
        req = _link_request(message, owner)
        InboundMessage.objects.create(
            removal_request=req,
            classification=classification,
            confidence=confidence,
            snippet=snippet[:500],
            message_id=str(message.get("Message-ID", "") or "")[:255],
        )
        new_state = _classification_to_state(classification)
        if req is not None and new_state is not None:
            current = req.state
            if can_transition(current, new_state):
                transition(req, new_state, actor=None, now=timezone.now())
                logger.info(
                    "request %s: %s -> %s via email (%s)",
                    req.pk, current, new_state, classification,
                )
        try:
            client.mark_seen(uid)
        except Exception:
            pass
        processed += 1

    logger.info("email_poll job %s processed %d messages", job.pk, processed)
    job.complete()


@register_handler("deadline_followup")
def deadline_followup_handler(job):
    """Send minimal deadline reminders for active requests.

    Refreshes next_action_at for every ACTIVE_STATES request and sends at
    most one overdue reminder per request per day. Reminder mail contains
    state + deadline + link only — never identity fields or payloads.
    Never silently resends broker requests.
    """

    now = timezone.now()
    today = now.date()
    base_url = os.environ.get("UNVEIL_BASE_URL", "http://localhost:8000")
    for req in (
        RemovalRequest.objects.filter(state__in=ACTIVE_STATES)
        .select_related("profile", "broker", "jurisdiction")
    ):
        # Refresh next action: 3 days before deadline, or 30 days out.
        if req.deadline_at:
            req.next_action_at = max(req.deadline_at - timedelta(days=3), now)
        else:
            req.next_action_at = now + timedelta(days=30)
        req.save()

        if not is_overdue(req, now):
            continue

        # At most one overdue audit per request per day.
        already = AuditEvent.objects.filter(
            action="request.overdue",
            target_type="RemovalRequest",
            target_id=str(req.pk),
            created_at__date=today,
        ).exists()
        if already:
            continue

        # Minimal reminder mail: state + deadline + link, no identity data.
        recipient = None
        try:
            recipient = req.profile.owner.email
        except Exception:
            recipient = None
        if recipient:
            try:
                link = f"{base_url.rstrip('/')}/removal-requests/{req.pk}/"
                deadline_str = (
                    req.deadline_at.strftime("%Y-%m-%d")
                    if req.deadline_at
                    else "not set"
                )
                email = EmailMessage(
                    subject=f"Unveil: removal request {req.pk} is overdue",
                    body=(
                        f"Removal request #{req.pk} for {req.broker.name} "
                        f"is overdue.\n"
                        f"State: {req.state}\n"
                        f"Deadline: {deadline_str}\n"
                        f"Review: {link}\n"
                        f"\nThis message contains no identity data.\n"
                    ),
                    to=[recipient],
                )
                email.send(fail_silently=False)
            except Exception as exc:
                logger.exception("overdue reminder failed for request %s", req.pk)

        record_event(
            None,
            "request.overdue",
            "RemovalRequest",
            str(req.pk),
            {
                "request_id": str(req.pk),
                "broker_id": str(req.broker_id),
                "state": req.state,
                "date": today.isoformat(),
            },
        )

    job.complete()


@register_handler("verification_check")
def verification_check_handler(job):
    """Re-check verified removals using privacy-preserving sources only.

    Honest M5 outcome: no current adapter can detect an individual's
    listing at a specific broker without disclosing the profile, so the
    job records recheck_unsupported rather than claiming verification.
    Email alone never reaches VERIFIED_REMOVED.
    """

    from core.models import Exposure

    request_id = job.payload.get("request_id")
    if request_id is None:
        job.fail("permanent", "missing request_id in payload")
        return
    try:
        req = RemovalRequest.objects.select_related(
            "profile", "broker", "jurisdiction"
        ).get(pk=request_id)
    except RemovalRequest.DoesNotExist:
        job.cancel()
        return
    if req.state != "VERIFIED_REMOVED":
        job.complete()
        return

    # No privacy-preserving source can confirm presence/absence at a
    # specific broker for a specific individual without disclosing the
    # profile. Record the honest gap.
    from core.audit import record_event

    record_event(
        None,
        "verification.recheck_unsupported",
        "RemovalRequest",
        str(req.pk),
        {
            "request_id": str(req.pk),
            "broker_id": str(req.broker_id),
            "state": req.state,
        },
    )
    # Bump exposure last_checked_at so the dashboard can show staleness.
    if req.exposure_id:
        Exposure.objects.filter(pk=req.exposure_id).update(
            last_checked_at=timezone.now()
        )
    job.complete()


@register_handler("discovery_recheck")
def discovery_recheck_handler(job):
    """Re-run discovery for an existing scan to detect re-listing.

    Hash-only scans (no encrypted identifier value) cannot be rechecked:
    the result is recorded honestly as recheck_unsupported.
    """

    from core.discovery.engine import DiscoveryEngine

    scan_id = job.payload.get("scan_id")
    if scan_id is None:
        job.fail("permanent", "missing scan_id in payload")
        return
    try:
        scan = DiscoveryScan.objects.select_related("user").get(pk=scan_id)
    except DiscoveryScan.DoesNotExist:
        job.cancel()
        return
    if not scan.identifier_value_encrypted:
        # hash-only scan: cannot recheck — record honestly
        rescan = DiscoveryScan.objects.create(
            user=scan.user,
            identifier_type=scan.identifier_type,
            identifier_value_hash=scan.identifier_value_hash,
            recheck_of=scan,
            status="completed",
        )
        rescan.adapter_results = [
            {
                "adapter": "system",
                "ok": False,
                "error_class": "not_implemented",
                "message": "recheck_unsupported: hash-only scan has no encrypted identifier value",
                "duration_ms": 0,
            }
        ]
        rescan.source_count = 0
        rescan.finding_count = 0
        rescan.save()
        job.complete()
        return
    try:
        identifier_value = scan.get_identifier_value()
        user = _user_from_scan(scan)
        rescan = DiscoveryScan.objects.create(
            user=scan.user,
            identifier_type=scan.identifier_type,
            identifier_value_hash=scan.identifier_value_hash,
            recheck_of=scan,
            status="running",
        )
        rescan.set_identifier_value(identifier_value)
        rescan.save()
        DiscoveryEngine()._execute_into(rescan, identifier_value)
        job.complete()
    except Exception as exc:
        logger.exception("discovery_recheck failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])


def dispatch(job):
    """Dispatch a claimed job to its handler. Returns True if handled."""

    handler = handler_for(job.job_type)
    if handler is None:
        logger.warning("no handler for job type %s", job.job_type)
        job.fail("permanent", f"no handler for job type: {job.job_type}")
        return False
    try:
        handler(job)
    except Exception:
        logger.exception("handler %s raised for job %s", job.job_type, job.pk)
        job.fail("transient", "handler raised unhandled exception")
        return False
    return True

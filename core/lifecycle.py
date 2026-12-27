"""Removal-request lifecycle: states, legal transitions, deadlines.

Core invariant (from prior-art research): submission, broker replies,
broker-claimed removal, and independently verified removal are distinct
states. ``VERIFIED_REMOVED`` demands an explicit re-check (``verified=True``
from a plausible state) — there is no shortcut from ``sent``. Re-sends
after denial/reappearance must pass through ``APPROVED`` again: approval
is the authorization gate for every submission.

Follow-up policy (``next_action_at``, set on entry to SENT):
- sourced deadline → reminder 3 days before the deadline;
- unsourced jurisdiction (deadline unknown) → generic 30-day cadence.
The 30 days is Unveil policy, never presented as a legal deadline.

Actor contract: callers exposing transitions through views MUST pass
``actor=<requesting user>`` (ownership check + audit emission).
``actor=None`` is internal/test use only and skips both.
``Jurisdiction.extension_days`` is informational (a lawful extension
window); overdue reminders judge at ``deadline_days``.
"""

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from .audit import record_event
from .holidays import holidays_for

STATES = [
    "DRAFT",
    "APPROVED",
    "SENT",
    "ACKNOWLEDGED",
    "PROCESSING",
    "NEEDS_USER",
    "DENIED",
    "BROKER_CLAIMS_REMOVED",
    "VERIFIED_REMOVED",
    "REAPPEARED",
    "CLOSED_NO_MATCH",
    "WITHDRAWN",
]

ALLOWED_TRANSITIONS = {
    "DRAFT": {"APPROVED", "WITHDRAWN"},
    "APPROVED": {"SENT", "WITHDRAWN"},
    "SENT": {
        "ACKNOWLEDGED",
        "PROCESSING",
        "NEEDS_USER",
        "DENIED",
        "BROKER_CLAIMS_REMOVED",
        "CLOSED_NO_MATCH",
        "WITHDRAWN",
    },
    "ACKNOWLEDGED": {
        "PROCESSING",
        "NEEDS_USER",
        "DENIED",
        "BROKER_CLAIMS_REMOVED",
        "VERIFIED_REMOVED",
        "WITHDRAWN",
    },
    "PROCESSING": {
        "NEEDS_USER",
        "DENIED",
        "BROKER_CLAIMS_REMOVED",
        "VERIFIED_REMOVED",
        "CLOSED_NO_MATCH",
        "WITHDRAWN",
    },
    "NEEDS_USER": {"PROCESSING", "WITHDRAWN"},
    "DENIED": {"APPROVED", "WITHDRAWN"},
    "BROKER_CLAIMS_REMOVED": {"VERIFIED_REMOVED", "REAPPEARED"},
    "VERIFIED_REMOVED": {"REAPPEARED"},
    "REAPPEARED": {"APPROVED", "WITHDRAWN"},
    "CLOSED_NO_MATCH": set(),
    "WITHDRAWN": set(),
}

VERIFIABLE_FROM = {"ACKNOWLEDGED", "PROCESSING", "BROKER_CLAIMS_REMOVED"}
OVERDUE_STATES = {"SENT", "ACKNOWLEDGED", "PROCESSING"}
# States in which a removal effort for (profile, broker) is still live:
# a new APPROVED effort for the same pair is not allowed while one exists.
# DRAFT is not live (many drafts may coexist); DENIED, REAPPEARED and the
# terminal states are closed efforts.
ACTIVE_STATES = {
    "APPROVED",
    "SENT",
    "ACKNOWLEDGED",
    "PROCESSING",
    "NEEDS_USER",
    "BROKER_CLAIMS_REMOVED",
}
FOLLOWUP_CADENCE_DAYS = 30
REMINDER_LEAD_DAYS = 3


class InvalidTransition(Exception):
    pass


def can_transition(current, new):
    return new in ALLOWED_TRANSITIONS.get(current, set())


def _add_deadline_days(sent_at, days, unit, holiday_calendar=""):
    if unit != "working":
        return sent_at + timedelta(days=days)
    # Working days: Mon–Fri (plus jurisdiction holidays when a calendar
    # is configured, e.g. NZ national observed dates 2026–2027),
    # request day itself not counted.
    from .holidays import holidays_for

    current = sent_at
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5 and current.date() not in holidays_for(
            holiday_calendar, current.year
        ):
            remaining -= 1
    return current


def compute_deadline(sent_at, jurisdiction):
    """Deadline from jurisdiction data; None when the law is unsourced.

    Honors ``deadline_unit``: ``calendar`` adds timedelta days;
    ``working`` adds Mon–Fri business days (holidays unmodeled).
    """
    if sent_at is None or jurisdiction is None:
        return None
    days = getattr(jurisdiction, "deadline_days", None)
    if days is None:
        return None
    unit = getattr(jurisdiction, "deadline_unit", "calendar") or "calendar"
    calendar = getattr(jurisdiction, "holiday_calendar", "") or ""
    return _add_deadline_days(sent_at, days, unit, calendar)


def is_overdue(request, now):
    deadline = getattr(request, "deadline_at", None)
    if deadline is None or request.state not in OVERDUE_STATES:
        return False
    return now > deadline


def _check_actor(request, actor):
    if actor is None:
        return
    actor_id = getattr(actor, "pk", actor)
    if request.profile.owner_id != actor_id:
        raise PermissionDenied("removal request belongs to another user")


def transition(
    request,
    new_state,
    *,
    verified=False,
    actor=None,
    now=None,
    evidence_type=None,
    evidence_ref=None,
):
    now = now or timezone.now()
    current = request.state
    if actor is not None:
        _check_actor(request, actor)
    if new_state not in STATES:
        raise InvalidTransition(f"unknown state: {new_state}")
    if new_state == "VERIFIED_REMOVED":
        if not verified or current not in VERIFIABLE_FROM:
            raise InvalidTransition(
                "verified removal requires an explicit re-check"
            )
        if not evidence_type or not evidence_ref:
            raise InvalidTransition(
                "verified removal requires evidence: evidence_type and "
                "evidence_ref must be provided"
            )
        if not can_transition(current, new_state):
            raise InvalidTransition(f"{current} -> {new_state} is not allowed")
    elif not can_transition(current, new_state):
        raise InvalidTransition(f"{current} -> {new_state} is not allowed")

    if new_state == "APPROVED":
        if (
            actor is not None
            and type(request).objects.filter(
                profile=request.profile,
                broker=request.broker,
                state__in=ACTIVE_STATES,
            )
            .exclude(pk=request.pk)
            .exists()
        ):
            raise InvalidTransition(
                "an active removal request already exists for "
                "this profile and broker"
            )
        request.approved_at = now
        request.approved_by = actor
        request.next_action_at = now  # send promptly; cadence applies
                                      # to follow-ups after SENT.
    request.state = new_state
    if evidence_type or evidence_ref:
        evidence = dict(request.evidence or {})
        evidence[evidence_type or "transition"] = evidence_ref
        request.evidence = evidence
    if new_state == "SENT":
        request.sent_at = now
        request.deadline_at = compute_deadline(
            now, getattr(request, "jurisdiction", None)
        )
        if request.deadline_at is not None:
            request.next_action_at = max(
                request.deadline_at - timedelta(days=REMINDER_LEAD_DAYS), now
            )
        else:
            request.next_action_at = now + timedelta(days=FOLLOWUP_CADENCE_DAYS)
    request.save()
    record_event(
        actor,
        "request.transition",
        "RemovalRequest",
        request.pk,
        {
            "from_state": current,
            "to_state": new_state,
            "broker_slug": request.broker.slug,
            "jurisdiction_code": request.jurisdiction.code,
        },
    )
    return request

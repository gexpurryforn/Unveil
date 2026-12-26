"""Removal-request lifecycle: states, legal transitions, deadlines.

Core invariant (from prior-art research): submission, broker replies,
broker-claimed removal, and independently verified removal are distinct
states. ``VERIFIED_REMOVED`` demands an explicit re-check (``verified=True``
from a plausible state) — there is no shortcut from ``sent``.
"""

from datetime import timedelta

from django.utils import timezone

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
        "WITHDRAWN",
    },
    "ACKNOWLEDGED": {
        "PROCESSING",
        "NEEDS_USER",
        "DENIED",
        "BROKER_CLAIMS_REMOVED",
        "WITHDRAWN",
    },
    "PROCESSING": {
        "NEEDS_USER",
        "DENIED",
        "BROKER_CLAIMS_REMOVED",
        "VERIFIED_REMOVED",
        "WITHDRAWN",
    },
    "NEEDS_USER": {"PROCESSING", "SENT", "WITHDRAWN"},
    "DENIED": {"SENT", "WITHDRAWN"},
    "BROKER_CLAIMS_REMOVED": {"VERIFIED_REMOVED", "REAPPEARED"},
    "VERIFIED_REMOVED": {"REAPPEARED"},
    "REAPPEARED": {"APPROVED", "SENT", "WITHDRAWN"},
    "CLOSED_NO_MATCH": set(),
    "WITHDRAWN": set(),
}

VERIFIABLE_FROM = {"ACKNOWLEDGED", "PROCESSING", "BROKER_CLAIMS_REMOVED"}
OVERDUE_STATES = {"SENT", "ACKNOWLEDGED", "PROCESSING"}


class InvalidTransition(Exception):
    pass


def can_transition(current, new):
    return new in ALLOWED_TRANSITIONS.get(current, set())


def compute_deadline(sent_at, jurisdiction):
    """Deadline from jurisdiction data; None when the law is unsourced."""
    if sent_at is None or jurisdiction is None:
        return None
    days = getattr(jurisdiction, "deadline_days", None)
    if days is None:
        return None
    return sent_at + timedelta(days=days)


def is_overdue(request, now):
    deadline = getattr(request, "deadline_at", None)
    if deadline is None or request.state not in OVERDUE_STATES:
        return False
    return now > deadline


def transition(request, new_state, *, verified=False, now=None):
    now = now or timezone.now()
    current = request.state
    if new_state not in STATES:
        raise InvalidTransition(f"unknown state: {new_state}")
    if new_state == "VERIFIED_REMOVED":
        if not verified or current not in VERIFIABLE_FROM:
            raise InvalidTransition(
                "verified removal requires an explicit re-check"
            )
        if not can_transition(current, new_state):
            raise InvalidTransition(f"{current} -> {new_state} is not allowed")
    elif not can_transition(current, new_state):
        raise InvalidTransition(f"{current} -> {new_state} is not allowed")

    request.state = new_state
    if new_state == "SENT":
        request.sent_at = now
        request.deadline_at = compute_deadline(
            now, getattr(request, "jurisdiction", None)
        )
    request.save()
    return request

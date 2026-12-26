"""Audit events with allowlist-based metadata redaction.

Only an explicit allowlist of inert keys (ids, slugs, states, counts)
may enter the audit trail. Everything else — emails, names, addresses,
free-text notes, credentials — is dropped by construction, at any
nesting level. The trail is emitted by lifecycle transitions (with an
actor) and by the auth login signal.
"""

import re

from .models import AuditEvent

SAFE_KEYS = {
    "id",
    "profile_id",
    "broker_id",
    "request_id",
    "exposure_id",
    "user_id",
    "broker_slug",
    "jurisdiction_code",
    "state",
    "from_state",
    "to_state",
    "status",
    "action",
    "target_type",
    "target_id",
    "channel",
    "confidence",
    "count",
    "outcome",
    "deadline_days",
    "slug",
    "category",
}

_ACTION_RE = re.compile(r"[a-z][a-z0-9_.]{0,119}")
_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,119}")
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


def _clean_value(value):
    if isinstance(value, dict):
        return redact(value)
    if isinstance(value, (list, tuple)):
        return [_clean_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_clean_value(item) for item in value]
    if isinstance(value, str) and _EMAIL_RE.search(value):
        return "[redacted]"
    return value


def redact(metadata):
    """Keep only allowlisted keys (recursively); drop everything else."""
    if not isinstance(metadata, dict):
        return {}
    return {
        key: _clean_value(value)
        for key, value in metadata.items()
        if str(key).lower() in SAFE_KEYS
    }


def record_event(user, action, target_type="", target_id="", metadata=None):
    actor = (
        user
        if user is not None and getattr(user, "is_authenticated", False)
        else None
    )
    clean_action = str(action)
    if not _ACTION_RE.fullmatch(clean_action):
        clean_action = "unknown.action"
    clean_type = str(target_type)
    if clean_type and not _TYPE_RE.fullmatch(clean_type):
        clean_type = ""
    clean_id = str(target_id)
    if clean_id and not _ID_RE.fullmatch(clean_id):
        clean_id = ""
    return AuditEvent.objects.create(
        actor=actor,
        action=clean_action,
        target_type=clean_type,
        target_id=clean_id,
        metadata=redact(metadata or {}),
    )


def on_user_logged_in(sender, user, request, **kwargs):
    record_event(user, "auth.login", "User", user.pk, {})

"""Audit events with mandatory metadata redaction.

Rule: sensitive payloads (profile data, email bodies, credentials)
never enter the audit trail — only ids, slugs, states, and counts.
"""

from .models import AuditEvent

_SENSITIVE_PARTS = (
    "password",
    "secret",
    "token",
    "payload",
    "profile",
    "email_body",
    "body",
    "smtp",
    "authorization",
    "cookie",
    "credential",
)


def _is_sensitive(key) -> bool:
    lowered = str(key).lower()
    return any(part in lowered for part in _SENSITIVE_PARTS)


def redact(metadata):
    """Return a copy of metadata with sensitive keys removed (recursively)."""
    if not isinstance(metadata, dict):
        return {}
    cleaned = {}
    for key, value in metadata.items():
        if _is_sensitive(key):
            continue
        if isinstance(value, dict):
            cleaned[key] = redact(value)
        elif isinstance(value, list):
            cleaned[key] = [
                redact(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            cleaned[key] = value
    return cleaned


def record_event(user, action, target_type="", target_id="", metadata=None):
    actor = user if user is not None and getattr(user, "is_authenticated", False) else None
    return AuditEvent.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        metadata=redact(metadata or {}),
    )

"""Session-security helpers (M9, whole-system review).

Account deletion must not leave residual session rows referencing the
deleted user (M9 finding V-8): a deleted user's session rows would
otherwise survive until expiry, holding ``_auth_user_id`` and the
password-derived auth hash of an account that no longer exists.

Django passively invalidates a user's *other* sessions when the password
changes or is reset (``get_user`` verifies the password-derived session
auth hash on every request and flushes mismatched sessions; the stock
``PasswordChangeView`` keeps the current session valid via
``update_session_auth_hash``). Passive invalidation is functionally
sufficient for those paths; account deletion goes further and actively
removes the rows, because there is no user left to verify against and
the residual data has no purpose.

Why iterate-and-decode instead of a SQL ``contains`` filter: Django 5.2
signs session data with ``compress=True`` (``SessionBase.encode``), so
``session_data`` is signed+compressed bytes — a plaintext substring
filter can never match (verified: raw rows start ``.eJx`` = zlib). 
``Session.get_decoded()`` handles signing, compression, and corruption
transparently and is serializer-agnostic. Cost: one decode per session
row; the table is bounded by the user base and account deletion is
rate-limited (5/hr per user), so this is a bounded operation. Corrupt or
foreign-signature rows decode to ``{}`` (Django's own behavior) and are
left to natural expiry.
"""

import logging

from django.contrib.sessions.models import Session

logger = logging.getLogger(__name__)


def delete_user_sessions(user, *, keep_session_key: str | None = None) -> int:
    """Delete the session rows belonging to ``user``; return how many.

    ``keep_session_key`` excludes one session (e.g. the caller's own
    session when it is flushed separately). Anonymous sessions carry no
    ``_auth_user_id`` and are never matched. Never raises on an empty
    match set.
    """
    target = str(user.pk)
    doomed = []
    for session in Session.objects.all():
        if (
            keep_session_key is not None
            and session.session_key == keep_session_key
        ):
            continue
        try:
            data = session.get_decoded()
        except Exception:  # noqa: BLE001 - corrupt row: leave to expiry
            continue
        if str(data.get("_auth_user_id", "")) == target:
            doomed.append(session.session_key)
    if doomed:
        Session.objects.filter(session_key__in=doomed).delete()
        logger.info(
            "session cleanup: removed %d session row(s) for user %s",
            len(doomed),
            user.pk,
        )
    return len(doomed)
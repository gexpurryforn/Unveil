"""Signal handlers for rate limiting and abuse prevention.

The failed-login signal records per-account failures so the login view can
block targeted brute-force attempts without locking out legitimate users
who log in successfully. Only *failures* are counted here; successful
logins never consume the account quota.
"""

from django.contrib.auth.signals import user_login_failed
from django.dispatch import receiver

from .rate_limit import get_login_account_limit, get_rate_limiter


def account_login_key(username: str) -> str:
    """Build the rate-limit key for per-account failed-login counting.

    The username is hashed so rate-limit state never stores raw account
    identifiers (privacy: no account enumeration via rate-limit keys).
    """
    config = get_login_account_limit()
    # Reuse the IP-hashing helper: it is a generic opaque-identifier hash.
    from .rate_limit import _hash_ip

    return f"{config.key_prefix}:account:{_hash_ip(username.strip().lower())}"


@receiver(user_login_failed, dispatch_uid="unveil.rate_limit.login_failed")
def record_failed_login(sender, credentials, request=None, **kwargs):
    """Record a failed login attempt against the targeted account.

    Django fires ``user_login_failed`` from the auth backend after a
    credential check fails. We count it against a per-account sliding
    window; the login view checks the count *before* attempting auth.

    The username is taken from the submitted credentials and hashed before
    use as a key, so no raw identifier is persisted in rate-limit state.
    """
    username = (credentials or {}).get("username", "")
    if username:
        get_rate_limiter().record(account_login_key(username))
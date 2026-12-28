"""Rate-limited replacements for selected Django auth views.

Only the views that are abuse targets (login, password reset) are wrapped.
The remaining ``django.contrib.auth.urls`` views (logout, password change,
registration confirmation, etc.) keep their stock behavior.

Privacy: rate-limit responses are identical regardless of whether the
targeted account exists, so account existence is not leaked through the
limiting layer. Failed-login counting is keyed on a *hash* of the submitted
username, never the raw value.
"""

import time

from django.contrib.auth.views import LoginView, PasswordResetView

from .rate_limit import (
    RateLimitResult,
    _limited_response,
    check_rate_limit,
    get_login_account_limit,
    get_login_limit,
    get_password_reset_limit,
    get_rate_limiter,
)
from .signals import account_login_key


class RateLimitedLoginView(LoginView):
    """Login view with per-IP and per-account (failed-attempt) limits.

    - Per-IP: every POST attempt counts (anonymous flood protection).
    - Per-account: only *failed* attempts count, recorded via the
      ``user_login_failed`` signal (see core/signals.py). Successful logins
      never consume the account quota, so a legitimate user who logs in
      often is never locked out.

    The per-account check runs before credential verification, but the 429
    response is identical whether or not the account exists (the counter is
    keyed on the submitted, hashed username — not on account state), so no
    account-existence information leaks.
    """

    def post(self, request, *args, **kwargs):
        # Per-IP limit on all login attempts (anonymous flood protection).
        ip_config = get_login_limit()
        ip_result = check_rate_limit(request, ip_config)
        if not ip_result.allowed:
            return _limited_response(ip_config, ip_result)

        # Per-account limit on failed attempts (failures-only counting).
        username = (request.POST.get("username") or "").strip().lower()
        if username:
            acct_config = get_login_account_limit()
            if get_rate_limiter().is_exceeded(
                account_login_key(username),
                acct_config.max_requests,
                acct_config.window_seconds,
            ):
                # Build a conservative result: assume the oldest failure in
                # the window just occurred, so Retry-After never under-states.
                result = RateLimitResult(
                    allowed=False,
                    remaining=0,
                    reset_at=time.time() + acct_config.window_seconds,
                    limit=acct_config.max_requests,
                )
                return _limited_response(acct_config, result)

        return super().post(request, *args, **kwargs)


class RateLimitedPasswordResetView(PasswordResetView):
    """Password reset view with a per-IP rate limit.

    Django's password reset already returns an identical response whether
    or not the account exists; the rate limit is keyed per-IP, so it leaks
    nothing about account existence. The limit bounds reset-email bombing
    from a single source.
    """

    def post(self, request, *args, **kwargs):
        config = get_password_reset_limit()
        result = check_rate_limit(request, config)
        if not result.allowed:
            return _limited_response(config, result)
        return super().post(request, *args, **kwargs)
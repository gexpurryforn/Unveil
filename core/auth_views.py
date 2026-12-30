"""Rate-limited replacements for selected Django auth views.

Only the views that are abuse targets (login, password reset, password
change, password-reset confirm) are wrapped. The remaining
``django.contrib.auth.urls`` views (logout, registration confirmation,
etc.) keep their stock behavior.

Privacy: rate-limit responses are identical regardless of whether the
targeted account exists, so account existence is not leaked through the
limiting layer. Failed-login counting is keyed on a *hash* of the submitted
username, never the raw value.
"""

import time

from django.contrib.auth.views import (
    LoginView,
    PasswordChangeView,
    PasswordResetConfirmView,
    PasswordResetView,
)

from .rate_limit import (
    RateLimitResult,
    _limited_response,
    check_rate_limit,
    get_login_account_limit,
    get_login_limit,
    get_password_change_limit,
    get_password_reset_confirm_limit,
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


class RateLimitedPasswordChangeView(PasswordChangeView):
    """Password change with a per-user limit on POST (M7).

    The check runs in ``dispatch`` — before the stock view's own logic —
    so every POST attempt counts whatever its outcome; GET (the form
    page) is never limited. Authenticated requests are keyed per-user;
    an anonymous flood falls back to a per-IP key.
    """

    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST":
            config = get_password_change_limit()
            user = getattr(request, "user", None)
            user_id = user.pk if user is not None and user.is_authenticated else None
            result = check_rate_limit(request, config, user_id=user_id)
            if not result.allowed:
                return _limited_response(config, result)
        return super().dispatch(request, *args, **kwargs)


class RateLimitedPasswordResetConfirmView(PasswordResetConfirmView):
    """Password-reset confirm with a per-IP limit on POST (M7).

    Keyed per-IP always (the request is anonymous by nature) and checked
    in ``dispatch`` *before* token validation: the stock view short-
    circuits inside ``dispatch`` for both valid (redirect) and invalid
    (error page) links, so a ``post`` override would never run. Checking
    first makes the 429 byte-identical for valid and invalid tokens — no
    account or token existence leaks through the throttle.
    """

    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST":
            config = get_password_reset_confirm_limit()
            result = check_rate_limit(request, config)
            if not result.allowed:
                return _limited_response(config, result)
        return super().dispatch(request, *args, **kwargs)
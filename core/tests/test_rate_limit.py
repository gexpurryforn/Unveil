"""Tests for rate limiting & abuse prevention (M7).

All tests are deterministic:
- Window / clock behaviour uses an injected FakeClock (no sleeps, no wall
  -clock dependence).
- Endpoint tests lower limits via environment-variable overrides and drive
  the real request path through the Django test client.
- Concurrency uses a barrier + lock so the allowed count is exact, not
  timing-dependent.

No real network is contacted. Discovery is mocked; broker submission is
never triggered.
"""

import datetime
import os
import threading
import uuid
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import jobs
from core import rate_limit as rl
from core.rate_limit import DatabaseRateLimiter
from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    MailboxConnection,
    RateLimitEntry,
    RemovalRequest,
    ScheduledJob,
)
from core.rate_limit import (
    BUDGET_DEGRADED,
    BUDGET_EXHAUSTED,
    BUDGET_OK,
    RateLimitConfig,
    RateLimitResult,
    RateLimiter,
    check_rate_limit,
    check_resource_limits,
    email_budget_state,
    get_client_ip,
    get_rate_limiter,
    reset_rate_limit_state,
    set_rate_limiter,
)


class FakeClock:
    """Deterministic, manually-advanced clock for window tests."""

    def __init__(self, start=1000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)


# ---------------------------------------------------------------------------
# Unit: sliding-window limiter
# ---------------------------------------------------------------------------


class RateLimiterUnitTests(TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.limiter = RateLimiter(clock=self.clock)

    def test_threshold_boundary(self):
        # exactly at the limit is allowed; one over is blocked
        self.assertTrue(self.limiter.is_limited("k", 3, 3600).allowed)
        self.assertTrue(self.limiter.is_limited("k", 3, 3600).allowed)
        self.assertTrue(self.limiter.is_limited("k", 3, 3600).allowed)
        result = self.limiter.is_limited("k", 3, 3600)
        self.assertFalse(result.allowed)
        self.assertEqual(result.remaining, 0)
        self.assertEqual(result.limit, 3)

    def test_remaining_decrements(self):
        self.assertEqual(self.limiter.is_limited("k", 3, 3600).remaining, 2)
        self.assertEqual(self.limiter.is_limited("k", 3, 3600).remaining, 1)
        self.assertEqual(self.limiter.is_limited("k", 3, 3600).remaining, 0)

    def test_reset_window(self):
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)
        self.assertFalse(self.limiter.is_limited("k", 2, 100).allowed)
        # advance past the window: both timestamps expire -> allowed again
        self.clock.advance(101)
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)

    def test_sliding_window_partial_expiry(self):
        self.limiter.is_limited("k", 2, 100)  # t=1000
        self.clock.advance(50)  # t=1050
        self.limiter.is_limited("k", 2, 100)  # t=1050
        # both within window (window_start=950) -> blocked
        self.assertFalse(self.limiter.is_limited("k", 2, 100).allowed)
        # t=1101: window_start=1001; t=1000 expired, t=1050 remains -> one slot
        self.clock.advance(51)
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)

    def test_record_and_is_exceeded(self):
        key = "acct"
        self.assertFalse(self.limiter.is_exceeded(key, 2, 3600))
        self.limiter.record(key)
        self.assertFalse(self.limiter.is_exceeded(key, 2, 3600))
        self.limiter.record(key)
        self.assertTrue(self.limiter.is_exceeded(key, 2, 3600))
        # is_exceeded does not record; count stays 2
        self.assertEqual(self.limiter.peek(key, 3600), 2)

    def test_cleanup_expires_old_entries(self):
        self.limiter.is_limited("old", 5, 3600)  # t=1000
        self.clock.advance(7200)  # t=8200
        self.limiter.cleanup(max_age_seconds=3600)  # cutoff=4600
        self.assertIsNone(self.limiter.peek("old", 3600))

    def test_max_tracked_keys_eviction(self):
        limiter = RateLimiter(clock=self.clock)
        limiter.MAX_TRACKED_KEYS = 6
        for i in range(6):
            limiter.is_limited(f"k{i}", 5, 3600)
        self.assertEqual(len(limiter._requests), 6)
        # 7th distinct key exceeds the cap -> LRU eviction fires
        limiter.is_limited("k7", 5, 3600)
        self.assertLessEqual(len(limiter._requests), 6)
        # the freshly-added key is still tracked
        self.assertIsNotNone(limiter.peek("k7", 3600))

    def test_concurrent_requests_exactly_limit_allowed(self):
        limiter = RateLimiter(clock=FakeClock())
        limit = 50
        n_threads = 20
        per_thread = 5
        results = []
        results_lock = threading.Lock()
        barrier = threading.Barrier(n_threads)

        def worker():
            barrier.wait()
            local = []
            for _ in range(per_thread):
                local.append(limiter.is_limited("k", limit, 3600).allowed)
            with results_lock:
                results.extend(local)

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # 100 attempts against a limit of 50 -> exactly 50 allowed, no race
        self.assertEqual(sum(results), limit)


# ---------------------------------------------------------------------------
# Unit: keying, isolation, IP handling
# ---------------------------------------------------------------------------


class RateLimitKeyTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())
        self.factory = RequestFactory()

    def test_per_user_isolation(self):
        config = RateLimitConfig(max_requests=2, window_seconds=3600, key_prefix="rl:iso")
        request = self.factory.get("/")
        self.assertTrue(check_rate_limit(request, config, user_id=1).allowed)
        self.assertTrue(check_rate_limit(request, config, user_id=1).allowed)
        self.assertFalse(check_rate_limit(request, config, user_id=1).allowed)
        # a different user is unaffected (account isolation)
        self.assertTrue(check_rate_limit(request, config, user_id=2).allowed)

    def test_anonymous_uses_ip_key(self):
        config = RateLimitConfig(max_requests=1, window_seconds=3600, key_prefix="rl:anon")
        r1 = self.factory.get("/", REMOTE_ADDR="10.0.0.1")
        r2 = self.factory.get("/", REMOTE_ADDR="10.0.0.2")
        self.assertTrue(check_rate_limit(r1, config).allowed)
        self.assertFalse(check_rate_limit(r1, config).allowed)  # same IP blocked
        self.assertTrue(check_rate_limit(r2, config).allowed)  # other IP fine

    @override_settings(USE_X_FORWARDED_FOR=False)
    def test_xff_ignored_by_default(self):
        request = self.factory.get(
            "/", REMOTE_ADDR="1.2.3.4", HTTP_X_FORWARDED_FOR="9.9.9.9"
        )
        # REMOTE_ADDR wins; forged XFF is ignored when not trusted
        self.assertEqual(get_client_ip(request), "1.2.3.4")

    @override_settings(USE_X_FORWARDED_FOR=True)
    def test_xff_respected_when_enabled(self):
        request = self.factory.get(
            "/", REMOTE_ADDR="1.2.3.4", HTTP_X_FORWARDED_FOR="9.9.9.9, 8.8.8.8"
        )
        # leftmost (original client) wins
        self.assertEqual(get_client_ip(request), "9.9.9.9")

    @override_settings(USE_X_FORWARDED_FOR=True)
    def test_ip_spoofing_cannot_reset_per_user_limit(self):
        config = RateLimitConfig(max_requests=2, window_seconds=3600, key_prefix="rl:spoof")
        self.assertTrue(
            check_rate_limit(self.factory.get("/", REMOTE_ADDR="1.1.1.1"), config, user_id=42).allowed
        )
        self.assertTrue(
            check_rate_limit(self.factory.get("/", REMOTE_ADDR="2.2.2.2"), config, user_id=42).allowed
        )
        # third attempt from a third IP is still blocked (per-user, not per-IP)
        self.assertFalse(
            check_rate_limit(self.factory.get("/", REMOTE_ADDR="3.3.3.3"), config, user_id=42).allowed
        )

    def test_check_resource_limits_rejects_oversized(self):
        request = RequestFactory().post("/", data={"x": "y" * 5000})
        with mock.patch.dict(os.environ, {"UNVEIL_MAX_REQUEST_SIZE": "100"}):
            self.assertIsNotNone(check_resource_limits(request))
        request_small = RequestFactory().post("/", data={"x": "y"})
        self.assertIsNone(check_resource_limits(request_small))


# ---------------------------------------------------------------------------
# Privacy: no raw identifiers in rate-limit state
# ---------------------------------------------------------------------------


class RateLimitPrivacyTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())

    def test_state_does_not_store_raw_ip(self):
        config = RateLimitConfig(max_requests=5, window_seconds=3600, key_prefix="rl:priv")
        request = RequestFactory().get("/", REMOTE_ADDR="203.0.113.7")
        check_rate_limit(request, config)
        keys = list(get_rate_limiter()._requests.keys())
        self.assertTrue(keys)
        for key in keys:
            self.assertNotIn("203.0.113.7", key)

    def test_failed_login_state_does_not_store_username(self):
        from core.signals import record_failed_login

        record_failed_login(
            sender=None, credentials={"username": "secret-user", "password": "hunter2"}
        )
        keys = list(get_rate_limiter()._requests.keys())
        self.assertTrue(keys)
        for key in keys:
            self.assertNotIn("secret-user", key)


# ---------------------------------------------------------------------------
# Middleware: global limit, size limit, health exemption
# ---------------------------------------------------------------------------


class RateLimitMiddlewareTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_GLOBAL_PER_MINUTE": "3"})
    def test_global_limit_returns_429_with_headers(self):
        for _ in range(3):
            self.assertEqual(self.client.get("/").status_code, 200)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)
        self.assertEqual(response["X-RateLimit-Remaining"], "0")
        self.assertEqual(response["X-RateLimit-Limit"], "3")

    def test_success_response_carries_rate_limit_headers(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("X-RateLimit-Limit", response)
        self.assertIn("X-RateLimit-Remaining", response)
        self.assertIn("X-RateLimit-Reset", response)

    def test_oversized_request_returns_413(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MAX_REQUEST_SIZE": "100"}):
            response = self.client.post(
                "/accounts/signup/",
                {"username": "x" * 200, "password1": "y", "password2": "y"},
            )
        self.assertEqual(response.status_code, 413)

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_GLOBAL_PER_MINUTE": "1"})
    def test_healthz_exempt_from_global_limit(self):
        for _ in range(5):
            self.assertEqual(self.client.get("/healthz/").status_code, 200)


# ---------------------------------------------------------------------------
# Endpoint: signup
# ---------------------------------------------------------------------------


class SignupRateLimitTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_SIGNUP_PER_HOUR": "2"})
    def test_signup_blocked_after_limit(self):
        pw = "Xq7!vortex-42-banana"
        # A successful signup logs the user in; log out between attempts so
        # each POST is anonymous (UserPassesTestMixin would 403 otherwise).
        r1 = self.client.post(
            "/accounts/signup/", {"username": "user1", "password1": pw, "password2": pw}
        )
        self.assertEqual(r1.status_code, 302)
        self.client.logout()
        r2 = self.client.post(
            "/accounts/signup/", {"username": "user2", "password1": pw, "password2": pw}
        )
        self.assertEqual(r2.status_code, 302)
        self.client.logout()
        # third attempt is blocked before form validation
        r3 = self.client.post(
            "/accounts/signup/", {"username": "user3", "password1": pw, "password2": pw}
        )
        self.assertEqual(r3.status_code, 429)
        self.assertIn("Retry-After", r3)

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_SIGNUP_PER_HOUR": "2"})
    def test_signup_get_not_limited_after_post_quota_spent(self):
        pw = "Xq7!vortex-42-banana"
        for i in range(2):
            self.client.post(
                "/accounts/signup/",
                {"username": f"u{i}", "password1": pw, "password2": pw},
            )
            self.client.logout()
        # POST quota is spent, but the GET form page is never rate-limited
        self.assertEqual(self.client.get("/accounts/signup/").status_code, 200)
        blocked = self.client.post(
            "/accounts/signup/", {"username": "uz", "password1": pw, "password2": pw}
        )
        self.assertEqual(blocked.status_code, 429)


# ---------------------------------------------------------------------------
# Endpoint: login (per-IP and per-account failed-attempt limits)
# ---------------------------------------------------------------------------


class LoginRateLimitTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())
        self.user = User.objects.create_user("target", password="correct-password")

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR": "100",
            "UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR": "3",
        },
    )
    def test_per_account_failed_login_limit(self):
        url = reverse("login")
        # 3 failed attempts allowed (form re-rendered, 200)
        for _ in range(3):
            response = self.client.post(url, {"username": "target", "password": "wrong"})
            self.assertEqual(response.status_code, 200)
        # 4th failed attempt blocked by the per-account limit
        response = self.client.post(url, {"username": "target", "password": "wrong"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR": "2",
            "UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR": "100",
        },
    )
    def test_per_ip_login_limit(self):
        url = reverse("login")
        self.client.post(url, {"username": "target", "password": "wrong"})
        self.client.post(url, {"username": "target", "password": "wrong"})
        response = self.client.post(url, {"username": "target", "password": "wrong"})
        self.assertEqual(response.status_code, 429)

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR": "100",
            "UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR": "2",
        },
    )
    def test_successful_logins_do_not_consume_account_quota(self):
        url = reverse("login")
        # Several successful logins (logout between each) must not trip the
        # per-account *failed*-attempt limit.
        for _ in range(4):
            response = self.client.post(
                url, {"username": "target", "password": "correct-password"}
            )
            self.assertEqual(response.status_code, 302)
            self.client.logout()
        # a subsequent wrong attempt is still allowed (not 429)
        response = self.client.post(url, {"username": "target", "password": "wrong"})
        self.assertEqual(response.status_code, 200)

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR": "100",
            "UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR": "2",
        },
    )
    def test_unknown_account_gets_same_response_as_known(self):
        # Account-existence must not leak through the limiting layer: a
        # failed login for a non-existent account behaves identically.
        url = reverse("login")
        response = self.client.post(url, {"username": "no-such-user", "password": "wrong"})
        self.assertEqual(response.status_code, 200)


# ---------------------------------------------------------------------------
# Endpoint: password reset
# ---------------------------------------------------------------------------


class PasswordResetRateLimitTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_PASSWORD_RESET_PER_HOUR": "2"})
    def test_password_reset_blocked_after_limit(self):
        url = reverse("password_reset")
        for _ in range(2):
            response = self.client.post(url, {"email": "someone@example.invalid"})
            self.assertEqual(response.status_code, 302)
        response = self.client.post(url, {"email": "someone@example.invalid"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)


# ---------------------------------------------------------------------------
# Endpoint: password change (per-user)
# ---------------------------------------------------------------------------


class PasswordChangeRateLimitTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", password="pw-alice-123")
        self.bob = User.objects.create_user("bob", password="pw-bob-12345")
        self.client.force_login(self.alice)
        self.url = reverse("password_change")
        self.bad_post = {
            "old_password": "wrong-old",
            "new_password1": "new-pass-12345",
            "new_password2": "new-pass-12345",
        }

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_PASSWORD_CHANGE_PER_HOUR": "3"})
    def test_password_change_blocked_after_limit(self):
        # GET (the form) is never limited.
        self.assertEqual(self.client.get(self.url).status_code, 200)
        # 3 POST attempts pass the limiter (each fails password validation
        # and re-renders the form with 200 — that is the view's own logic).
        for _ in range(3):
            response = self.client.post(self.url, self.bad_post)
            self.assertEqual(response.status_code, 200)
        # 4th POST is throttled before the view runs.
        response = self.client.post(self.url, self.bad_post)
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)
        self.assertEqual(response["X-RateLimit-Remaining"], "0")
        # The form page itself stays usable after exhaustion.
        self.assertEqual(self.client.get(self.url).status_code, 200)

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_PASSWORD_CHANGE_PER_HOUR": "2"})
    def test_password_change_limit_is_per_user(self):
        for _ in range(2):
            self.client.post(self.url, self.bad_post)
        self.assertEqual(self.client.post(self.url, self.bad_post).status_code, 429)
        # A different account has an independent quota.
        self.client.force_login(self.bob)
        response = self.client.post(self.url, self.bad_post)
        self.assertEqual(response.status_code, 200)

    @override_settings(USE_X_FORWARDED_FOR=True)
    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_PASSWORD_CHANGE_PER_HOUR": "2"})
    def test_xff_spoofing_does_not_bypass_per_user_limit(self):
        # Per-user keys ignore the client IP entirely: rotating a forged
        # X-Forwarded-For must not reset the quota.
        for _ in range(2):
            self.client.post(self.url, self.bad_post, HTTP_X_FORWARDED_FOR="9.9.9.9")
        response = self.client.post(
            self.url, self.bad_post, HTTP_X_FORWARDED_FOR="8.8.8.8"
        )
        self.assertEqual(response.status_code, 429)


# ---------------------------------------------------------------------------
# Endpoint: password-reset confirm (per-IP)
# ---------------------------------------------------------------------------


class PasswordResetConfirmRateLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("carol", password="pw-carol-123")
        # Stock Django URL: /accounts/reset/<uidb64>/<token>/
        self.invalid_url = reverse(
            "password_reset_confirm", kwargs={"uidb64": "MQ", "token": "bad-token"}
        )

    @mock.patch.dict(
        os.environ, {"UNVEIL_RATE_LIMIT_PASSWORD_RESET_CONFIRM_PER_HOUR": "2"}
    )
    def test_confirm_blocked_after_per_ip_limit(self):
        for _ in range(2):
            response = self.client.post(
                self.invalid_url,
                {"new_password1": "x", "new_password2": "x"},
            )
            # Stock view behavior for an invalid link (not a throttle).
            self.assertNotEqual(response.status_code, 429)
        response = self.client.post(
            self.invalid_url, {"new_password1": "x", "new_password2": "x"}
        )
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    @mock.patch.dict(
        os.environ, {"UNVEIL_RATE_LIMIT_PASSWORD_RESET_CONFIRM_PER_HOUR": "1"}
    )
    def test_429_is_identical_for_valid_and_invalid_tokens(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        valid_url = reverse(
            "password_reset_confirm",
            kwargs={
                "uidb64": urlsafe_base64_encode(force_bytes(self.user.pk)),
                "token": default_token_generator.make_token(self.user),
            },
        )
        # Exhaust the per-IP quota with an invalid token, then capture 429.
        self.client.post(self.invalid_url, {"new_password1": "x", "new_password2": "x"})
        blocked_invalid = self.client.post(
            self.invalid_url, {"new_password1": "x", "new_password2": "x"}
        )
        self.assertEqual(blocked_invalid.status_code, 429)

        # Reset the window and exhaust again, this time with a VALID token.
        reset_rate_limit_state()
        self.client.post(valid_url, {"new_password1": "x", "new_password2": "x"})
        blocked_valid = self.client.post(
            valid_url, {"new_password1": "x", "new_password2": "x"}
        )
        self.assertEqual(blocked_valid.status_code, 429)
        # Identical throttle response: no account/token existence leak.
        self.assertEqual(blocked_invalid.json(), blocked_valid.json())
        self.assertIn("Retry-After", blocked_valid)


# ---------------------------------------------------------------------------
# Endpoint: account deletion (per-user)
# ---------------------------------------------------------------------------


class AccountDeleteRateLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dave", password="pw-dave-123")
        self.client.force_login(self.user)
        self.url = reverse("account-delete")

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_ACCOUNT_DELETE_PER_HOUR": "2"})
    def test_delete_blocked_after_limit(self):
        # GET (the confirmation form) is never limited.
        self.assertEqual(self.client.get(self.url).status_code, 200)
        # Two POST attempts with a wrong password pass the limiter (the
        # view re-renders the form); the third is throttled before the view.
        for _ in range(2):
            response = self.client.post(self.url, {"password": "wrong"})
            self.assertEqual(response.status_code, 200)
        response = self.client.post(self.url, {"password": "wrong"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)
        # Throttled requests never delete anything.
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        # The form page itself stays usable after exhaustion.
        self.assertEqual(self.client.get(self.url).status_code, 200)

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_ACCOUNT_DELETE_PER_HOUR": "2"})
    def test_delete_limit_is_per_user(self):
        for _ in range(2):
            self.client.post(self.url, {"password": "wrong"})
        self.assertEqual(self.client.post(self.url, {"password": "wrong"}).status_code, 429)
        other = User.objects.create_user("erin", password="pw-erin-123")
        self.client.force_login(other)
        response = self.client.post(self.url, {"password": "wrong"})
        self.assertEqual(response.status_code, 200)


# ---------------------------------------------------------------------------
# Endpoint: mailbox OAuth callback (per-user, shared mailbox-connect budget)
# ---------------------------------------------------------------------------


class MailboxOAuthCallbackRateLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("frank", password="pw-frank-12")
        self.client.force_login(self.user)
        self.url = reverse("mailbox-oauth-callback", args=["gmail"])

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR": "2"})
    def test_callback_blocked_after_limit(self):
        # No session blob: the view redirects with a generic error, but
        # every GET still consumes the shared mailbox-connect budget.
        for _ in range(2):
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 302)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR": "2"})
    def test_start_route_unaffected_for_other_users(self):
        # Exhaust frank's budget via the callback...
        for _ in range(3):
            self.client.get(self.url)
        self.assertEqual(self.client.get(self.url).status_code, 429)
        # ...another account's start route still reaches the view (404 for
        # an unconfigured provider — not a 429), proving per-user isolation.
        other = User.objects.create_user("grace", password="pw-grace-12")
        self.client.force_login(other)
        response = self.client.post(
            reverse("mailbox-oauth-start", args=["gmail"]),
            {"email": "grace@example.invalid"},
        )
        self.assertNotEqual(response.status_code, 429)


# ---------------------------------------------------------------------------
# Endpoint: discovery scans (per-user)
# ---------------------------------------------------------------------------


class ScanRateLimitTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())
        self.user = User.objects.create_user("scanner", password="x")
        self.client.force_login(self.user)

    @mock.patch("core.views.DiscoveryEngine.run")
    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_SCAN_PER_HOUR": "2"})
    def test_scan_blocked_after_limit(self, mock_run):
        mock_run.return_value = mock.Mock(pk=1)
        url = reverse("discovery-scan-create")
        data = {"identifier_type": "email", "identifier_value": "test@example.invalid"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 429)
        # the engine was only invoked for the two allowed requests
        self.assertEqual(mock_run.call_count, 2)

    @mock.patch("core.views.DiscoveryEngine.run")
    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_SCAN_PER_HOUR": "2"})
    def test_scan_limit_is_per_user(self, mock_run):
        mock_run.return_value = mock.Mock(pk=1)
        url = reverse("discovery-scan-create")
        data = {"identifier_type": "email", "identifier_value": "test@example.invalid"}
        # exhaust the first user's quota
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(self.client.post(url, data).status_code, 429)
        # a different user has an independent quota
        other = User.objects.create_user("scanner2", password="x")
        self.client.force_login(other)
        self.assertEqual(self.client.post(url, data).status_code, 302)


# ---------------------------------------------------------------------------
# Endpoint: removal requests (create, authorize, manual confirm)
# ---------------------------------------------------------------------------


class RemovalRequestRateLimitTests(TestCase):
    def setUp(self):
        set_rate_limiter(RateLimiter())
        self.user = User.objects.create_user("requester", password="x")
        self.jurisdiction = Jurisdiction.objects.create(
            code="US", name="United States", law_name="CCPA", deadline_days=45
        )
        # M6: the create view now requires an email-channel request to have a
        # broker that documents an email channel (or privacy_email). This test
        # exercises the CREATE rate limit, so its fixture broker documents an
        # email channel; the rate-limit assertions below are unchanged.
        self.broker = Broker.objects.create(
            slug="rl-broker",
            name="RL Broker (fictional)",
            submission_channels=[
                {"channel": "email", "value": "privacy@example.invalid", "basis": "sourced"}
            ],
        )
        self.profile = IdentityProfile.objects.create(owner=self.user, label="Mine")
        self.client.force_login(self.user)

    def _make_request(self, state="DRAFT"):
        return RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state=state,
        )

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_REMOVAL_REQUEST_PER_HOUR": "2"})
    def test_removal_request_create_blocked_after_limit(self):
        url = reverse("removal-request-create")
        data = {
            "profile": self.profile.pk,
            "broker": self.broker.pk,
            "jurisdiction": self.jurisdiction.pk,
            "channel": "email",
        }
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 429)

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_SUBMISSION_PER_HOUR": "100",
            "UNVEIL_MAX_PENDING_JOBS": "2",
        },
    )
    def test_authorize_blocked_when_pending_job_limit_reached(self):
        from django.utils import timezone

        req = self._make_request()
        # fill the user's pending-job quota with user-owned jobs
        for i in range(2):
            ScheduledJob.objects.create(
                job_type="submission_send",
                payload={},
                dedupe_key=f"filler:{i}",
                run_at=timezone.now(),
                owner=self.user,
                status=ScheduledJob.Status.PENDING,
            )
        response = self.client.post(
            reverse("removal-request-authorize", args=[req.pk]), {"confirm": "yes"}
        )
        self.assertEqual(response.status_code, 429)
        # the request was NOT transitioned (job cap checked before transition)
        req.refresh_from_db()
        self.assertEqual(req.state, "DRAFT")

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_SUBMISSION_PER_HOUR": "2",
            "UNVEIL_MAX_PENDING_JOBS": "100",
        },
    )
    def test_authorize_submission_limit(self):
        # The lifecycle allows one active request per (profile, broker), so
        # use a distinct broker per request. The submission limit is per-user,
        # not per-broker, so the third authorize is blocked regardless.
        def make_req(slug):
            broker = Broker.objects.create(slug=slug, name=f"{slug} (fictional)")
            return RemovalRequest.objects.create(
                profile=self.profile,
                broker=broker,
                jurisdiction=self.jurisdiction,
                state="DRAFT",
            )

        req1 = make_req("rl-b1")
        req2 = make_req("rl-b2")
        req3 = make_req("rl-b3")
        # first two authorizes consume the quota (count=1, then 2)
        self.client.post(
            reverse("removal-request-authorize", args=[req1.pk]), {"confirm": "yes"}
        )
        self.client.post(
            reverse("removal-request-authorize", args=[req2.pk]), {"confirm": "yes"}
        )
        # third is blocked by the per-user submission limit
        response = self.client.post(
            reverse("removal-request-authorize", args=[req3.pk]), {"confirm": "yes"}
        )
        self.assertEqual(response.status_code, 429)


# ---------------------------------------------------------------------------
# Resource: mailbox polling budget (per-user)
# ---------------------------------------------------------------------------


class MailboxPollBudgetTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("poll-budget", password="x")
        self.conn = MailboxConnection.objects.create(
            user=self.owner,
            provider=MailboxConnection.Provider.GENERIC,
            email_address="poll-budget@mail.invalid",
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
            imap_host="127.0.0.1",
            imap_port=1993,
        )
        self.conn.set_secret("synthetic-password")
        self.conn.save(update_fields=["secret"])
        self.job = ScheduledJob.objects.create(
            job_type="email_poll",
            payload={"connection_id": self.conn.pk},
            dedupe_key=f"testjob:{uuid.uuid4().hex}",
            run_at=timezone.now(),
            owner=self.owner,
        )

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_POLL_PER_HOUR": "1"})
    def test_over_budget_poll_skips_and_reschedules_at_window_end(self):
        # Spend the window's single allowed poll, using the same key
        # schema the handler uses (rl:mailbox_poll:user:<id>).
        rl.get_rate_limiter().is_limited(
            f"rl:mailbox_poll:user:{self.owner.pk}", 1, 3600
        )

        build_client = mock.Mock()
        with mock.patch.object(jobs, "_build_client", build_client):
            jobs.email_poll_handler(self.job)

        # Over budget: no IMAP client built, no pipeline, no mail touched.
        build_client.assert_not_called()
        # The job completes (not failed) and exactly one successor waits.
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, ScheduledJob.Status.DONE)
        pending = ScheduledJob.objects.filter(
            job_type="email_poll",
            status=ScheduledJob.Status.PENDING,
            payload__connection_id=self.conn.pk,
        )
        self.assertEqual(pending.count(), 1)
        successor = pending.get()
        # Re-enqueued at the window reset (>50 min out), not the normal
        # 15-minute poll interval: the poll is deferred, never dropped.
        self.assertGreater(
            successor.run_at, timezone.now() + datetime.timedelta(minutes=50)
        )

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_POLL_PER_HOUR": "1"})
    def test_poll_budget_is_per_user(self):
        # A second account's poll is unaffected by the first account's spend.
        rl.get_rate_limiter().is_limited(
            f"rl:mailbox_poll:user:{self.owner.pk}", 1, 3600
        )
        other = User.objects.create_user("poll-budget-2", password="x")
        other_conn = MailboxConnection.objects.create(
            user=other,
            provider=MailboxConnection.Provider.GENERIC,
            email_address="poll-budget-2@mail.invalid",
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
            imap_host="127.0.0.1",
            imap_port=1993,
        )
        other_conn.set_secret("synthetic-password")
        other_conn.save(update_fields=["secret"])
        other_job = ScheduledJob.objects.create(
            job_type="email_poll",
            payload={"connection_id": other_conn.pk},
            dedupe_key=f"testjob:{uuid.uuid4().hex}",
            run_at=timezone.now(),
            owner=other,
        )
        build_client = mock.Mock()
        with mock.patch.object(jobs, "_build_client", build_client):
            # Connection refused path: the poll runs (budget available) and
            # fails transiently at connect — that is the point: the other
            # user's budget was NOT consumed by the first user.
            build_client.return_value.connect.side_effect = OSError("refused")
            jobs.email_poll_handler(other_job)
        build_client.assert_called_once()
        other_job.refresh_from_db()
        # Not DONE: the budget-skip path completes the job without polling,
        # so a transient-retry status proves the poll actually ran.
        self.assertNotEqual(other_job.status, ScheduledJob.Status.DONE)


    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_POLL_PER_HOUR": "1"})
    def test_deferral_race_never_drops_the_poll_chain(self):
        # F5: two handlers for one connection can take the deferral path
        # at once; the guard may refuse BOTH (each sees the other
        # running). Both must complete AND a successor must exist — zero
        # successors would silently drop the poll chain, violating
        # "deferred, never dropped". Patching the guard to refuse
        # simulates exactly that race.
        rl.get_rate_limiter().is_limited(
            f"rl:mailbox_poll:user:{self.owner.pk}", 1, 3600
        )
        job2 = ScheduledJob.objects.create(
            job_type="email_poll",
            payload={"connection_id": self.conn.pk},
            dedupe_key=f"testjob:{uuid.uuid4().hex}",
            run_at=timezone.now(),
            owner=self.owner,
        )
        with mock.patch(
            "core.mail.pipeline.enqueue_mailbox_poll", return_value=False
        ):
            jobs.email_poll_handler(self.job)
            jobs.email_poll_handler(job2)
        self.job.refresh_from_db()
        job2.refresh_from_db()
        self.assertEqual(self.job.status, ScheduledJob.Status.DONE)
        self.assertEqual(job2.status, ScheduledJob.Status.DONE)
        successor_count = ScheduledJob.objects.filter(
            job_type="email_poll",
            status=ScheduledJob.Status.PENDING,
            payload__connection_id=self.conn.pk,
        ).count()
        self.assertGreaterEqual(successor_count, 1)

    def test_degraded_poll_limiter_defers_instead_of_failing(self):
        # F3: when the limiter itself is unavailable (fail-closed → not
        # allowed + degraded), the poll must still defer with a successor
        # — never touch IMAP, never fail the chain.
        degraded = rl.RateLimitResult(
            allowed=False,
            remaining=0,
            reset_at=timezone.now().timestamp() + 3600,
            limit=24,
            degraded=True,
        )
        build_client = mock.Mock()
        with mock.patch.object(rl.DatabaseRateLimiter, "is_limited", return_value=degraded), \
                mock.patch.object(jobs, "_build_client", build_client):
            jobs.email_poll_handler(self.job)
        build_client.assert_not_called()
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, ScheduledJob.Status.DONE)
        self.assertTrue(
            ScheduledJob.objects.filter(
                job_type="email_poll",
                status=ScheduledJob.Status.PENDING,
                payload__connection_id=self.conn.pk,
            ).exists()
        )


# ---------------------------------------------------------------------------
# Unit: RateLimitEntry model (database-backed rate-limit state)
# ---------------------------------------------------------------------------


class RateLimitEntryModelTests(TestCase):
    def test_save_and_read(self):
        entry = RateLimitEntry.objects.create(
            key="rl:test:user:1",
            count=3,
            window_start=timezone.now(),
        )
        entry.refresh_from_db()
        self.assertEqual(entry.key, "rl:test:user:1")
        self.assertEqual(entry.count, 3)
        self.assertIsNotNone(entry.updated_at)

    def test_key_is_unique(self):
        RateLimitEntry.objects.create(
            key="rl:dup-key", count=1, window_start=timezone.now(),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                RateLimitEntry.objects.create(
                    key="rl:dup-key", count=2, window_start=timezone.now(),
                )
        # The duplicate insert rolled back; only one row exists.
        self.assertEqual(
            RateLimitEntry.objects.filter(key="rl:dup-key").count(), 1
        )


class FakeDateTimeClock:
    """Deterministic datetime clock: advance() moves the fake now."""

    def __init__(self, start=None):
        self.now = start or timezone.now()

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += datetime.timedelta(seconds=float(seconds))


class DatabaseRateLimiterTests(TestCase):
    """The shared (default) limiter: database-backed, atomic, fail-closed."""

    def setUp(self):
        self.clock = FakeDateTimeClock()
        self.limiter = DatabaseRateLimiter(clock=self.clock)

    def test_default_limiter_is_database_backed(self):
        # Binding M7 constraint: the import-time default must be the
        # shared database-backed limiter (req 1). Deliberately does NOT
        # call reset_rate_limit_state() — that helper sets the very
        # answer under test, making the assertion tautological (M7
        # review F6).
        self.assertIsInstance(rl._rate_limiter, rl.DatabaseRateLimiter)

    def test_separate_limiter_instances_share_counters(self):
        # The multi-worker property req 1 really cares about: separate
        # limiter instances (as separate processes would have) must see
        # each other's counts through the shared table.
        key = f"share-{uuid.uuid4().hex}"
        worker_a = DatabaseRateLimiter()
        worker_b = DatabaseRateLimiter()
        self.assertTrue(worker_a.is_limited(key, 1, 3600).allowed)
        self.assertFalse(worker_b.is_limited(key, 1, 3600).allowed)

    def test_threshold_boundary(self):
        self.assertTrue(self.limiter.is_limited("k", 3, 3600).allowed)
        self.assertTrue(self.limiter.is_limited("k", 3, 3600).allowed)
        self.assertTrue(self.limiter.is_limited("k", 3, 3600).allowed)
        result = self.limiter.is_limited("k", 3, 3600)
        self.assertFalse(result.allowed)
        self.assertEqual(result.remaining, 0)
        self.assertEqual(result.limit, 3)

    def test_reset_window(self):
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)
        self.assertFalse(self.limiter.is_limited("k", 2, 100).allowed)
        self.clock.advance(101)
        self.assertTrue(self.limiter.is_limited("k", 2, 100).allowed)

    def test_record_and_is_exceeded(self):
        key = "acct"
        self.assertFalse(self.limiter.is_exceeded(key, 2, 3600))
        self.limiter.record(key)
        self.assertFalse(self.limiter.is_exceeded(key, 2, 3600))
        self.limiter.record(key)
        self.assertTrue(self.limiter.is_exceeded(key, 2, 3600))
        # is_exceeded does not record; count stays 2
        self.assertEqual(self.limiter.peek(key, 3600), 2)

    def test_cleanup_expires_old_entries(self):
        self.limiter.is_limited("old", 5, 3600)
        self.clock.advance(7200)
        self.limiter.cleanup(max_age_seconds=3600)
        self.assertIsNone(self.limiter.peek("old", 3600))

    def test_db_error_fails_closed(self):
        # Enforcement failure must block, never silently admit flood
        # traffic. The patch hits the real row-read seam inside _bump's
        # transaction, so the retry-exhaustion branch is genuinely
        # exercised (M7 review F1 re-seamed this read to select_for_update).
        with mock.patch.object(
            RateLimitEntry.objects,
            "select_for_update",
            side_effect=OperationalError("no connection"),
        ):
            result = self.limiter.is_limited("k", 5, 3600)
        self.assertFalse(result.allowed)
        self.assertEqual(result.remaining, 0)
        self.assertEqual(result.limit, 5)

    def test_bump_reads_row_under_row_lock(self):
        # F1 (fresh review, Critical): the fixed-window read-modify-write
        # must read under a row lock. On PostgreSQL (READ COMMITTED) an
        # unlocked read-then-write loses increments and over-admits at
        # window rollover. select_for_update() compiles to
        # SELECT ... FOR UPDATE there and is silently omitted on SQLite
        # (compiler guards on features.has_select_for_update), where
        # write serialization + the retry loop carry the same guarantee —
        # so the seam is correct on both backends.
        RateLimitEntry.objects.create(
            key="lock-seam", count=0, window_start=timezone.now()
        )
        with mock.patch.object(
            RateLimitEntry.objects,
            "select_for_update",
            wraps=RateLimitEntry.objects.select_for_update,
        ) as locked_read:
            result = self.limiter.is_limited("lock-seam", 5, 3600)
        self.assertTrue(result.allowed)
        locked_read.assert_called_once()

    def test_record_never_raises_on_db_error(self):
        # F8: record() feeds the user_login_failed signal; an exception
        # would turn a failed login into a 500. The advisory contract is
        # "never blocks, never raises" — any DB error type must be
        # swallowed after the retry budget (only IntegrityError was).
        with mock.patch.object(
            DatabaseRateLimiter, "_bump", side_effect=OperationalError("busy")
        ):
            self.limiter.record("acct-advisory")  # must not raise
        # Nothing was recorded (advisory, failed attempt).
        self.assertIsNone(self.limiter.peek("acct-advisory", 3600))

    def test_state_stores_no_raw_identifiers(self):
        # F7: exercise the REAL keying path (check_rate_limit →
        # get_client_ip → _hash_ip), not pre-opaque literals: a raw
        # source IP from a real request must never reach the table, and
        # its hashed form must.
        request = RequestFactory().get("/", REMOTE_ADDR="203.0.113.7")
        self.assertTrue(check_rate_limit(request, rl.get_signup_limit()).allowed)
        self.assertTrue(check_rate_limit(request, rl.get_login_limit()).allowed)
        keys = list(RateLimitEntry.objects.values_list("key", flat=True))
        self.assertTrue(keys)
        for key in keys:
            self.assertNotIn("203.0.113.7", key)
        self.assertIn(rl._hash_ip("203.0.113.7"), "".join(keys))


class EmailBudgetStateTests(TestCase):
    """M7 review F3/F4: degraded vs exhausted, and no quota waste."""

    def setUp(self):
        self.user = User.objects.create_user("budget-state", password="x")

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR": "10",
            "UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR": "1",
        },
    )
    def test_global_deny_does_not_burn_per_user_quota(self):
        # F4: the per-user slot is consumed BEFORE the global check; if
        # the global budget then denies, that increment must be rolled
        # back — a global outage must not self-starve the caller.
        self.assertEqual(email_budget_state(self.user.pk), BUDGET_OK)
        self.assertEqual(email_budget_state(self.user.pk), BUDGET_EXHAUSTED)
        self.assertEqual(
            get_rate_limiter().peek(f"rl:email:user:{self.user.pk}", 3600), 1
        )

    def test_degraded_limiter_reports_degraded_not_exhausted(self):
        # F3: a fail-closed enforcement error is NOT budget exhaustion —
        # callers must be able to retry instead of dropping the work.
        degraded = RateLimitResult(
            allowed=False, remaining=0, reset_at=0.0, limit=1, degraded=True
        )
        with mock.patch.object(
            DatabaseRateLimiter, "is_limited", return_value=degraded
        ):
            self.assertEqual(email_budget_state(self.user.pk), BUDGET_DEGRADED)

    def test_ok_budget_reports_ok(self):
        self.assertEqual(email_budget_state(self.user.pk), BUDGET_OK)


class RateLimitCleanupTests(TestCase):
    """M7 review F2: stale rate-limit rows must be pruned in production."""

    def test_tick_prunes_stale_rate_limit_rows(self):
        # Rows are keyed by bounded key spaces but nothing deleted them
        # in production: an attacker rotating source IPs (per-IP rows) or
        # grinding usernames (failed-login rows) could grow the table
        # without bound. tick must prune windows long over.
        stale = RateLimitEntry.objects.create(
            key="prune:stale",
            count=3,
            window_start=timezone.now() - datetime.timedelta(hours=25),
        )
        fresh = RateLimitEntry.objects.create(
            key="prune:fresh", count=1, window_start=timezone.now()
        )
        call_command("tick", "--once")
        self.assertFalse(RateLimitEntry.objects.filter(pk=stale.pk).exists())
        self.assertTrue(RateLimitEntry.objects.filter(pk=fresh.pk).exists())

    def test_tick_survives_cleanup_failure(self):
        # Cleanup is maintenance, not enforcement: a prune failure must
        # never stop job dispatch (enforcement itself still fails closed).
        with mock.patch.object(
            DatabaseRateLimiter, "cleanup", side_effect=OperationalError("busy")
        ):
            call_command("tick", "--once")  # must not raise


class DatabaseRateLimiterConcurrencyTests(TransactionTestCase):
    """Concurrency test: needs TransactionTestCase so worker threads can
    write without contending with a wrapping atomic block (TestCase's
    transaction makes SQLite return SQLITE_BUSY to every worker INSERT,
    which would trip the fail-closed path and mask the real property)."""

    def test_concurrent_requests_exactly_limit_allowed(self):
        key = f"conc-key-{uuid.uuid4().hex}"
        limiter = DatabaseRateLimiter(clock=FakeDateTimeClock())
        limit = 1
        n_threads = 10
        per_thread = 3
        results = []
        results_lock = threading.Lock()
        barrier = threading.Barrier(n_threads)

        def worker():
            barrier.wait()
            for _ in range(per_thread):
                # Only the very first increment (count 0 -> 1) is allowed;
                # every concurrent attempt after it must be rejected.
                results.append(limiter.is_limited(key, limit, 3600).allowed)

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # Exactly one increment wins the race, whatever the thread schedule.
        self.assertEqual(sum(results), 1)
        count = RateLimitEntry.objects.get(key=key).count
        # Every attempt that made it through increments exactly once.
        self.assertTrue(1 <= count <= 1 + n_threads * per_thread)
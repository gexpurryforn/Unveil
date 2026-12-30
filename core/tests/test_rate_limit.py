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

import os
import threading
from unittest import mock

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import rate_limit as rl
from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    RateLimitEntry,
    RemovalRequest,
    ScheduledJob,
)
from core.rate_limit import (
    RateLimitConfig,
    RateLimiter,
    check_rate_limit,
    check_resource_limits,
    get_client_ip,
    get_rate_limiter,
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
            RateLimitEntry.objects.create(
                key="rl:dup-key", count=2, window_start=timezone.now(),
            )
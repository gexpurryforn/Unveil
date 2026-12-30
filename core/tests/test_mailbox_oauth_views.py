"""Tests for the OAuth consent routes (M8, spec §7.2/§10, Review Focus #3).

Runs exclusively against the in-process fake OAuth provider; real Google
endpoints are never contacted. Covers PKCE blob handling, single-use
state (replay/code-reuse rejection), provider/user mismatch, the
connection created on success, and generic error copies that never leak
provider response content.
"""

import json
import os
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.mail.providers import PROVIDERS, ProviderAdapter
from core.mail.oauth import generate_pkce
from core.models import MailboxConnection, ScheduledJob
from core.tests.oauth_test_server import FakeOAuthServer

ENV = {
    "UNVEIL_OAUTH_GOOGLE_CLIENT_ID": "cid-test",
    "UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET": "csecret-test",
}


class OAuthViewsTests(TestCase):
    def setUp(self):
        self.oath = FakeOAuthServer()
        self.oath.start()
        self.addCleanup(self.oath.stop)

        self.user = User.objects.create_user("oauth-user", password="x")
        self.other = User.objects.create_user("oauth-other", password="x")

        env_patch = mock.patch.dict(os.environ, ENV, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        test_adapter = ProviderAdapter(
            slug="gmail",
            display_name="Gmail",
            imap_host="imap.gmail.test.invalid",
            imap_port=993,
            auth_methods=("app_password", "oauth2"),
            oauth_client_id_env="UNVEIL_OAUTH_GOOGLE_CLIENT_ID",
            oauth_client_secret_env="UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET",
            authorize_url=f"{self.oath.base_url}/authorize",
            token_url=f"{self.oath.base_url}/token",
            revoke_url=f"{self.oath.base_url}/revoke",
            scopes="fake-scope",
            instructions="test",
        )
        provider_patch = mock.patch.dict(PROVIDERS, {"gmail": test_adapter})
        provider_patch.start()
        self.addCleanup(provider_patch.stop)

        self.client.force_login(self.user)

    # -- helpers -------------------------------------------------------------

    def _start(self, email="someone@gmail.test.invalid", user=None):
        c = user and None or self.client
        if user is not None:
            c = self.client
            c.force_login(user)
        return c.post(
            reverse("mailbox-oauth-start", args=["gmail"]), {"email": email}
        )

    def _consent_query(self, response):
        return parse_qs(urlparse(response.url).query)

    def _callback(self, state, code="authcode-1", slug="gmail", extra=None):
        params = {"code": code, "state": state}
        if extra:
            params.update(extra)
        return self.client.get(
            reverse("mailbox-oauth-callback", args=[slug]), params
        )

    # -- start ----------------------------------------------------------------

    def test_start_requires_configured_oauth(self):
        # Unconfigured provider: no OAuth, start must not work.
        response = self.client.post(
            reverse("mailbox-oauth-start", args=["outlook"]), {"email": "a@b.invalid"}
        )
        self.assertEqual(response.status_code, 404)
        # Unknown provider.
        response = self.client.post(
            reverse("mailbox-oauth-start", args=["nope"]), {"email": "a@b.invalid"}
        )
        self.assertEqual(response.status_code, 404)

    def test_start_redirects_to_consent_with_pkce_params(self):
        response = self._start()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(f"{self.oath.base_url}/authorize"))
        q = self._consent_query(response)
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["client_id"], ["cid-test"])
        self.assertEqual(q["scope"], ["fake-scope"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        challenge = q["code_challenge"][0]
        self.assertTrue(challenge)
        # redirect_uri points back at the real callback route.
        self.assertIn(
            reverse("mailbox-oauth-callback", args=["gmail"]), q["redirect_uri"][0]
        )

    def test_start_stores_single_use_blob(self):
        import base64
        import hashlib

        response = self._start()
        blob = self.client.session["mailbox_oauth"]
        self.assertEqual(blob["provider"], "gmail")
        self.assertEqual(blob["user_id"], self.user.pk)
        self.assertEqual(blob["email"], "someone@gmail.test.invalid")
        # S256 relation holds between stored verifier and sent challenge.
        q = self._consent_query(response)
        expected = (
            base64.urlsafe_b64encode(
                hashlib.sha256(blob["verifier"].encode()).digest()
            )
            .decode()
            .rstrip("=")
        )
        self.assertEqual(q["code_challenge"][0], expected)
        self.assertEqual(q["state"][0], blob["state"])

    def test_start_requires_email(self):
        response = self._start(email="")
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("mailbox"), response.url)
        self.assertNotIn("mailbox_oauth", self.client.session)

    def test_start_requires_login(self):
        self.client.logout()
        response = self.client.post(
            reverse("mailbox-oauth-start", args=["gmail"]), {"email": "a@b.invalid"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_start_rate_limited(self):
        # Adversarial-review fix #3: the rate-limit tier's own docstring
        # and the threat-model row claim OAuth start is covered — pin it.
        with mock.patch.dict(
            os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR": "1"}
        ):
            first = self.client.post(
                reverse("mailbox-oauth-start", args=["gmail"]),
                {"email": "someone@gmail.test.invalid"},
            )
            self.assertEqual(first.status_code, 302)
            second = self.client.post(
                reverse("mailbox-oauth-start", args=["gmail"]),
                {"email": "someone@gmail.test.invalid"},
            )
            self.assertEqual(second.status_code, 429)

    # -- callback: success ------------------------------------------------------

    def test_callback_success_creates_active_connection(self):
        start = self._start()
        state = self._consent_query(start)["state"][0]
        response = self._callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertIn("oauth=connected", response.url)

        conn = MailboxConnection.objects.get(user=self.user)
        self.assertEqual(conn.provider, MailboxConnection.Provider.GMAIL)
        self.assertEqual(conn.auth_method, MailboxConnection.AuthMethod.OAUTH2)
        self.assertEqual(conn.status, MailboxConnection.Status.ACTIVE)
        self.assertEqual(conn.email_address, "someone@gmail.test.invalid")
        # Tokens encrypted at rest; raw token never a substring.
        self.assertNotIn("access-marker", conn.secret)
        bundle = json.loads(conn.get_secret())
        self.assertEqual(bundle["access_token"], "access-marker")
        self.assertEqual(bundle["refresh_token"], "refresh-marker")
        # Cursor left uninitialized: the first poll adopts the epoch
        # forward-only (spec §7.2).
        self.assertEqual(conn.uid_validity, "")
        self.assertEqual(conn.last_uid, 0)
        # First poll enqueued.
        job = ScheduledJob.objects.get(job_type="email_poll", owner=self.user)
        self.assertEqual(job.payload["connection_id"], conn.pk)
        # Blob consumed (single use).
        self.assertNotIn("mailbox_oauth", self.client.session)

    def test_callback_replay_rejected(self):
        start = self._start()
        state = self._consent_query(start)["state"][0]
        first = self._callback(state)
        self.assertIn("oauth=connected", first.url)
        # Same state again: blob is gone -> rejected, no second exchange.
        exchanges_before = len(self.oath.recorded)
        second = self._callback(state)
        self.assertIn("oauth=error", second.url)
        self.assertEqual(len(self.oath.recorded), exchanges_before)
        self.assertEqual(MailboxConnection.objects.filter(user=self.user).count(), 1)

    def test_callback_state_mismatch_rejected(self):
        self._start()
        response = self._callback("not-the-state")
        self.assertIn("oauth=error", response.url)
        self.assertEqual(self.oath.recorded, [])
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_callback_state_check_is_constant_time(self):
        # M9 A-6: the state comparison goes through
        # hmac.compare_digest. Forcing the comparison to fail must
        # reject the callback even when the state is syntactically
        # valid — proving the decision runs through the constant-time
        # primitive, not a plain !=.
        from unittest import mock

        start = self._start()
        state = self._consent_query(start)["state"][0]
        with mock.patch(
            "core.mailbox_views.hmac.compare_digest", return_value=False
        ):
            response = self._callback(state)
        self.assertIn("oauth=error", response.url)
        self.assertEqual(self.oath.recorded, [])
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_callback_provider_mismatch_rejected(self):
        start = self._start()
        state = self._consent_query(start)["state"][0]
        # Valid gmail state presented to the outlook callback route.
        response = self._callback(state, slug="outlook")
        self.assertIn("oauth=error", response.url)
        self.assertEqual(self.oath.recorded, [])

    def test_callback_cross_user_rejected(self):
        start = self._start()  # blob bound to self.user
        state = self._consent_query(start)["state"][0]
        # Another user's session presents the same state.
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("mailbox-oauth-callback", args=["gmail"]),
            {"code": "authcode-1", "state": state},
        )
        self.assertIn("oauth=error", response.url)
        self.assertEqual(self.oath.recorded, [])
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_callback_authorization_code_reuse_rejected(self):
        # First exchange succeeds; a replay of the SAME code from another
        # session gets invalid_grant from the provider and must not create
        # a connection.
        self.oath.token_responses = [
            (200, {"access_token": "a1", "refresh_token": "r1", "expires_in": 3600, "scope": "s"}),
            (400, {"error": "invalid_grant"}),
        ]
        start1 = self._start()
        state1 = self._consent_query(start1)["state"][0]
        first = self._callback(state1, code="shared-code")
        self.assertIn("oauth=connected", first.url)

        # Fresh session/user replays the same code.
        client2 = self.client.__class__()
        client2.force_login(self.other)
        resp2 = client2.post(
            reverse("mailbox-oauth-start", args=["gmail"]),
            {"email": "someone@gmail.test.invalid"},
        )
        state2 = self._consent_query(resp2)["state"][0]
        second = client2.get(
            reverse("mailbox-oauth-callback", args=["gmail"]),
            {"code": "shared-code", "state": state2},
        )
        self.assertIn("oauth=error", second.url)
        self.assertEqual(MailboxConnection.objects.filter(user=self.other).count(), 0)

    def test_callback_error_param_rejected_without_exchange(self):
        start = self._start()
        state = self._consent_query(start)["state"][0]
        response = self._callback(state, extra={"error": "access_denied"})
        self.assertIn("oauth=error", response.url)
        self.assertEqual(self.oath.recorded, [])
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_callback_oauth_error_generic_copy(self):
        self.oath.token_responses = [(500, b"boom-marker-SECRET")]
        start = self._start()
        state = self._consent_query(start)["state"][0]
        with self.assertLogs("core.mailbox_views", level="DEBUG") as captured:
            response = self._callback(state)
        self.assertIn("oauth=error", response.url)
        # Provider response content never reaches the page or the logs.
        self.assertNotIn("boom-marker", response.content.decode())
        self.assertNotIn("boom-marker", "\n".join(captured.output))

    def test_callback_requires_login(self):
        start = self._start()
        state = self._consent_query(start)["state"][0]
        self.client.logout()
        response = self.client.get(
            reverse("mailbox-oauth-callback", args=["gmail"]),
            {"code": "c", "state": state},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    # -- template wiring --------------------------------------------------------

    def test_oauth_button_hidden_when_not_configured(self):
        # Remove the client-id env: page must not offer the OAuth button.
        env = dict(os.environ)
        env.pop("UNVEIL_OAUTH_GOOGLE_CLIENT_ID", None)
        with mock.patch.dict(os.environ, env, clear=True):
            response = self.client.get(reverse("mailbox"))
        body = response.content.decode()
        self.assertNotIn(reverse("mailbox-oauth-start", args=["gmail"]), body)

    def test_oauth_button_shown_when_configured(self):
        response = self.client.get(reverse("mailbox"))
        self.assertContains(response, reverse("mailbox-oauth-start", args=["gmail"]))
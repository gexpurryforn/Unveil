"""Tests for the OAuth2 core (M8, spec §4.2/§7.2).

Runs exclusively against the in-process fake OAuth server — never real
Google/Microsoft endpoints (spec §11.2).
"""

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

from django.test import TestCase

import core.mail.oauth as oauth_mod
from core.mail.oauth import (
    OAuthError,
    TokenBundle,
    build_consent_url,
    exchange_code,
    generate_pkce,
    refresh,
    revoke_google,
)
from core.mail.providers import PROVIDERS, ProviderAdapter
from core.tests.oauth_test_server import FakeOAuthServer

DEFAULT_TOKEN_RESPONSE = {
    "access_token": "access-marker",
    "refresh_token": "refresh-marker",
    "expires_in": 3600,
    "scope": "fake-scope",
    "token_type": "Bearer",
}


class OAuthTestBase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = FakeOAuthServer()
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.server.reset()
        self.provider = ProviderAdapter(
            slug="fake",
            display_name="Fake",
            imap_host="imap.fake.invalid",
            imap_port=993,
            auth_methods=("oauth2",),
            oauth_client_id_env="",
            oauth_client_secret_env="",
            authorize_url=f"{self.server.base_url}/authorize",
            token_url=f"{self.server.base_url}/token",
            revoke_url=f"{self.server.base_url}/revoke",
            scopes="fake-scope",
            instructions="",
        )


class PKCETests(OAuthTestBase):
    def test_pkce_s256_correct(self):
        verifier, challenge = generate_pkce()
        self.assertTrue(43 <= len(verifier) <= 128)
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        self.assertEqual(challenge, expected)

    def test_pkce_verifier_is_random(self):
        self.assertNotEqual(generate_pkce()[0], generate_pkce()[0])


class ConsentURLTests(OAuthTestBase):
    def test_consent_url_params(self):
        url = build_consent_url(
            self.provider,
            client_id="cid",
            redirect_uri="https://unveil.invalid/mailbox/oauth/fake/callback/",
            state="st4te",
            code_challenge="ch411enge",
        )
        parsed = urlparse(url)
        self.assertEqual(f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
                         f"{self.server.base_url}/authorize")
        q = parse_qs(parsed.query)
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["client_id"], ["cid"])
        self.assertEqual(
            q["redirect_uri"],
            ["https://unveil.invalid/mailbox/oauth/fake/callback/"],
        )
        self.assertEqual(q["scope"], ["fake-scope"])
        self.assertEqual(q["state"], ["st4te"])
        self.assertEqual(q["code_challenge"], ["ch411enge"])
        self.assertEqual(q["code_challenge_method"], ["S256"])


class ExchangeTests(OAuthTestBase):
    def _exchange(self, **kw):
        params = dict(
            client_id="cid",
            client_secret="csecret",
            code="thecode",
            redirect_uri="https://unveil.invalid/cb/",
            code_verifier="theverifier",
        )
        params.update(kw)
        return exchange_code(self.provider, **params)

    def test_exchange_success(self):
        bundle = self._exchange()
        self.assertIsInstance(bundle, TokenBundle)
        self.assertEqual(bundle.access_token, "access-marker")
        self.assertEqual(bundle.refresh_token, "refresh-marker")
        self.assertEqual(bundle.expires_in, 3600)
        self.assertEqual(bundle.scope, "fake-scope")
        # The request carried the authorization_code grant + PKCE verifier.
        body = self.server.recorded[0]["body"].decode()
        form = parse_qs(body)
        self.assertEqual(form["grant_type"], ["authorization_code"])
        self.assertEqual(form["code"], ["thecode"])
        self.assertEqual(form["code_verifier"], ["theverifier"])
        self.assertEqual(form["client_id"], ["cid"])
        self.assertEqual(form["redirect_uri"], ["https://unveil.invalid/cb/"])

    def test_exchange_invalid_grant(self):
        self.server.token_responses = [(400, {"error": "invalid_grant"})]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertEqual(ctx.exception.code, "invalid_grant")

    def test_exchange_provider_error(self):
        self.server.token_responses = [(400, {"error": "access_denied"})]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertEqual(ctx.exception.code, "provider_error")

    def test_exchange_http_error_non_json(self):
        self.server.token_responses = [(500, b"boom")]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertEqual(ctx.exception.code, "http_error")

    def test_exchange_garbage_body(self):
        self.server.token_responses = [(200, b"not json")]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertEqual(ctx.exception.code, "invalid_response")

    def test_exchange_oversized_response_fails_safely(self):
        # M9 B-4 (gap fill): the 64 KiB response cap is enforced
        # end-to-end — a provider (or a hostile/misconfigured endpoint)
        # sending a huge body must fail with a machine code, never hang
        # or store a partial token.
        huge = {"access_token": "x" * (70 * 1024), "expires_in": 3600}
        self.server.token_responses = [(200, huge)]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertEqual(ctx.exception.code, "invalid_response")

    def test_exchange_missing_access_token(self):
        self.server.token_responses = [(200, {"expires_in": 3600})]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertEqual(ctx.exception.code, "invalid_response")

    def test_exchange_timeout(self):
        self.server.delay_seconds = 0.5
        with self.assertRaises(OAuthError) as ctx:
            self._exchange(timeout=0.2)
        self.assertEqual(ctx.exception.code, "timeout")

    def test_error_messages_never_contain_response_body(self):
        self.server.token_responses = [
            (
                400,
                {
                    "error": "access_denied",
                    "error_description": "MARKER-SECRET-STRING",
                },
            )
        ]
        with self.assertRaises(OAuthError) as ctx:
            self._exchange()
        self.assertNotIn("MARKER-SECRET-STRING", str(ctx.exception))
        self.assertEqual(ctx.exception.code, "provider_error")


class RefreshTests(OAuthTestBase):
    def test_refresh_success(self):
        bundle = refresh(
            self.provider, client_id="cid", client_secret="csecret",
            refresh_token="old-refresh",
        )
        self.assertEqual(bundle.access_token, "access-marker")
        form = parse_qs(self.server.recorded[0]["body"].decode())
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(form["refresh_token"], ["old-refresh"])

    def test_refresh_invalid_grant(self):
        self.server.token_responses = [(400, {"error": "invalid_grant"})]
        with self.assertRaises(OAuthError) as ctx:
            refresh(
                self.provider, client_id="cid", client_secret="csecret",
                refresh_token="revoked",
            )
        self.assertEqual(ctx.exception.code, "invalid_grant")

    def test_refresh_token_rotation_returned(self):
        self.server.token_responses = [
            (200, {"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})
        ]
        bundle = refresh(
            self.provider, client_id="cid", client_secret="csecret",
            refresh_token="r1",
        )
        self.assertEqual(bundle.refresh_token, "r2")


class RevokeTests(OAuthTestBase):
    def test_revoke_google_success_true(self):
        ok = revoke_google("thetoken", url=f"{self.server.base_url}/revoke")
        self.assertTrue(ok)
        form = parse_qs(self.server.recorded[0]["body"].decode())
        self.assertEqual(form["token"], ["thetoken"])

    def test_revoke_google_failure_false(self):
        self.server.revoke_status = 400
        self.assertFalse(
            revoke_google("thetoken", url=f"{self.server.base_url}/revoke")
        )

    def test_revoke_google_timeout_false(self):
        self.server.delay_seconds = 0.5
        self.assertFalse(
            revoke_google("thetoken", url=f"{self.server.base_url}/revoke", timeout=0.2)
        )

    def test_revoke_google_connection_error_false(self):
        # Unroutable port: must return False, never raise.
        self.assertFalse(revoke_google("t", url="http://127.0.0.1:1/revoke"))


class MicrosoftNoRevocationTests(TestCase):
    def test_no_microsoft_revocation_function(self):
        self.assertFalse(hasattr(oauth_mod, "revoke_microsoft"))

    def test_outlook_revoke_url_empty(self):
        self.assertEqual(PROVIDERS["outlook"].revoke_url, "")

    def test_google_revoke_url_is_official_endpoint(self):
        self.assertEqual(
            PROVIDERS["gmail"].revoke_url, "https://oauth2.googleapis.com/revoke"
        )
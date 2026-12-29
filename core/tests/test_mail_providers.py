"""Tests for the provider adapter registry (M8, spec §7.1/§4)."""

import os
from unittest import mock

from django.test import TestCase

from core.mail.providers import (
    PROVIDERS,
    OAuthNotConfigured,
    get_provider,
    oauth_configured,
    oauth_settings,
)


class ProviderRegistryTests(TestCase):
    def test_registry_keys(self):
        self.assertEqual(set(PROVIDERS.keys()), {"gmail", "outlook", "generic"})

    def test_gmail_adapter_values(self):
        g = PROVIDERS["gmail"]
        self.assertEqual(g.slug, "gmail")
        self.assertEqual(g.imap_host, "imap.gmail.com")
        self.assertEqual(g.imap_port, 993)
        self.assertEqual(g.auth_methods, ("app_password", "oauth2"))
        self.assertEqual(g.oauth_client_id_env, "UNVEIL_OAUTH_GOOGLE_CLIENT_ID")
        self.assertEqual(
            g.oauth_client_secret_env, "UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET"
        )
        self.assertEqual(
            g.authorize_url, "https://accounts.google.com/o/oauth2/v2/auth"
        )
        self.assertEqual(g.token_url, "https://oauth2.googleapis.com/token")
        self.assertEqual(g.revoke_url, "https://oauth2.googleapis.com/revoke")
        self.assertEqual(g.scopes, "https://www.googleapis.com/auth/gmail.readonly")

    def test_outlook_adapter_values(self):
        o = PROVIDERS["outlook"]
        self.assertEqual(o.imap_host, "outlook.office365.com")
        self.assertEqual(o.imap_port, 993)
        # Outlook accepts OAuth2 ONLY (basic auth dead since 2024-09-16).
        self.assertEqual(o.auth_methods, ("oauth2",))
        self.assertEqual(
            o.oauth_client_id_env, "UNVEIL_OAUTH_MICROSOFT_CLIENT_ID"
        )
        self.assertEqual(
            o.oauth_client_secret_env, "UNVEIL_OAUTH_MICROSOFT_CLIENT_SECRET"
        )
        self.assertEqual(
            o.authorize_url,
            "https://login.microsoftonline.com/common/oauth2/v2/authorize",
        )
        self.assertEqual(
            o.token_url,
            "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        )
        # No app-callable revocation exists for Microsoft personal
        # accounts (spec §4.6): disconnect is local deletion only.
        self.assertEqual(o.revoke_url, "")
        self.assertEqual(
            o.scopes,
            "https://outlook.office.com/IMAP.AccessAsUser.All offline_access",
        )

    def test_generic_adapter_values(self):
        g = PROVIDERS["generic"]
        self.assertEqual(g.imap_host, "")  # user-supplied
        self.assertEqual(g.imap_port, 993)
        self.assertEqual(g.auth_methods, ("app_password",))
        self.assertEqual(g.oauth_client_id_env, "")
        self.assertEqual(g.oauth_client_secret_env, "")
        self.assertEqual(g.authorize_url, "")
        self.assertEqual(g.token_url, "")
        self.assertEqual(g.revoke_url, "")
        self.assertEqual(g.scopes, "")

    def test_instructions_are_static_plain_text(self):
        for slug, adapter in PROVIDERS.items():
            self.assertTrue(adapter.instructions.strip(), slug)
            # Static copy only: no fetched content, no markdown links that
            # imply live behavior. URLs may appear as plain text guidance.
            self.assertNotIn("<", adapter.instructions, slug)

    def test_get_provider_unknown_raises(self):
        with self.assertRaises(ValueError):
            get_provider("nope")

    def test_get_provider_known(self):
        self.assertEqual(get_provider("gmail").slug, "gmail")


class OAuthConfigTests(TestCase):
    def setUp(self):
        self._clean = {
            "UNVEIL_OAUTH_GOOGLE_CLIENT_ID": None,
            "UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET": None,
            "UNVEIL_OAUTH_MICROSOFT_CLIENT_ID": None,
            "UNVEIL_OAUTH_MICROSOFT_CLIENT_SECRET": None,
        }

    def test_oauth_not_configured_when_env_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in self._clean:
                os.environ.pop(key, None)
            self.assertFalse(oauth_configured(PROVIDERS["gmail"]))
            self.assertFalse(oauth_configured(PROVIDERS["outlook"]))
            # generic has no OAuth at all
            self.assertFalse(oauth_configured(PROVIDERS["generic"]))

    def test_oauth_configured_when_both_set(self):
        env = {
            "UNVEIL_OAUTH_GOOGLE_CLIENT_ID": "cid",
            "UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET": "csecret",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            self.assertTrue(oauth_configured(PROVIDERS["gmail"]))
            settings = oauth_settings(PROVIDERS["gmail"])
            self.assertEqual(settings, ("cid", "csecret"))

    def test_half_configured_is_not_configured(self):
        env = {"UNVEIL_OAUTH_MICROSOFT_CLIENT_ID": "cid"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("UNVEIL_OAUTH_MICROSOFT_CLIENT_SECRET", None)
            self.assertFalse(oauth_configured(PROVIDERS["outlook"]))

    def test_oauth_settings_raises_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("UNVEIL_OAUTH_GOOGLE_CLIENT_ID", None)
            os.environ.pop("UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET", None)
            with self.assertRaises(OAuthNotConfigured):
                oauth_settings(PROVIDERS["gmail"])


class ConsentUrlParamTests(TestCase):
    """Adversarial-review fix #1: Google issues NO refresh token unless
    the consent URL carries access_type=offline. Pinned on the REAL
    adapter (the OAuth view tests use fake adapters with fake URLs)."""

    def _query(self, slug):
        from urllib.parse import parse_qs, urlparse

        from core.mail.oauth import build_consent_url

        url = build_consent_url(
            PROVIDERS[slug],
            client_id="cid",
            redirect_uri="https://unveil.invalid/cb/",
            state="st",
            code_challenge="ch",
        )
        return parse_qs(urlparse(url).query)

    def test_gmail_consent_requests_refresh_token(self):
        q = self._query("gmail")
        self.assertEqual(q["access_type"], ["offline"])
        # prompt=consent forces re-consent so a refresh token is (re)issued
        # instead of Google silently reusing the prior grant.
        self.assertEqual(q["prompt"], ["consent"])

    def test_outlook_consent_has_no_access_type_param(self):
        # Microsoft's mechanism is the offline_access SCOPE (already in
        # the gmail/outlook scope strings), not an access_type param.
        q = self._query("outlook")
        self.assertNotIn("access_type", q)
        self.assertIn("offline_access", q["scope"][0])
import base64
import importlib
import os
from unittest import mock

from django.test import SimpleTestCase

import unveil.settings as settings_module

STRONG_SECRET = "Aa1!Bb2@Cc3#Dd4$Ee5%Ff6^Gg7&Hh8*Ii9Jj0"
VALID_MASTER_KEY = base64.b64encode(bytes(range(32))).decode()


def reload_with(env_overrides):
    env = {
        k: v for k, v in os.environ.items() if not k.startswith("UNVEIL_")
    }
    env.update(env_overrides)
    with mock.patch.dict(os.environ, env, clear=True):
        return importlib.reload(settings_module)


class ProdSettingsTests(SimpleTestCase):
    def reload_expecting_error(self, env_overrides):
        try:
            with self.assertRaises(RuntimeError):
                reload_with(env_overrides)
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_prod_rejects_short_secret_key(self):
        self.reload_expecting_error(
            {
                "UNVEIL_ENV": "prod",
                "UNVEIL_SECRET_KEY": "short",
                "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
            }
        )

    def test_prod_requires_master_key_at_startup(self):
        self.reload_expecting_error(
            {
                "UNVEIL_ENV": "prod",
                "UNVEIL_SECRET_KEY": STRONG_SECRET,
            }
        )

    def test_prod_rejects_wildcard_allowed_hosts(self):
        self.reload_expecting_error(
            {
                "UNVEIL_ENV": "prod",
                "UNVEIL_SECRET_KEY": STRONG_SECRET,
                "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
                "UNVEIL_ALLOWED_HOSTS": "*",
            }
        )

    def test_unknown_env_rejected(self):
        self.reload_expecting_error({"UNVEIL_ENV": "staging"})

    def test_invalid_email_port_rejected_clearly(self):
        self.reload_expecting_error(
            {"UNVEIL_ENV": "dev", "UNVEIL_EMAIL_PORT": "not-a-number"}
        )

    def test_prod_rejects_repeated_pattern_secret_key(self):
        self.reload_expecting_error(
            {
                "UNVEIL_ENV": "prod",
                "UNVEIL_SECRET_KEY": "Ab3!xY9k" * 5,
                "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
            }
        )

    def test_csrf_cookie_is_httponly(self):
        try:
            module = reload_with({"UNVEIL_ENV": "dev"})
            self.assertTrue(module.CSRF_COOKIE_HTTPONLY)
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_prod_email_defaults_are_tls_and_587(self):
        # M9 S-5: prod outbound mail defaults to TLS-on + the 587
        # submission port — identity letters must not traverse plaintext
        # SMTP unless the operator explicitly opts out.
        try:
            module = reload_with(
                {
                    "UNVEIL_ENV": "prod",
                    "UNVEIL_SECRET_KEY": STRONG_SECRET,
                    "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
                    "UNVEIL_EMAIL_HOST": "smtp.example.invalid",
                }
            )
            self.assertTrue(module.EMAIL_USE_TLS)
            self.assertEqual(module.EMAIL_PORT, 587)
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_prod_email_defaults_are_env_overridable(self):
        try:
            module = reload_with(
                {
                    "UNVEIL_ENV": "prod",
                    "UNVEIL_SECRET_KEY": STRONG_SECRET,
                    "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
                    "UNVEIL_EMAIL_USE_TLS": "0",
                    "UNVEIL_EMAIL_PORT": "25",
                }
            )
            self.assertFalse(module.EMAIL_USE_TLS)
            self.assertEqual(module.EMAIL_PORT, 25)
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_dev_email_defaults_unchanged(self):
        try:
            module = reload_with({"UNVEIL_ENV": "dev"})
            self.assertFalse(module.EMAIL_USE_TLS)
            self.assertEqual(module.EMAIL_PORT, 25)
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_proxy_ssl_opt_in_enables_header_and_redirect(self):
        # M9 A-4 ruling: built-in HTTPS enforcement is opt-in and
        # requires the proxy header (enabling the redirect without it
        # would loop behind a TLS-terminating proxy).
        try:
            module = reload_with(
                {
                    "UNVEIL_ENV": "prod",
                    "UNVEIL_SECRET_KEY": STRONG_SECRET,
                    "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
                    "UNVEIL_TRUST_PROXY_SSL": "1",
                }
            )
            self.assertEqual(
                module.SECURE_PROXY_SSL_HEADER,
                ("HTTP_X_FORWARDED_PROTO", "https"),
            )
            self.assertTrue(module.SECURE_SSL_REDIRECT)
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_proxy_ssl_default_off(self):
        try:
            module = reload_with(
                {
                    "UNVEIL_ENV": "prod",
                    "UNVEIL_SECRET_KEY": STRONG_SECRET,
                    "UNVEIL_MASTER_KEY": VALID_MASTER_KEY,
                }
            )
            self.assertFalse(getattr(module, "SECURE_SSL_REDIRECT", False))
            self.assertIsNone(getattr(module, "SECURE_PROXY_SSL_HEADER", None))
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

    def test_email_settings_from_env(self):
        try:
            module = reload_with(
                {
                    "UNVEIL_ENV": "dev",
                    "UNVEIL_EMAIL_HOST": "smtp.example.invalid",
                    "UNVEIL_EMAIL_USER": "mailer@example.invalid",
                    "UNVEIL_EMAIL_PASSWORD": "synthetic-not-real",
                    "UNVEIL_EMAIL_FROM": "unveil@example.invalid",
                    "UNVEIL_EMAIL_PORT": "2525",
                    "UNVEIL_EMAIL_USE_TLS": "1",
                }
            )
            self.assertTrue(module.EMAIL_BACKEND.endswith("smtp.EmailBackend"))
            self.assertEqual(module.EMAIL_HOST, "smtp.example.invalid")
            self.assertEqual(module.EMAIL_PORT, 2525)
            self.assertTrue(module.EMAIL_USE_TLS)
            self.assertEqual(module.DEFAULT_FROM_EMAIL, "unveil@example.invalid")
        finally:
            reload_with({"UNVEIL_ENV": "dev"})

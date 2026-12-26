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

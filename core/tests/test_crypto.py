import base64
import os
from unittest import mock

from django.test import SimpleTestCase

from core.crypto import VaultError, decrypt_text, encrypt_text

KEY_A = base64.b64encode(b"A" * 32).decode()
KEY_B = base64.b64encode(b"B" * 32).decode()


class CryptoTests(SimpleTestCase):
    def test_roundtrip(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_A}):
            token = encrypt_text('{"name": "Synthetic Person — ผู้ใช้"}')
            self.assertTrue(token.startswith("v1:"))
            self.assertEqual(decrypt_text(token), '{"name": "Synthetic Person — ผู้ใช้"}')

    def test_ciphertext_hides_plaintext(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_A}):
            token = encrypt_text("Syntheticsecretvalue123")
            self.assertNotIn("Syntheticsecretvalue123", token)

    def test_tampered_ciphertext_rejected(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_A}):
            token = encrypt_text("sensitive synthetic payload")
            parts = token.split(":")
            ct = parts[2]
            flipped = ("A" if ct[0] != "A" else "B") + ct[1:]
            tampered = ":".join([parts[0], parts[1], flipped])
            with self.assertRaises(VaultError):
                decrypt_text(tampered)

    def test_wrong_key_rejected(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_A}):
            token = encrypt_text("synthetic payload")
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_B}):
            with self.assertRaises(VaultError):
                decrypt_text(token)

    def test_missing_key_in_prod_raises(self):
        env = {k: v for k, v in os.environ.items() if k != "UNVEIL_MASTER_KEY"}
        env["UNVEIL_ENV"] = "prod"
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(VaultError):
                encrypt_text("synthetic")

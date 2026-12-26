import base64
import hashlib
import os
from unittest import mock

from django.test import SimpleTestCase

from core.crypto import VaultError, decrypt_text, encrypt_text

# Non-trivial keys: distinct bytes, not dev-derived, not repeated-byte.
KEY_A = base64.b64encode(bytes(range(32))).decode()
KEY_B = base64.b64encode(bytes(range(32, 64))).decode()
DEV_DERIVED_KEY = base64.b64encode(
    hashlib.sha256(b"unveil-dev-insecure-key").digest()
).decode()
ZERO_KEY = base64.b64encode(b"\x00" * 32).decode()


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

    def test_truncated_nonce_rejected_as_vault_error(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_A}):
            token = encrypt_text("synthetic payload")
            parts = token.split(":")
            truncated = f"v1:AA==:{parts[2]}"
            with self.assertRaises(VaultError):
                decrypt_text(truncated)
            with self.assertRaises(VaultError):
                decrypt_text(f"v1::{parts[2]}")

    def test_prod_rejects_dev_derived_key(self):
        with mock.patch.dict(
            os.environ,
            {"UNVEIL_ENV": "prod", "UNVEIL_MASTER_KEY": DEV_DERIVED_KEY},
        ):
            with self.assertRaises(VaultError):
                encrypt_text("synthetic")

    def test_prod_rejects_all_zero_key(self):
        with mock.patch.dict(
            os.environ,
            {"UNVEIL_ENV": "prod", "UNVEIL_MASTER_KEY": ZERO_KEY},
        ):
            with self.assertRaises(VaultError):
                encrypt_text("synthetic")

    def test_aad_mismatch_rejected(self):
        with mock.patch.dict(os.environ, {"UNVEIL_MASTER_KEY": KEY_A}):
            token = encrypt_text("synthetic", aad=b"unveil-profile-owner:1")
            self.assertEqual(
                decrypt_text(token, aad=b"unveil-profile-owner:1"), "synthetic"
            )
            with self.assertRaises(VaultError):
                decrypt_text(token, aad=b"unveil-profile-owner:2")

    def test_prod_rejects_low_distinct_byte_master_key(self):
        weak = base64.b64encode(b"AB" * 16).decode()
        with mock.patch.dict(
            os.environ, {"UNVEIL_ENV": "prod", "UNVEIL_MASTER_KEY": weak}
        ):
            with self.assertRaises(VaultError):
                encrypt_text("synthetic")

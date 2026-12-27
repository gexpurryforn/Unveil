"""Tests for encrypted identifier storage on DiscoveryScan (M5)."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.models import DiscoveryScan


class DiscoveryIdentifierEncryptionTests(TestCase):
    def setUp(self):
        self.user_a = User.objects.create_user("enc-user-a", password="x")
        self.user_b = User.objects.create_user("enc-user-b", password="x")

    def make_scan(self, user, identifier_value="sensitive@example.invalid"):
        scan = DiscoveryScan.objects.create(
            user=user,
            identifier_type="email",
            identifier_value_hash="x" * 64,
            status="completed",
            started_at=timezone.now(),
        )
        scan.set_identifier_value(identifier_value)
        scan.save()
        return scan

    def test_scan_stores_encrypted_not_plaintext(self):
        scan = self.make_scan(self.user_a)
        row = DiscoveryScan.objects.only("identifier_value_encrypted").get(pk=scan.pk)
        self.assertNotIn("sensitive@example.invalid", row.identifier_value_encrypted)
        self.assertTrue(row.identifier_value_encrypted.startswith("v1:"))

    def test_get_identifier_value_roundtrips(self):
        scan = self.make_scan(self.user_a, "roundtrip@example.invalid")
        self.assertEqual(scan.get_identifier_value(), "roundtrip@example.invalid")

    def test_decryption_bound_to_owner(self):
        scan = self.make_scan(self.user_a, "bound@example.invalid")
        # Transplant ciphertext to another user's scan: AAD mismatch.
        scan.user = self.user_b
        scan.save()
        with self.assertRaises(Exception):
            scan.get_identifier_value()

    def test_hash_only_scan_has_no_encrypted_value(self):
        scan = DiscoveryScan.objects.create(
            user=self.user_a,
            identifier_type="email",
            identifier_value_hash="y" * 64,
            status="completed",
            started_at=timezone.now(),
        )
        self.assertEqual(scan.identifier_value_encrypted, "")
        with self.assertRaises(Exception):
            scan.get_identifier_value()

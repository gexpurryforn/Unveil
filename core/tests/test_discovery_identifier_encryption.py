"""Tests for encrypted identifier storage on DiscoveryScan (M5, M9).

M9 additions (findings V-1/V-2/V-3): the keyed HMAC identifier hash,
the removal of the plaintext ``identifier_matched`` finding column,
adapter-error redaction in stored scan state, and the 0025 data
migration that recomputes hashes from the last recoverable plaintext.
"""

import hashlib

from django.contrib.auth.models import User
from django.core.exceptions import FieldDoesNotExist
from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from core.crypto import identifier_hash
from core.discovery.adapters import FindingDraft
from core.discovery.engine import DiscoveryEngine
from core.models import DiscoveryFinding, DiscoveryScan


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


class _MarkerAdapter:
    """Fake adapter producing one finding carrying the raw identifier."""

    name = "marker-adapter"

    def __init__(self):
        self.marker = "marker-identifier@example.invalid"

    def run(self, identifier_value):
        return [
            FindingDraft(
                source=self.name,
                source_type="people_search",
                identifier_matched=identifier_value,
                match_value="Synthetic Person",
                confidence="unverified",
                evidence="",
                source_url="",
            )
        ]


class _BoomAdapter:
    """Fake adapter raising an exception carrying a sensitive marker."""

    name = "boom-adapter"

    def run(self, identifier_value):
        raise RuntimeError("secret-server-data leaked by adapter")


class IdentifierHashTests(TestCase):
    """M9 V-2: the scan identifier hash must be keyed, not dictionary-able."""

    def test_identifier_hash_is_deterministic_and_normalized(self):
        self.assertEqual(
            identifier_hash("Synthetic@Example.INVALID"),
            identifier_hash("  synthetic@example.invalid  "),
        )

    def test_identifier_hash_is_not_unsalted_sha256(self):
        # The pre-M9 hash was unsalted SHA-256 — trivially
        # rainbow-tableable for emails/phones. The keyed HMAC must not
        # equal it (and must stay 64 hex chars for field compatibility).
        value = "synthetic@example.invalid"
        plain = hashlib.sha256(value.strip().lower().encode()).hexdigest()
        keyed = identifier_hash(value)
        self.assertEqual(len(keyed), 64)
        self.assertNotEqual(keyed, plain)

    def test_identifier_hash_differs_per_value(self):
        self.assertNotEqual(
            identifier_hash("a@example.invalid"),
            identifier_hash("b@example.invalid"),
        )


class NoPlaintextIdentifierTests(TestCase):
    """M9 V-1: no stored row may carry the plaintext scanned identifier."""

    def setUp(self):
        self.user = User.objects.create_user("np-user", password="x")

    def test_finding_identifier_matched_column_removed(self):
        with self.assertRaises(FieldDoesNotExist):
            DiscoveryFinding._meta.get_field("identifier_matched")

    def test_engine_run_persists_no_plaintext_identifier(self):
        adapter = _MarkerAdapter()
        scan = DiscoveryEngine.run(
            self.user, "email", adapter.marker, adapters=[adapter]
        )
        scan.refresh_from_db()
        # Encrypted column holds ciphertext, never the plaintext.
        self.assertNotIn(adapter.marker, scan.identifier_value_encrypted)
        # Adapter results (served in the owner-only JSON API) carry none.
        self.assertNotIn(adapter.marker, str(scan.adapter_results))
        # Findings carry no plaintext identifier in any stored field.
        for finding in scan.findings.all():
            blob = f"{finding.source}{finding.source_type}{finding.match_value}{finding.evidence}{finding.source_url}"
            self.assertNotIn(adapter.marker, blob)

    def test_adapter_error_message_is_redacted(self):
        # M9 V-3: adapter exception text can carry server data; stored
        # scan state keeps only the exception class name.
        scan = DiscoveryEngine.run(
            self.user, "email", "x@example.invalid", adapters=[_BoomAdapter()]
        )
        scan.refresh_from_db()
        results = scan.adapter_results
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"])
        self.assertNotIn("secret-server-data", str(results))
        self.assertEqual(results[0]["message"], "RuntimeError")


class Migration0025Tests(TransactionTestCase):
    """M9: 0025 recomputes keyed hashes from the last recoverable
    plaintext (finding rows), keeps hashes for finding-less scans, and
    drops the plaintext column."""

    def test_recomputes_hashes_and_drops_column(self):
        # Migration node keys are full migration names, not numbers.
        before = ("core", "0024_alter_ratelimitentry_window_start")
        after = ("core", "0025_remove_discoveryfinding_identifier_matched")
        executor = MigrationExecutor(connections["default"])
        executor.migrate([before])
        state = executor.loader.project_state([before])
        apps = state.apps
        User = apps.get_model("auth", "User")
        Scan = apps.get_model("core", "DiscoveryScan")
        Finding = apps.get_model("core", "DiscoveryFinding")

        user = User.objects.create_user("mig-user", password="x")
        old = "mig@example.invalid"
        legacy_hash = hashlib.sha256(old.encode()).hexdigest()
        scan = Scan.objects.create(
            user=user,
            identifier_type="email",
            identifier_value_hash=legacy_hash,
            status="completed",
        )
        Finding.objects.create(
            scan=scan,
            source="s",
            source_type="t",
            identifier_matched=old,
            match_value="m",
            confidence="unverified",
        )
        # A scan with no findings: hash is unrecoverable, must be kept.
        orphan = Scan.objects.create(
            user=user,
            identifier_type="email",
            identifier_value_hash="keep-me",
            status="completed",
        )

        executor = MigrationExecutor(connections["default"])
        executor.migrate([after])
        head = executor.loader.project_state()
        ScanHead = head.apps.get_model("core", "DiscoveryScan")
        FindingHead = head.apps.get_model("core", "DiscoveryFinding")

        self.assertEqual(
            ScanHead.objects.get(pk=scan.pk).identifier_value_hash,
            identifier_hash(old),
        )
        self.assertEqual(
            ScanHead.objects.get(pk=orphan.pk).identifier_value_hash,
            "keep-me",
        )
        self.assertNotIn(
            "identifier_matched",
            [f.name for f in FindingHead._meta.get_fields()],
        )

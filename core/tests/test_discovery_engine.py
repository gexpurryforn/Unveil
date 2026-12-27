"""Discovery engine + adapters tests (M4a). Synthetic identifiers only."""

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from core.discovery.engine import DiscoveryEngine
from core.models import (
    Broker,
    DiscoveryFinding,
    DiscoveryScan,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
)


class EngineTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("engine-user", password="x")
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"emails": ["synthetic@example.invalid"]})
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="example-broker",
            name="Example Broker (fictional)",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "privacy@example.invalid",
                    "basis": "sourced",
                }
            ],
        )

    def test_engine_creates_scan_and_findings(self):
        scan = DiscoveryEngine.run(
            self.user, "email", "synthetic@example.invalid"
        )
        self.assertIsInstance(scan, DiscoveryScan)
        self.assertEqual(scan.user, self.user)
        self.assertEqual(scan.status, "completed")
        self.assertGreater(scan.source_count, 0)
        self.assertGreaterEqual(scan.finding_count, 0)

    def test_findings_have_provenance_and_confidence(self):
        scan = DiscoveryEngine.run(
            self.user, "email", "synthetic@example.invalid"
        )
        for finding in scan.findings.all():
            self.assertIn(finding.source, ["broker-registry", "haveibeenpwned"])
            self.assertIn(
                finding.confidence, ["verified", "sourced", "inferred", "unknown"]
            )
            self.assertTrue(finding.source_url or finding.evidence)
            self.assertIsNone(finding.dismissed)

    def test_duplicate_findings_deduplicated(self):
        scan1 = DiscoveryEngine.run(
            self.user, "email", "synthetic@example.invalid"
        )
        scan2 = DiscoveryEngine.run(
            self.user, "email", "synthetic@example.invalid"
        )
        # Same source+match_value should not duplicate within a scan.
        for scan in (scan1, scan2):
            seen = set()
            for f in scan.findings.all():
                key = (f.source, f.match_value)
                self.assertNotIn(key, seen)
                seen.add(key)

    def test_hibp_skipped_without_key(self):
        with override_settings(UNVEIL_HIBP_API_KEY=""):
            scan = DiscoveryEngine.run(
                self.user, "email", "synthetic@example.invalid"
            )
            hibp_findings = scan.findings.filter(source="haveibeenpwned")
            # HIBP adapter skips gracefully without a key: no findings.
            self.assertEqual(hibp_findings.count(), 0)
            # Scan still completes with other adapters.
            self.assertEqual(scan.status, "completed")

    def test_scan_is_owner_scoped(self):
        other = User.objects.create_user("engine-other", password="x")
        DiscoveryEngine.run(self.user, "email", "synthetic@example.invalid")
        DiscoveryEngine.run(other, "email", "other@example.invalid")
        self.assertEqual(
            DiscoveryScan.objects.filter(user=self.user).count(), 1
        )
        self.assertEqual(
            DiscoveryScan.objects.filter(user=other).count(), 1
        )

    def test_no_raw_identifier_stored(self):
        DiscoveryEngine.run(
            self.user, "email", "sensitive-synthetic@example.invalid"
        )
        scan = DiscoveryScan.objects.latest("started_at")
        self.assertNotIn("sensitive-synthetic", scan.identifier_value_hash)
        self.assertEqual(len(scan.identifier_value_hash), 64)  # SHA-256 hex


class BreachAdapterTests(TestCase):
    def test_k_anonymity_prefix_only(self):
        from core.discovery.adapters.breach import breach_adapter

        drafts = breach_adapter("sensitive@example.invalid")
        for d in drafts:
            self.assertEqual(d.source, "haveibeenpwned")
            # No raw identifier in match_value.
            self.assertNotIn("@", d.match_value)

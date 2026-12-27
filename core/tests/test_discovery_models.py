"""Discovery models tests (M4a). Synthetic identifiers only."""

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import DiscoveryFinding, DiscoveryScan


class DiscoveryScanTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("disc-user", password="x")

    def test_scan_creation_defaults(self):
        scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="synthetic-hash-abc123",
        )
        self.assertEqual(scan.status, "pending")
        self.assertEqual(scan.source_count, 0)
        self.assertEqual(scan.finding_count, 0)
        self.assertIsNotNone(scan.started_at)
        self.assertIsNone(scan.finished_at)

    def test_scan_status_transitions(self):
        scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="synthetic-hash-abc123",
        )
        scan.status = "running"
        scan.save()
        scan.status = "completed"
        scan.finding_count = 3
        scan.save()
        scan.refresh_from_db()
        self.assertEqual(scan.status, "completed")
        self.assertEqual(scan.finding_count, 3)
        self.assertIsNotNone(scan.finished_at)

    def test_scan_owner_scoped(self):
        other = User.objects.create_user("disc-other", password="x")
        DiscoveryScan.objects.create(
            user=self.user, identifier_type="email", identifier_value_hash="hash-1"
        )
        DiscoveryScan.objects.create(
            user=other, identifier_type="email", identifier_value_hash="hash-2"
        )
        self.assertEqual(DiscoveryScan.objects.filter(user=self.user).count(), 1)
        self.assertEqual(DiscoveryScan.objects.filter(user=other).count(), 1)


class DiscoveryFindingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("disc-user-2", password="x")
        self.scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="synthetic-hash-def456",
        )

    def test_finding_confidence_choices(self):
        finding = DiscoveryFinding.objects.create(
            scan=self.scan,
            source="haveibeenpwned",
            source_type="breach",
            identifier_matched="synthetic@example.invalid",
            match_value="synthetic@example.invalid",
            confidence="unverified",
            evidence="Breach record contains email hash prefix match.",
            source_url="https://haveibeenpwned.com/",
        )
        self.assertEqual(finding.confidence, "unverified")
        self.assertFalse(finding.dismissed)
        self.assertIsNone(finding.dismissed_at)

    def test_finding_dismissal(self):
        finding = DiscoveryFinding.objects.create(
            scan=self.scan,
            source="broker-registry",
            source_type="people_search",
            identifier_matched="synthetic",
            match_value="Synthetic Person",
            confidence="sourced",
            evidence="Listed in broker registry with opt-out channel.",
            source_url="https://example.invalid/broker",
        )
        finding.dismissed = True
        finding.dismissed_reason = "Not my record — wrong address."
        finding.save()
        finding.refresh_from_db()
        self.assertTrue(finding.dismissed)
        self.assertIsNotNone(finding.dismissed_at)
        self.assertEqual(finding.dismissed_reason, "Not my record — wrong address.")

    def test_findings_belong_to_scan(self):
        other_scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="phone",
            identifier_value_hash="hash-other",
        )
        f1 = DiscoveryFinding.objects.create(
            scan=self.scan, source="a", source_type="b",
            identifier_matched="x", match_value="x", confidence="unverified",
            evidence="e", source_url="https://a.invalid",
        )
        f2 = DiscoveryFinding.objects.create(
            scan=other_scan, source="a", source_type="b",
            identifier_matched="x", match_value="x", confidence="unverified",
            evidence="e", source_url="https://a.invalid",
        )
        self.assertEqual(self.scan.findings.count(), 1)
        self.assertEqual(other_scan.findings.count(), 1)
        self.assertEqual(self.scan.findings.first(), f1)

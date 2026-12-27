"""Tests for cross-scan finding deduplication + first_seen_at (M5)."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.discovery.engine import DiscoveryEngine
from core.discovery.adapters import FindingDraft
from core.models import (
    Broker,
    DiscoveryFinding,
    DiscoveryScan,
    IdentityProfile,
)


class CrossScanDedupTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dedup-user", password="x")
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"emails": ["synthetic@example.invalid"]})
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="spokeo", name="Spokeo", regions=["US"],
            submission_channels=[{"channel": "web_form", "value": "https://x.invalid", "basis": "sourced"}],
        )

    def make_scan(self):
        scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="x" * 64,
            status="completed",
        )
        scan.set_identifier_value("synthetic@example.invalid")
        scan.save()
        return scan

    def _draft(self, source="broker-registry", match_value="synthetic@example.invalid", confidence="sourced"):
        return FindingDraft(
            source=source, source_type="people_search",
            identifier_matched="synthetic@example.invalid", match_value=match_value,
            confidence=confidence, evidence="registry fact",
            source_url="https://spokeo.com/optout",
        )

    def test_first_scan_gets_first_seen_at_now(self):
        scan1 = self.make_scan()
        t1 = timezone.now()
        eng = DiscoveryEngine()
        eng._persist_findings(scan1, [self._draft()])
        f = scan1.findings.first()
        self.assertIsNotNone(f.first_seen_at)
        self.assertTrue(abs((f.first_seen_at - t1).total_seconds()) < 60)

    def test_repeat_scan_keeps_original_first_seen_at(self):
        scan1 = self.make_scan()
        eng = DiscoveryEngine()
        eng._persist_findings(scan1, [self._draft()])
        f1 = scan1.findings.first()
        scan2 = self.make_scan()
        eng._persist_findings(scan2, [self._draft()])
        f2 = scan2.findings.first()
        self.assertIsNotNone(f2.first_seen_at)
        # first_seen_at points to the ORIGINAL finding's time, not scan2's
        self.assertTrue(abs((f2.first_seen_at - f1.first_seen_at).total_seconds()) < 60)

    def test_new_source_gets_new_first_seen_at(self):
        scan1 = self.make_scan()
        eng = DiscoveryEngine()
        eng._persist_findings(scan1, [self._draft(source="broker-registry", match_value="a@example.invalid")])
        scan2 = self.make_scan()
        eng._persist_findings(
            scan2,
            [self._draft(source="haveibeenpwned", match_value="b@example.invalid", confidence="sourced")],
        )
        f2 = scan2.findings.first()
        self.assertIsNotNone(f2.first_seen_at)
        # different source => first_seen_at is scan2's time
        self.assertTrue(abs((f2.first_seen_at - scan2.started_at).total_seconds()) < 60)

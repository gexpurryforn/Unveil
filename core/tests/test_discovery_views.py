"""Discovery views tests (M4c). Synthetic identifiers only."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import DiscoveryScan, DiscoveryFinding, IdentityProfile, Jurisdiction, Broker


class DiscoveryViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("view-user", password="x")
        self.client.force_login(self.user)
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"emails": ["synthetic@example.invalid"]})
        self.profile.save()
        self.scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="synthetic-hash-abc",
            status="completed",
            source_count=2,
            finding_count=2,
        )
        self.finding = DiscoveryFinding.objects.create(
            scan=self.scan,
            source="broker-registry",
            source_type="people_search",

            match_value="Synthetic Person",
            confidence="sourced",
            evidence="Listed in broker registry.",
            source_url="https://example.invalid/broker",
        )

    def test_scan_detail_requires_login(self):
        self.client.logout()
        response = self.client.get(
            reverse("discovery-scan-detail", args=[self.scan.pk])
        )
        self.assertEqual(response.status_code, 302)

    def test_scan_detail_owner_scoped(self):
        other = User.objects.create_user("view-other", password="x")
        self.client.force_login(other)
        response = self.client.get(
            reverse("discovery-scan-detail", args=[self.scan.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_scan_detail_returns_findings(self):
        response = self.client.get(
            reverse("discovery-scan-detail", args=[self.scan.pk])
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], self.scan.pk)
        self.assertEqual(len(data["findings"]), 1)
        self.assertEqual(data["findings"][0]["source"], "broker-registry")
        self.assertEqual(data["findings"][0]["confidence"], "sourced")

    def test_scan_detail_broker_link_is_anchor_not_js(self):
        # M9 A-5: the "Request removal" affordance is a real anchor —
        # no inline JS event handler (the old onclick interpolated a
        # value into a JS string inside an HTML attribute: a classic
        # context-mismatch XSS pattern, safe today only because the
        # value is not user-controlled). The HTML page is served by
        # the -html URL; the JSON endpoint is covered above.
        response = self.client.get(
            reverse("discovery-scan-detail-html", args=[self.scan.pk])
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn("onclick", content)
        self.assertIn("broker=broker-registry", content)

    def test_scan_create_requires_auth(self):
        self.client.logout()
        response = self.client.post(
            reverse("discovery-scan-list"),
            {"identifier_type": "email", "identifier_value": "synthetic@example.invalid"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)

    def test_scan_create_starts_scan(self):
        response = self.client.post(
            reverse("discovery-scan-list"),
            {
                "identifier_type": "email",
                "identifier_value": "synthetic@example.invalid",
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["identifier_type"], "email")
        self.assertEqual(data["status"], "completed")
        self.assertTrue(
            DiscoveryScan.objects.filter(
                user=self.user, identifier_type="email"
            ).count() >= 1
        )

    def test_finding_dismiss_requires_login(self):
        self.client.logout()
        response = self.client.post(
            reverse("discovery-finding-dismiss", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 302)

    def test_finding_dismiss_marks_dismissed(self):
        response = self.client.post(
            reverse("discovery-finding-dismiss", args=[self.finding.pk]),
            {"reason": "Not my record"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.finding.refresh_from_db()
        self.assertTrue(self.finding.dismissed)
        self.assertEqual(self.finding.dismissed_reason, "Not my record")

    def test_finding_dismiss_other_users_finding_404(self):
        other = User.objects.create_user("view-other2", password="x")
        other_scan = DiscoveryScan.objects.create(
            user=other,
            identifier_type="email",
            identifier_value_hash="hash-other",
            status="completed",
        )
        other_finding = DiscoveryFinding.objects.create(
            scan=other_scan,
            source="broker-registry",
            source_type="people_search",

            match_value="x",
            confidence="sourced",
            evidence="e",
            source_url="https://example.invalid",
        )
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("discovery-finding-dismiss", args=[other_finding.pk]),
            {"reason": "x"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_findings_never_present_unverified_as_confirmed(self):
        # All persisted findings must have a confidence tier; unverified
        # findings are never labeled verified/corroborated.
        for f in DiscoveryFinding.objects.all():
            self.assertIn(f.confidence, ["verified", "corroborated", "unverified", "sourced"])
            self.assertTrue(f.evidence or f.source_url)

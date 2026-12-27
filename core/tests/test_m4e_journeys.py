"""M4e end-to-end user-journey regression tests.

Synthetic identities exclusively — no real personal data, no live broker
contact. Covers the full public + authenticated website journey:
auth, CSRF, cross-account isolation, profile CRUD, discovery scans,
finding dismissal, broker browsing, removal authorization, lifecycle
transitions, and account deletion.
"""

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import (
    Broker,
    DiscoveryFinding,
    DiscoveryScan,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
    ScheduledJob,
)


class AuthJourneyTests(TestCase):
    """Authentication and session handling across public + gated pages."""

    def test_public_pages_accessible_without_login(self):
        for url in [reverse("landing"), reverse("login"), reverse("signup"),
                    reverse("password_reset")]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_gated_pages_redirect_to_login(self):
        for url in [reverse("dashboard"), reverse("profile-list"),
                    reverse("discovery-scan-form"), reverse("broker-list"),
                    reverse("removal-request-list"), reverse("settings")]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn("/accounts/login/", response.url)

    def test_signup_login_logout_session(self):
        # Sign up
        response = self.client.post(reverse("signup"), {
            "username": "synthetic-journey-user",
            "password1": "Xq7!vortex-42-banana-journey",
            "password2": "Xq7!vortex-42-banana-journey",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="synthetic-journey-user").exists())

        # Logged in after signup
        self.assertIn("_auth_user_id", self.client.session)

        # Log out via POST (CSRF-protected)
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_csrf_token_rendered_on_state_changing_forms(self):
        # Public forms render CSRF while anonymous
        for url in [reverse("login"), reverse("signup"), reverse("password_reset")]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertContains(response, "csrfmiddlewaretoken", msg_prefix=url)
        # Gated forms render CSRF once authenticated
        self.client.post(reverse("signup"), {
            "username": "csrf-synthetic",
            "password1": "Xq7!vortex-42-banana",
            "password2": "Xq7!vortex-42-banana",
        })
        for url in [reverse("profile-create"), reverse("removal-request-create"),
                    reverse("account-delete")]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertContains(response, "csrfmiddlewaretoken", msg_prefix=url)


class ProfileCrudJourneyTests(TestCase):
    """Owner-scoped identity profile CRUD."""

    def setUp(self):
        self.user = User.objects.create_user("synthetic-profile-owner", password="x")
        self.other = User.objects.create_user("synthetic-profile-other", password="x")
        self.client.force_login(self.user)

    def test_create_shows_empty_state_then_created_profile(self):
        response = self.client.get(reverse("profile-list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No identities")

        response = self.client.post(reverse("profile-create"), {
            "label": "Synthetic identity",
            "legal_name": "Synthetic Person",
            "emails": "synthetic@example.invalid",
            "phones": "+1-555-0100",
            "addresses": "123 Synthetic Street",
            "date_of_birth": "1990-01-15",
        })
        self.assertEqual(response.status_code, 302)
        profile = IdentityProfile.objects.get(owner=self.user, label="Synthetic identity")

        # Detail: label present, plaintext values never rendered
        response = self.client.get(reverse("profile-detail", args=[profile.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Synthetic identity")
        self.assertNotContains(response, "Synthetic Person")
        self.assertNotContains(response, "synthetic@example.invalid")

        # Edit works
        response = self.client.post(reverse("profile-update", args=[profile.pk]), {
            "label": "Updated synthetic identity",
            "legal_name": "Synthetic Person",
            "emails": "synthetic@example.invalid",
        })
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.label, "Updated synthetic identity")

    def test_cross_account_profile_isolation(self):
        theirs = IdentityProfile.objects.create(owner=self.other, label="Theirs")
        response = self.client.get(reverse("profile-detail", args=[theirs.pk]))
        self.assertEqual(response.status_code, 404)

        response = self.client.post(reverse("profile-update", args=[theirs.pk]), {
            "label": "hacked", "legal_name": "X",
        })
        self.assertEqual(response.status_code, 404)

        response = self.client.post(reverse("profile-delete", args=[theirs.pk]))
        self.assertEqual(response.status_code, 404)

    def test_delete_own_profile(self):
        profile = IdentityProfile.objects.create(owner=self.user, label="To delete")
        response = self.client.post(reverse("profile-delete", args=[profile.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(IdentityProfile.objects.filter(pk=profile.pk).exists())


class DiscoveryJourneyTests(TestCase):
    """Discovery scan creation, result review, confidence tiers, dismissal."""

    def setUp(self):
        self.user = User.objects.create_user("synthetic-disc-user", password="x")
        self.client.force_login(self.user)

    def test_scan_create_then_detail_shows_findings(self):
        response = self.client.post(reverse("discovery-scan-create"), {
            "identifier_type": "email",
            "identifier_value": "synthetic@example.invalid",
        })
        self.assertEqual(response.status_code, 302)
        scan = DiscoveryScan.objects.filter(user=self.user).first()
        self.assertIsNotNone(scan)

        response = self.client.get(reverse("discovery-scan-detail-html", args=[scan.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Discovery results")

    def test_findings_grouped_by_confidence_never_presented_as_confirmed(self):
        scan = DiscoveryScan.objects.create(
            user=self.user, identifier_type="email",
            identifier_value_hash="synthetic-hash", status="completed",
        )
        DiscoveryFinding.objects.create(
            scan=scan, source="Example Broker (fictional)", source_type="broker",
            identifier_matched="synthetic@example.invalid", match_value="synthetic@example.invalid",
            confidence="unverified", evidence="candidate match only",
        )
        DiscoveryFinding.objects.create(
            scan=scan, source="Primary Registry", source_type="registry",
            identifier_matched="synthetic@example.invalid", match_value="synthetic@example.invalid",
            confidence="verified", evidence="confirmed against primary source",
        )
        response = self.client.get(reverse("discovery-scan-detail-html", args=[scan.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Unverified")
        self.assertContains(response, "Verified")
        # Confidence tier labels present; no "confirmed exposure" overclaim
        self.assertNotContains(response, "confirmed exposure")

    def test_finding_dismissal_removes_from_active_list(self):
        scan = DiscoveryScan.objects.create(
            user=self.user, identifier_type="email",
            identifier_value_hash="synthetic-hash", status="completed",
        )
        finding = DiscoveryFinding.objects.create(
            scan=scan, source="Example Broker (fictional)", source_type="broker",
            identifier_matched="synthetic@example.invalid", match_value="synthetic@example.invalid",
            confidence="unverified", evidence="candidate only",
        )
        response = self.client.post(
            reverse("discovery-finding-dismiss", args=[finding.pk]),
            {"reason": "not a match"},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertTrue(finding.dismissed)
        self.assertEqual(finding.dismissed_reason, "not a match")

    def test_cross_account_scan_isolation(self):
        other = User.objects.create_user("synthetic-disc-other", password="x")
        scan = DiscoveryScan.objects.create(
            user=other, identifier_type="email",
            identifier_value_hash="other-hash", status="completed",
        )
        response = self.client.get(reverse("discovery-scan-detail-html", args=[scan.pk]))
        self.assertEqual(response.status_code, 404)


class RemovalRequestJourneyTests(TestCase):
    """Removal request create, authorize, lifecycle, disclosure clarity."""

    def setUp(self):
        self.user = User.objects.create_user("synthetic-removal-user", password="x")
        self.client.force_login(self.user)
        self.profile = IdentityProfile.objects.create(owner=self.user, label="Synthetic profile")
        self.profile.set_payload({"legal_name": "Synthetic Person"})
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="example-broker", name="Example Broker (fictional)",
            submission_channels=[{"channel": "email", "value": "privacy@example.invalid", "basis": "sourced"}],
        )
        self.jurisdiction = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30,
        )

    def test_create_makes_draft_not_sent(self):
        response = self.client.post(reverse("removal-request-create"), {
            "profile": self.profile.pk,
            "broker": self.broker.pk,
            "jurisdiction": self.jurisdiction.pk,
            "channel": "email",
        })
        self.assertEqual(response.status_code, 302)
        req = RemovalRequest.objects.filter(profile=self.profile).first()
        self.assertIsNotNone(req)
        self.assertEqual(req.state, "DRAFT")

    def test_detail_shows_disclosure_and_state(self):
        req = RemovalRequest.objects.create(
            profile=self.profile, broker=self.broker,
            jurisdiction=self.jurisdiction, state="DRAFT",
        )
        response = self.client.get(reverse("removal-request-detail", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Example Broker (fictional)")
        self.assertContains(response, "Draft")
        self.assertContains(response, "Nothing has been sent")

    def test_authorize_transitions_draft_to_approved(self):
        req = RemovalRequest.objects.create(
            profile=self.profile, broker=self.broker,
            jurisdiction=self.jurisdiction, state="DRAFT",
        )
        response = self.client.post(reverse("removal-request-authorize", args=[req.pk]), {"confirm": "yes"})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")
        self.assertEqual(req.approved_by, self.user)

    def test_authorize_enqueues_submission_job_and_stays_approved(self):
        req = RemovalRequest.objects.create(
            profile=self.profile, broker=self.broker,
            jurisdiction=self.jurisdiction, state="DRAFT",
        )
        response = self.client.post(reverse("removal-request-authorize", args=[req.pk]), {"confirm": "yes"})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")  # not auto-sent
        job = ScheduledJob.objects.get(
            job_type="submission_send", payload__request_id=req.pk
        )
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        self.assertEqual(job.dedupe_key, f"submit:{req.pk}:{int(req.approved_at.timestamp())}")

    def test_cross_account_removal_isolation(self):
        other = User.objects.create_user("synthetic-removal-other", password="x")
        req = RemovalRequest.objects.create(
            profile=self.profile, broker=self.broker,
            jurisdiction=self.jurisdiction, state="DRAFT",
        )
        self.client.force_login(other)
        for url_name, args, method in [
            ("removal-request-detail", [req.pk], "get"),
            ("removal-request-authorize", [req.pk], "post"),
        ]:
            response = getattr(self.client, method)(reverse(url_name, args=args), {"confirm": "yes"})
            self.assertEqual(response.status_code, 404, url_name)


class AccountDeletionJourneyTests(TestCase):
    """Account deletion with password confirmation and data handling."""

    def setUp(self):
        self.user = User.objects.create_user("synthetic-delete-user", password="Xq7!vortex-42-banana-delete")
        profile = IdentityProfile.objects.create(owner=self.user, label="Synthetic profile")
        profile.set_payload({"legal_name": "Synthetic Person"})
        profile.save()
        self.client.force_login(self.user)

    def test_delete_requires_password_confirmation(self):
        response = self.client.post(reverse("account-delete"), {"password": "wrong-password"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(username="synthetic-delete-user").exists())

    def test_delete_removes_account_and_profiles(self):
        response = self.client.post(reverse("account-delete"), {"password": "Xq7!vortex-42-banana-delete"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(username="synthetic-delete-user").exists())
        self.assertEqual(IdentityProfile.objects.count(), 0)


class DashboardJourneyTests(TestCase):
    """Dashboard shows own data only and clear next steps."""

    def setUp(self):
        self.user = User.objects.create_user("synthetic-dash-user", password="x")
        self.client.force_login(self.user)

    def test_dashboard_shows_own_counts_only(self):
        other = User.objects.create_user("synthetic-dash-other", password="x")
        jurisdiction = Jurisdiction.objects.create(code="EU", name="EU", law_name="GDPR", deadline_days=30)
        broker = Broker.objects.create(slug="b", name="Broker")
        mine = IdentityProfile.objects.create(owner=self.user, label="Mine")
        RemovalRequest.objects.create(profile=mine, broker=broker, jurisdiction=jurisdiction, state="DRAFT")
        IdentityProfile.objects.create(owner=other, label="Theirs")

        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["profiles_count"], 1)
        self.assertEqual(response.context["requests_total"], 1)

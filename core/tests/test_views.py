from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import (
    Broker,
    BrokerFact,
    DiscoveryScan,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
)


class HealthAndAccessTests(TestCase):
    def test_healthz_ok(self):
        response = self.client.get("/healthz/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)


class DashboardAndBrokerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("viewer", password="x")
        self.other = User.objects.create_user("outsider", password="x")
        jurisdiction = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30
        )
        broker = Broker.objects.create(
            slug="example-people-search", name="Example People Search (fictional)"
        )
        Broker.objects.create(
            slug="example-marketing", name="Example Marketing (fictional)"
        )
        self.broker = broker
        mine = IdentityProfile.objects.create(owner=self.user, label="Mine")
        theirs = IdentityProfile.objects.create(owner=self.other, label="Theirs")
        RemovalRequest.objects.create(
            profile=mine, broker=broker, jurisdiction=jurisdiction
        )
        RemovalRequest.objects.create(
            profile=theirs, broker=broker, jurisdiction=jurisdiction, state="SENT"
        )

    def test_dashboard_counts_only_own_requests(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["state_counts"]["DRAFT"], 1)
        self.assertEqual(response.context["state_counts"]["SENT"], 0)
        self.assertEqual(response.context["profiles_count"], 1)

    def test_broker_list_search(self):
        self.client.force_login(self.user)
        response = self.client.get("/brokers/?q=people")
        slugs = [b.slug for b in response.context["brokers"]]
        self.assertEqual(slugs, ["example-people-search"])

    def test_broker_list_requires_login(self):
        response = self.client.get("/brokers/")
        self.assertEqual(response.status_code, 302)

    def test_broker_detail_ok(self):
        self.client.force_login(self.user)
        response = self.client.get("/brokers/example-people-search/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Example People Search (fictional)")

    def test_broker_detail_unknown_404(self):
        self.client.force_login(self.user)
        response = self.client.get("/brokers/no-such-broker/")
        self.assertEqual(response.status_code, 404)


class SignupTests(TestCase):
    def test_signup_creates_user(self):
        response = self.client.post(
            "/accounts/signup/",
            {
                "username": "synthetic-newbie",
                "password1": "Xq7!vortex-42-banana",
                "password2": "Xq7!vortex-42-banana",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="synthetic-newbie").exists())


class SignupHardeningTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("existing", password="x")

    def test_authenticated_user_cannot_signup(self):
        self.client.force_login(self.user)
        response = self.client.get("/accounts/signup/")
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            "/accounts/signup/",
            {
                "username": "second-account",
                "password1": "Xq7!vortex-42-banana",
                "password2": "Xq7!vortex-42-banana",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username="second-account").exists())

    def test_signup_lowercases_username(self):
        response = self.client.post(
            "/accounts/signup/",
            {
                "username": "MixedCase",
                "password1": "Xq7!vortex-42-banana",
                "password2": "Xq7!vortex-42-banana",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="mixedcase").exists())
        self.client.post("/accounts/logout/")
        self.client.post(
            "/accounts/login/",
            {"username": "mixedcase", "password": "Xq7!vortex-42-banana"},
        )
        self.assertIn("_auth_user_id", self.client.session)


class AccountDeletionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "delete-me", password="Xq7!vortex-42-banana"
        )
        profile = IdentityProfile.objects.create(owner=self.user, label="Main")
        profile.set_payload({"legal_name": "Synthetic Person"})
        profile.save()

    def test_delete_requires_login(self):
        response = self.client.get("/accounts/delete/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_wrong_password_keeps_account(self):
        self.client.force_login(self.user)
        self.client.post("/accounts/delete/", {"password": "wrong-password"})
        self.assertTrue(User.objects.filter(username="delete-me").exists())

    def test_correct_password_deletes_account_and_profiles(self):
        from core.models import AuditEvent

        self.client.force_login(self.user)
        response = self.client.post(
            "/accounts/delete/", {"password": "Xq7!vortex-42-banana"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(username="delete-me").exists())
        self.assertEqual(IdentityProfile.objects.count(), 0)
        event = AuditEvent.objects.get(action="account.delete")
        self.assertIsNone(event.actor)


class BrokerUrlSanitizationTests(TestCase):
    def test_javascript_opt_out_url_not_rendered_as_href(self):
        Broker.objects.create(
            slug="probe-broker",
            name="Probe Broker",
            opt_out_url="javascript:alert(1)",
            source_url="https://example.invalid/src",
            source_license="example-only",
        )
        user = User.objects.create_user("url-viewer", password="x")
        self.client.force_login(user)
        response = self.client.get("/brokers/probe-broker/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'href="javascript:')


class BrokerFactDetailTests(TestCase):
    def test_detail_shows_fact_basis_and_summary(self):
        broker = Broker.objects.create(
            slug="fact-broker",
            name="Fact Broker (fictional)",
            source_url="https://example.invalid/src",
            source_license="example-only",
        )
        BrokerFact.objects.create(
            broker=broker,
            field_name="opt_out_url",
            basis="sourced",
            summary="Listed on the example registry page.",
            source_url="https://example.invalid/source",
            source_license="example-only",
        )
        user = User.objects.create_user("fact-viewer", password="x")
        self.client.force_login(user)
        response = self.client.get("/brokers/fact-broker/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Listed on the example registry page.")
        self.assertContains(response, "sourced")


class LandingPageTests(TestCase):
    def test_landing_page_public(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Unveil")
        self.assertContains(response, "personal data")
        self.assertContains(response, "Create your account")


class ProfileCRUDTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("profile-user", password="x")
        self.client.force_login(self.user)

    def test_profile_list_empty(self):
        response = self.client.get("/profiles/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No identities")

    def test_profile_create_and_detail(self):
        self.client.post(
            "/profiles/create/",
            {
                "label": "Main identity",
                "legal_name": "Synthetic Person",
                "emails": "synthetic@example.invalid",
                "phones": "+1-555-0100",
                "addresses": "123 Synthetic Street",
                "date_of_birth": "1990-01-15",
            },
        )
        self.assertTrue(
            IdentityProfile.objects.filter(owner=self.user, label="Main identity").exists()
        )
        profile = IdentityProfile.objects.get(owner=self.user, label="Main identity")
        response = self.client.get(f"/profiles/{profile.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Main identity")
        # Payload is encrypted at rest - never plaintext
        self.assertNotContains(response, "Synthetic Person")
        self.assertNotContains(response, "synthetic@example.invalid")

    def test_profile_owner_isolation(self):
        other = User.objects.create_user("profile-other", password="x")
        profile = IdentityProfile.objects.create(owner=other, label="Theirs")
        self.client.force_login(self.user)
        response = self.client.get(f"/profiles/{profile.pk}/")
        self.assertEqual(response.status_code, 404)


class DiscoveryViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("disc-user", password="x")
        self.client.force_login(self.user)

    def test_scan_form_requires_login(self):
        self.client.logout()
        response = self.client.get("/discovery/scan/")
        self.assertEqual(response.status_code, 302)

    def test_scan_form_renders(self):
        response = self.client.get("/discovery/scan/new/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Start a discovery scan")
        self.assertContains(response, "email")
        self.assertContains(response, "phone")
        self.assertContains(response, "username")
        self.assertContains(response, "name")

    def test_scan_create_redirects_to_detail(self):
        response = self.client.post(
            "/discovery/scan/create/",
            {"identifier_type": "email", "identifier_value": "synthetic@example.invalid"},
        )
        self.assertEqual(response.status_code, 302)
        scan = DiscoveryScan.objects.filter(user=self.user).first()
        self.assertIsNotNone(scan)
        self.assertEqual(response.url, f"/discovery/scan/{scan.pk}/view/")

    def test_scan_detail_owner_scoped(self):
        scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="hash-123",
            status="completed",
        )
        response = self.client.get(f"/discovery/scan/{scan.pk}/view/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Discovery results")

    def test_scan_detail_other_user_404(self):
        other = User.objects.create_user("disc-other", password="x")
        scan = DiscoveryScan.objects.create(
            user=other,
            identifier_type="email",
            identifier_value_hash="hash-other",
            status="completed",
        )
        self.client.force_login(self.user)
        response = self.client.get(f"/discovery/scan/{scan.pk}/")
        self.assertEqual(response.status_code, 404)


class RemovalRequestTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("removal-user", password="x")
        self.client.force_login(self.user)
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"legal_name": "Synthetic Person"})
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="example-broker",
            name="Example Broker (fictional)",
            submission_channels=[
                {"channel": "email", "value": "privacy@example.invalid", "basis": "sourced"}
            ],
        )
        self.jurisdiction = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30
        )

    def test_removal_request_list_empty(self):
        response = self.client.get("/removal-requests/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No removal requests")

    def test_removal_request_create(self):
        response = self.client.post(
            "/removal-requests/create/",
            {
                "profile": self.profile.pk,
                "broker": self.broker.pk,
                "jurisdiction": self.jurisdiction.pk,
                "channel": "email",
            },
        )
        self.assertEqual(response.status_code, 302)
        req = RemovalRequest.objects.filter(profile=self.profile).first()
        self.assertIsNotNone(req)
        self.assertEqual(req.state, "DRAFT")

    def test_removal_request_detail_owner_isolation(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="DRAFT",
        )
        other = User.objects.create_user("removal-other", password="x")
        self.client.force_login(other)
        response = self.client.get(f"/removal-requests/{req.pk}/")
        self.assertEqual(response.status_code, 404)

    def test_removal_request_authorize_transitions_to_approved(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="DRAFT",
        )
        response = self.client.post(
            f"/removal-requests/{req.pk}/authorize/",
            {"confirm": "yes"},
        )
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")
        self.assertEqual(req.approved_by, self.user)


class RemovalRequestChannelValidationTests(TestCase):
    """M6 Task 8 — create-view channel validation + guided-manual mapping."""

    def setUp(self):
        self.user = User.objects.create_user("channel-user", password="x")
        self.client.force_login(self.user)
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"legal_name": "Synthetic Person"})
        self.profile.save()
        self.jurisdiction = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30
        )
        self.email_broker = Broker.objects.create(
            slug="email-broker",
            name="Email Broker (fictional)",
            submission_channels=[
                {"channel": "email", "value": "privacy@example.invalid", "basis": "sourced"}
            ],
        )
        self.web_broker = Broker.objects.create(
            slug="web-form-broker",
            name="Web Form Broker (fictional)",
            opt_out_url="https://example.invalid/web-optout",
            verification_notes="Complete the opt-out form.",
            submission_channels=[
                {"channel": "web_form", "value": "https://example.invalid/web-optout", "basis": "sourced"}
            ],
        )
        self.bare_broker = Broker.objects.create(
            slug="bare-broker",
            name="Bare Broker (fictional)",
            submission_channels=[],
        )

    def _post_create(self, broker, channel):
        return self.client.post(
            reverse("removal-request-create"),
            {
                "profile": self.profile.pk,
                "broker": broker.pk,
                "jurisdiction": self.jurisdiction.pk,
                "channel": channel,
            },
        )

    def test_bogus_channel_rejected(self):
        # (a) an arbitrary channel string is not stored; an error is shown.
        response = self._post_create(self.email_broker, "hacked")
        self.assertEqual(response.status_code, 200)  # re-rendered, not 302
        self.assertEqual(RemovalRequest.objects.count(), 0)
        self.assertContains(response, "Choose a valid submission channel")

    def test_email_without_email_channel_rejected(self):
        # (f) email choice for a broker with no documented email channel.
        response = self._post_create(self.bare_broker, "email")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(RemovalRequest.objects.count(), 0)
        self.assertContains(response, "no documented email channel")

    def test_email_rejected_for_privacy_email_only_broker(self):
        # Adversarial review finding 3: a privacy_email that is a support
        # contact (no documented email channel) must NOT be offered as an
        # email removal route — privacy_email is display-only.
        support_broker = Broker.objects.create(
            slug="support-only",
            name="Support Only (fictional)",
            privacy_email="support@example.invalid",
            submission_channels=[],
        )
        response = self._post_create(support_broker, "email")
        self.assertEqual(response.status_code, 200)  # re-rendered error
        self.assertEqual(RemovalRequest.objects.count(), 0)
        self.assertContains(response, "no documented email channel")

    def test_email_channel_accepted_for_email_broker(self):
        response = self._post_create(self.email_broker, "email")
        self.assertEqual(response.status_code, 302)
        req = RemovalRequest.objects.get(broker=self.email_broker)
        self.assertEqual(req.channel, "email")

    def test_guided_manual_maps_to_web_form(self):
        response = self._post_create(self.web_broker, "manual")
        self.assertEqual(response.status_code, 302)
        req = RemovalRequest.objects.get(broker=self.web_broker)
        self.assertEqual(req.channel, "web_form")

    def test_guided_manual_falls_back_to_manual(self):
        response = self._post_create(self.bare_broker, "manual")
        self.assertEqual(response.status_code, 302)
        req = RemovalRequest.objects.get(broker=self.bare_broker)
        self.assertEqual(req.channel, "manual")


class SettingsViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("settings-user", password="x")
        self.client.force_login(self.user)

    def test_settings_requires_login(self):
        self.client.logout()
        response = self.client.get("/settings/")
        self.assertEqual(response.status_code, 302)

    def test_settings_renders(self):
        response = self.client.get("/settings/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Account settings")
        self.assertContains(response, self.user.username)

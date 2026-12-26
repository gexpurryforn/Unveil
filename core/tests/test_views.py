from django.contrib.auth.models import User
from django.test import TestCase

from core.models import (
    Broker,
    BrokerFact,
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
        response = self.client.get("/")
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
        response = self.client.get("/")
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

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Broker, IdentityProfile, Jurisdiction, RemovalRequest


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

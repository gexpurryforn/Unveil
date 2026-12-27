"""Tests for broker submission adapters (M6).

Uses synthetic mock HTTP clients to simulate broker responses. No real
broker is contacted during testing.
"""

from django.test import TestCase, override_settings
from django.contrib.auth.models import User
from django.utils import timezone

from core.models import Broker, IdentityProfile, Jurisdiction, RemovalRequest
from core.submissions.adapters.truecaller import TruecallerAdapter
from core.submissions.adapters.nineteen_twenty_com import OneNineTwoComAdapter
from core.submissions.adapters.spokeo import SpokeoAdapter
from core.submissions.base import DisclosurePlan, ErrorClass


class MockHttpClient:
    """Mock HTTP client that returns canned responses.

    The callable signature is (method, url, data, headers) ->
    (status_code, body_bytes, headers_dict).
    """

    def __init__(self, responses=None):
        """responses: list of (method, url_pattern, data_contains,
                          status_code, body, headers) tuples.
        The first matching response is returned."""
        self.responses = responses or []
        self.calls = []

    def __call__(self, method, url, data=None, headers=None):
        self.calls.append((method, url, data, headers))
        for resp_method, resp_url_pattern, resp_data_contains, status_code, body, resp_headers in self.responses:
            if method != resp_method:
                continue
            if resp_url_pattern not in url:
                continue
            if resp_data_contains and resp_data_contains not in str(data):
                continue
            return status_code, body, resp_headers
        # Default: 200 OK with empty body
        return 200, b"", {}


def make_user(username="sender"):
    from django.contrib.auth.models import User

    return User.objects.create_user(username, password="x")


def make_broker(slug, name, regions, submission_channels, **kwargs):
    return Broker.objects.create(
        slug=slug,
        name=name,
        regions=regions,
        submission_channels=submission_channels,
        **kwargs,
    )


def make_request(broker, user, state="APPROVED", channel="web_form"):
    profile = IdentityProfile.objects.create(owner=user, label="Main")
    profile.set_payload(
        {
            "legal_name": "Synthetic Person",
            "emails": ["synthetic@example.invalid"],
            "phones": ["+15551234567"],
            "addresses": ["123 Synthetic St, Test City"],
            "date_of_birth": "1990-01-01",
        }
    )
    profile.save()
    req = RemovalRequest.objects.create(
        profile=profile,
        broker=broker,
        jurisdiction=Jurisdiction.objects.create(
            code="EU",
            name="European Union",
            law_name="GDPR Art. 17",
            deadline_days=30,
            deadline_unit="calendar",
        ),
        channel=channel,
        state=state,
    )
    if state == "APPROVED":
        req.approved_at = timezone.now()
        req.approved_by = user
        req.save()
    return req


def make_plan(fields=None):
    return DisclosurePlan(
        fields=fields or ["legal_name", "emails", "phones", "addresses", "date_of_birth"],
        letter="deletion request body",
    )


class TruecallerAdapterTests(TestCase):
    """Tests for Truecaller adapter using synthetic mock HTTP server."""

    def setUp(self):
        self.user = make_user()
        self.broker = make_broker(
            slug="truecaller",
            name="Truecaller",
            regions=["IN"],
            submission_channels=[
                {"channel": "web_form", "value": "https://www.truecaller.com/unlisting", "basis": "verified"}
            ],
        )
        self.adapter = TruecallerAdapter()

    def test_successful_unlisting(self):
        """Successful unlisting returns ok=True."""
        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 200,
             b"Your number has been unlisted successfully.", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        plan = make_plan(fields=["phones"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertTrue(result.ok)
        self.assertIsNone(result.error_class)
        self.assertEqual(len(client.calls), 1)
        # Verify the phone number was sent (URL-encoded)
        call_data = client.calls[0][2]
        self.assertIn("%2B15551234567", str(call_data))

    def test_broker_rejection(self):
        """Broker rejection returns PERMANENT error, not retried."""
        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 200,
             b"This number cannot be unlisted because it is marked as spam.", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        plan = make_plan(fields=["phones"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertFalse(result.retryable)

    def test_transient_error(self):
        """Network error returns TRANSIENT error, retryable."""
        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 503,
             b"Service Unavailable", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        plan = make_plan(fields=["phones"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.TRANSIENT)
        self.assertTrue(result.retryable)

    def test_ambiguous_response(self):
        """Ambiguous response returns AMBIGUOUS error, not retried."""
        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 200,
             b"Unexpected response format", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        plan = make_plan(fields=["phones"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.AMBIGUOUS)
        self.assertFalse(result.retryable)

    def test_missing_required_field(self):
        """Missing required field returns PERMANENT error."""
        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 200, b"", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        # Profile has no phone number
        profile = IdentityProfile.objects.create(owner=self.user, label="No Phone")
        profile.set_payload({"legal_name": "No Phone Person"})
        profile.save()
        req.profile = profile
        req.save()

        plan = make_plan(fields=["phones"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        # Evidence mentions the missing disclosable fields issue
        self.assertIn("disclosable fields", str(result.evidence))

    def test_not_approved_request(self):
        """Non-APPROVED request returns PERMANENT error."""
        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 200, b"", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="DRAFT")
        plan = make_plan(fields=["phones"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)


class OneNineTwoComAdapterTests(TestCase):
    """Tests for 192.com adapter using synthetic mock HTTP server."""

    def setUp(self):
        self.user = make_user()
        self.broker = make_broker(
            slug="192-com",
            name="192.com",
            regions=["GB"],
            submission_channels=[
                {"channel": "web_form", "value": "https://www.192.com/c01/new-request", "basis": "verified"}
            ],
        )
        self.adapter = OneNineTwoComAdapter()

    def test_successful_removal(self):
        """Successful removal returns ok=True."""
        client = MockHttpClient([
            ("POST", "192.com/c01/new-request", None, 200,
             b"Thank you. Your removal request has been submitted. Please check your email for a confirmation link.", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        # 192.com needs legal_name, emails, and postcode. Postcode is not
        # in the standard profile, so add it.
        profile = req.profile
        profile.set_payload({
            "legal_name": "Synthetic Person",
            "emails": ["synthetic@example.invalid"],
            "phones": ["+15551234567"],
            "addresses": ["123 Synthetic St, Test City"],
            "date_of_birth": "1990-01-01",
            "postcode": "SW1A 1AA",
        })
        profile.save()

        plan = make_plan(fields=["legal_name", "emails", "postcode"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertTrue(result.ok)
        self.assertIsNone(result.error_class)
        self.assertEqual(len(client.calls), 1)
        call_data = client.calls[0][2]
        self.assertIn("Synthetic", str(call_data))
        self.assertIn("SW1A1AA", str(call_data))

    def test_rejection(self):
        """Broker rejection returns PERMANENT error."""
        client = MockHttpClient([
            ("POST", "192.com/c01/new-request", None, 200,
             b"Error: Invalid postcode format.", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        plan = make_plan(fields=["legal_name", "emails"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)

    def test_missing_required_field(self):
        """Missing required field returns PERMANENT error."""
        client = MockHttpClient([
            ("POST", "192.com/c01/new-request", None, 200, b"", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        # Profile has no postcode
        profile = IdentityProfile.objects.create(owner=self.user, label="No Postcode")
        profile.set_payload({"legal_name": "No Postcode Person", "emails": ["test@example.invalid"]})
        profile.save()
        req.profile = profile
        req.save()

        plan = make_plan(fields=["legal_name", "emails"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)


class SpokeoAdapterTests(TestCase):
    """Tests for Spokeo adapter using synthetic mock HTTP server."""

    def setUp(self):
        self.user = make_user()
        self.broker = make_broker(
            slug="spokeo",
            name="Spokeo",
            regions=["US"],
            submission_channels=[
                {"channel": "web_form", "value": "https://www.spokeo.com/optout", "basis": "verified"}
            ],
        )
        self.adapter = SpokeoAdapter()

    def test_successful_opt_out(self):
        """Successful opt-out returns ok=True."""
        client = MockHttpClient([
            ("POST", "spokeo.com/optout", None, 200,
             b"Your opt-out request has been submitted. Please check your email for a confirmation link.", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        # Spokeo needs profile_url and emails
        profile = req.profile
        profile.set_payload({
            "legal_name": "Synthetic Person",
            "emails": ["synthetic@example.invalid"],
            "phones": ["+15551234567"],
            "addresses": ["123 Synthetic St, Test City"],
            "date_of_birth": "1990-01-01",
            "profile_url": "https://www.spokeo.com/12345678",
        })
        profile.save()

        plan = make_plan(fields=["emails", "profile_url"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertTrue(result.ok)
        self.assertEqual(len(client.calls), 1)
        call_data = client.calls[0][2]
        # Email is URL-encoded: @ becomes %40
        self.assertIn("synthetic%40example.invalid", str(call_data))
        # URL is URL-encoded: / becomes %2F
        self.assertIn("spokeo.com%2F12345678", str(call_data))

    def test_missing_profile_url(self):
        """Missing profile_url returns PERMANENT error."""
        client = MockHttpClient([
            ("POST", "spokeo.com/optout", None, 200, b"", {}),
        ])
        self.adapter.set_http_client(client)

        req = make_request(self.broker, self.user, state="APPROVED")
        plan = make_plan(fields=["emails"])

        result = self.adapter.submit(req, plan, approval=self.user)

        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)


class WebFormAdapterRoutingTests(TestCase):
    """Tests for WebFormSubmissionAdapter routing."""

    def setUp(self):
        self.user = make_user()

    def test_unknown_broker_degrades_to_manual(self):
        """Broker without dedicated adapter returns prepared state."""
        from core.submissions.adapters.web_form import WebFormSubmissionAdapter
        adapter = WebFormSubmissionAdapter()

        broker = make_broker(
            slug="unknown-broker",
            name="Unknown Broker",
            regions=["US"],
            submission_channels=[
                {"channel": "web_form", "value": "https://unknown.example.invalid/optout", "basis": "sourced"}
            ],
        )
        req = make_request(broker, self.user, state="APPROVED")
        plan = make_plan(fields=["emails"])

        result = adapter.submit(req, plan, approval=self.user)

        self.assertTrue(result.ok)
        self.assertTrue(result.prepared)
        self.assertIsNone(result.error_class)

    def test_known_broker_routes_to_adapter(self):
        """Known broker routes to its dedicated adapter."""
        from core.submissions.adapters.web_form import WebFormSubmissionAdapter
        adapter = WebFormSubmissionAdapter()

        broker = make_broker(
            slug="truecaller",
            name="Truecaller",
            regions=["IN"],
            submission_channels=[
                {"channel": "web_form", "value": "https://www.truecaller.com/unlisting", "basis": "verified"}
            ],
        )
        req = make_request(broker, self.user, state="APPROVED")
        plan = make_plan(fields=["phones"])

        client = MockHttpClient([
            ("POST", "truecaller.com/unlisting", None, 200,
             b"Your number has been unlisted successfully.", {}),
        ])
        # Find the Truecaller adapter inside WebFormSubmissionAdapter
        tc_adapter = adapter._adapters["truecaller"]
        tc_adapter.set_http_client(client)

        # Temporarily replace the adapter in WebFormSubmissionAdapter
        adapter._adapters["truecaller"] = tc_adapter

        result = adapter.submit(req, plan, approval=self.user)

        self.assertTrue(result.ok)


class WebFormAdapterRegistryTests(TestCase):
    """Tests that WebFormSubmissionAdapter is properly registered."""

    def test_web_form_adapter_registered(self):
        from core.submissions.registry import adapter_for
        adapter = adapter_for("web_form")
        self.assertIsNotNone(adapter)
        # WebFormSubmissionAdapter should route to broker-specific adapters
        self.assertTrue(hasattr(adapter, "_adapters"))
        self.assertIn("truecaller", adapter._adapters)
        self.assertIn("192-com", adapter._adapters)
        self.assertIn("spokeo", adapter._adapters)

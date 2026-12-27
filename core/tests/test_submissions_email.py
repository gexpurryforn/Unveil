"""Tests for the email submission adapter (M5).

Uses Django's locmem email backend so no real mail is ever sent.
"""

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Broker, IdentityProfile, Jurisdiction, RemovalRequest
from core.submissions.adapters.email import EmailSubmissionAdapter
from core.submissions.base import DisclosurePlan, ErrorClass

LOCMEM = {"default": "django.core.mail.backends.locmem.EmailBackend"}


def make_user(username="sender"):
    from django.contrib.auth.models import User

    return User.objects.create_user(username, password="x")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class EmailSubmissionAdapterTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = IdentityProfile.objects.create(owner=self.user, label="Main")
        self.profile.set_payload(
            {"legal_name": "Synthetic Person", "emails": ["synthetic@example.invalid"]}
        )
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="spokeo",
            name="Spokeo",
            privacy_email="privacy@spokeo.invalid",
            opt_out_url="https://spokeo.invalid/optout",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "privacy@spokeo.invalid",
                    "basis": "sourced",
                }
            ],
        )
        self.eu = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR Art. 17",
            deadline_days=30, deadline_unit="calendar",
        )
        self.plan = DisclosurePlan(
            fields=["legal_name", "emails"], letter="deletion request body"
        )

    def make_request(self, state="APPROVED"):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state=state,
        )
        if state == "APPROVED":
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
        return req

    def test_email_submission_sends_and_records_attempt(self):
        adapter = EmailSubmissionAdapter()
        req = self.make_request("APPROVED")
        errors = adapter.validate(req, self.plan)
        self.assertEqual(errors, [])
        result = adapter.submit(req, self.plan, approval=self.user)
        self.assertTrue(result.ok)
        self.assertIsNone(result.error_class)
        self.assertIsNotNone(result.delivery_ref)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Spokeo", mail.outbox[0].subject)
        attempt = self.profile.removal_requests.get(pk=req.pk).submission_attempts.get()
        self.assertEqual(attempt.state, "sent")
        self.assertEqual(attempt.delivery_ref, result.delivery_ref)
        self.assertEqual(attempt.idempotency_key, f"{req.pk}:1")

    def test_email_submission_rejects_unapproved_request(self):
        adapter = EmailSubmissionAdapter()
        req = self.make_request("DRAFT")
        errors = adapter.validate(req, self.plan)
        self.assertTrue(any("not APPROVED" in e for e in errors))
        result = adapter.submit(req, self.plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertEqual(len(mail.outbox), 0)
        req.refresh_from_db()
        self.assertEqual(req.state, "DRAFT")

    def test_email_submission_skips_broker_without_email_channel(self):
        broker_no_email = Broker.objects.create(
            slug="no-email",
            name="No Email",
            submission_channels=[
                {"channel": "web_form", "value": "https://x.invalid", "basis": "sourced"}
            ],
        )
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=broker_no_email,
            jurisdiction=self.eu,
            channel="web_form",
            state="APPROVED",
        )
        req.approved_at = timezone.now()
        req.approved_by = self.user
        req.save()
        adapter = EmailSubmissionAdapter()
        errors = adapter.validate(req, self.plan)
        self.assertTrue(any("email channel" in e for e in errors))
        result = adapter.submit(req, self.plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertEqual(len(mail.outbox), 0)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")

"""Tests for the manual submission adapter (M5)."""

from django.test import TestCase, override_settings

from core.models import Broker, IdentityProfile, Jurisdiction, RemovalRequest
from core.submissions.adapters.manual import ManualAdapter
from core.submissions.base import DisclosurePlan


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ManualAdapterTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User

        self.user = User.objects.create_user("manual-user", password="x")
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"legal_name": "Synthetic Person"})
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="example-web-form",
            name="Example Web Form",
            opt_out_url="https://example.invalid/opt-out",
            submission_channels=[
                {"channel": "web_form", "value": "https://example.invalid/opt-out", "basis": "sourced"}
            ],
        )
        self.eu = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR Art. 17",
            deadline_days=30, deadline_unit="calendar",
        )
        self.plan = DisclosurePlan(fields=["legal_name"], letter="deletion request body")

    def make_request(self, state="APPROVED"):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="web_form",
            state=state,
        )
        if state == "APPROVED":
            from django.utils import timezone
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
        return req

    def test_manual_submission_prepares_without_sending(self):
        from django.core import mail
        adapter = ManualAdapter()
        req = self.make_request("APPROVED")
        errors = adapter.validate(req, self.plan)
        self.assertEqual(errors, [])
        result = adapter.submit(req, self.plan, approval=self.user)
        self.assertTrue(result.ok)
        self.assertIsNone(result.error_class)
        self.assertIsNone(result.delivery_ref)
        self.assertTrue(getattr(result, "prepared", False))
        self.assertEqual(len(mail.outbox), 0)
        attempt = self.profile.removal_requests.get(pk=req.pk).submission_attempts.get()
        self.assertEqual(attempt.state, "prepared")
        self.assertIsNone(attempt.confirmed_at)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")  # not transitioned to SENT yet

    def test_manual_confirm_transitions_to_confirmed(self):
        from core.models import AuditEvent
        adapter = ManualAdapter()
        req = self.make_request("APPROVED")
        result = adapter.submit(req, self.plan, approval=self.user)
        attempt = self.profile.removal_requests.get(pk=req.pk).submission_attempts.get()
        adapter.confirm(attempt.pk, self.user)
        attempt.refresh_from_db()
        self.assertEqual(attempt.state, "confirmed")
        self.assertIsNotNone(attempt.confirmed_at)
        event = AuditEvent.objects.get(action="submission.confirmed")
        self.assertEqual(event.metadata["request_id"], str(req.pk))

    def test_manual_submission_rejects_unapproved_request(self):
        adapter = ManualAdapter()
        req = self.make_request("DRAFT")
        errors = adapter.validate(req, self.plan)
        self.assertTrue(any("not APPROVED" in e for e in errors))
        result = adapter.submit(req, self.plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, "permanent")

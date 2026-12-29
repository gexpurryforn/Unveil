"""Tests for the honest web_form channel (M6).

The web_form channel degrades to a REAL prepared-manual package: a
SubmissionAttempt in ``prepared`` state carrying the broker's documented
procedure and opt-out URL, awaiting the user's own confirmation. There is
no HTTP submission machinery: research found no documented programmatic
interfaces for these brokers (docs/research/m6-broker-procedures.md), and
POSTing guessed fields to human-facing pages would be fabrication with
live side-effect risk.

Synthetic identities only; nothing is sent (locmem outbox must stay empty).
"""

import inspect
import json

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import AuditEvent, Broker, IdentityProfile, Jurisdiction, RemovalRequest
from core.submissions.adapters.web_form import WebFormSubmissionAdapter
from core.submissions.base import DisclosurePlan
from core.submissions.registry import adapter_for


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class WebFormChannelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("wf-user", password="x")
        self.profile = IdentityProfile.objects.create(owner=self.user, label="Main")
        self.profile.set_payload(
            {
                "legal_name": "Synthetic Person",
                "phones": ["+15551234567"],
                "emails": ["synthetic@example.invalid"],
            }
        )
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="wf-broker",
            name="WF Broker",
            opt_out_url="https://example.invalid/opt-out",
            verification_notes="Official procedure: complete the broker's form, then confirm here.",
            submission_channels=[
                {
                    "channel": "web_form",
                    "value": "https://example.invalid/opt-out",
                    "basis": "sourced",
                }
            ],
        )
        self.jurisdiction = Jurisdiction.objects.create(
            code="EU",
            name="European Union",
            law_name="GDPR Art. 17",
            deadline_days=30,
            deadline_unit="calendar",
        )
        self.plan = DisclosurePlan(
            fields=["legal_name", "phones", "emails"], letter=""
        )
        self.adapter = WebFormSubmissionAdapter()

    def make_request(self, state="APPROVED", channel="web_form", broker=None):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=broker or self.broker,
            jurisdiction=self.jurisdiction,
            channel=channel,
            state=state,
        )
        if state == "APPROVED":
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
        return req

    # -- registry integrity ---------------------------------------------------

    def test_registry_routes_web_form(self):
        adapter = adapter_for("web_form")
        self.assertIsInstance(adapter, WebFormSubmissionAdapter)
        self.assertEqual(adapter.channel, "web_form")
        self.assertTrue(adapter.implemented)

    def test_other_channels_unaffected(self):
        from core.submissions.adapters.email import EmailSubmissionAdapter
        from core.submissions.adapters.manual import ManualAdapter

        self.assertIsInstance(adapter_for("email"), EmailSubmissionAdapter)
        self.assertIsInstance(adapter_for("manual"), ManualAdapter)

    # -- honest prepared-manual degradation -----------------------------------

    def test_submit_prepares_real_package(self):
        from django.core import mail

        req = self.make_request("APPROVED")
        result = self.adapter.submit(req, self.plan, approval=self.user)

        self.assertTrue(result.ok)
        self.assertIsNone(result.error_class)
        self.assertTrue(result.prepared)
        self.assertEqual(len(mail.outbox), 0)  # nothing is sent

        attempts = req.submission_attempts.all()
        self.assertEqual(attempts.count(), 1)
        attempt = attempts[0]
        self.assertEqual(attempt.state, "prepared")
        self.assertEqual(attempt.channel, "web_form")
        self.assertIsNone(attempt.confirmed_at)
        # Package carries the documented procedure + opt-out URL...
        self.assertEqual(
            attempt.evidence["opt_out_url"], "https://example.invalid/opt-out"
        )
        self.assertIn("Official procedure", attempt.evidence["procedure"])
        # ...and NO identity data (evidence is audit-safe).
        evidence_blob = json.dumps(attempt.evidence, default=str)
        self.assertNotIn("Synthetic Person", evidence_blob)
        self.assertNotIn("+15551234567", evidence_blob)
        self.assertNotIn("synthetic@example.invalid", evidence_blob)

        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")  # not SENT until confirmed

    def test_replay_short_circuits(self):
        req = self.make_request("APPROVED")
        first = self.adapter.submit(req, self.plan, approval=self.user)
        self.assertTrue(first.prepared)
        second = self.adapter.submit(req, self.plan, approval=self.user)
        self.assertIn("idempotency_replay", second.evidence)
        self.assertEqual(req.submission_attempts.count(), 1)

    def test_unapproved_request_rejected(self):
        req = self.make_request("DRAFT")
        errors = self.adapter.validate(req, self.plan)
        self.assertTrue(any("not APPROVED" in e for e in errors))
        result = self.adapter.submit(req, self.plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class.value, "permanent")
        self.assertEqual(req.submission_attempts.count(), 0)

    def test_missing_approval_stamps_rejected(self):
        req = self.make_request("APPROVED")
        req.approved_at = None
        req.approved_by = None
        req.save()
        errors = self.adapter.validate(req, self.plan)
        self.assertTrue(any("approval stamps" in e for e in errors))

    def test_broker_without_documented_procedure_rejected(self):
        bare = Broker.objects.create(
            slug="wf-bare", name="Bare Broker", submission_channels=[]
        )
        req = self.make_request("APPROVED", broker=bare)
        errors = self.adapter.validate(req, self.plan)
        self.assertTrue(any("documented" in e.lower() for e in errors))
        result = self.adapter.submit(req, self.plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(req.submission_attempts.count(), 0)

    # -- confirm flow ----------------------------------------------------------

    def test_confirm_marks_confirmed_and_audits(self):
        req = self.make_request("APPROVED")
        self.adapter.submit(req, self.plan, approval=self.user)
        attempt = req.submission_attempts.get()
        self.adapter.confirm(attempt.pk, self.user)
        attempt.refresh_from_db()
        self.assertEqual(attempt.state, "confirmed")
        self.assertIsNotNone(attempt.confirmed_at)
        event = AuditEvent.objects.get(action="submission.confirmed")
        self.assertEqual(event.metadata["request_id"], str(req.pk))

    def test_confirm_rejects_non_prepared(self):
        req = self.make_request("APPROVED")
        attempt = req.submission_attempts.create(
            channel="web_form",
            idempotency_key="x:1",
            state="sent",
            evidence={},
        )
        with self.assertRaises(ValueError):
            self.adapter.confirm(attempt.pk, self.user)

    # -- structural honesty: no HTTP submission machinery -----------------------

    def test_no_http_machinery(self):
        module = inspect.getmodule(WebFormSubmissionAdapter)
        source = inspect.getsource(module)
        self.assertNotIn("urllib", source)
        self.assertNotIn("submission_url", source)
        for attr in ("submission_url", "_http_post", "_http_get", "_submit_http",
                     "_http_client", "build_submission_data",
                     "parse_submission_response"):
            self.assertFalse(
                hasattr(WebFormSubmissionAdapter, attr),
                f"web_form adapter must not carry HTTP machinery: {attr}",
            )
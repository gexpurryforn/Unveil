"""Tests for the email submission adapter (M5).

Uses Django's locmem email backend so no real mail is ever sent.
"""

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
    SubmissionAttempt,
)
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


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class EmailWorkflowHookTests(TestCase):
    """M6 Task 6 — the email adapter consults broker workflows.

    Covers the required-field gate, the workflow-letter path, the generic
    (no-workflow) path staying byte-compatible, the replay short-circuit
    (owner §3/§5 "never silently resend"), and transient-failure retry
    (Review Focus #5: at most one delivered message per attempt sequence).

    Synthetic identities only; locmem backend so nothing is really sent.
    """

    def setUp(self):
        self.user = make_user("wf-user")
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload(
            {
                "legal_name": "Synthetic Person",
                "aliases": ["Fake Alias"],
                "date_of_birth": "1990-01-15",
                "emails": ["synthetic@example.invalid"],
                "phones": ["+55-11-99999-9999"],
                "addresses": ["Rua Test, 123"],
            }
        )
        self.profile.save()
        self.serasa = Broker.objects.create(
            slug="serasa-experian",
            name="Serasa Experian",
            privacy_email="dpo@br.experian.com",
            opt_out_url="https://www.serasa.com.br/x",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "dpo@br.experian.com",
                    "basis": "verified",
                }
            ],
        )
        self.nineteen = Broker.objects.create(
            slug="192-com",
            name="192.com",
            privacy_email="feedback@192.com",
            opt_out_url="https://www.192.com/c01/new-request",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "feedback@192.com",
                    "basis": "verified",
                }
            ],
        )
        self.spokeo = Broker.objects.create(
            slug="spokeo",
            name="Spokeo",
            privacy_email="privacy@spokeo.invalid",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "privacy@spokeo.invalid",
                    "basis": "sourced",
                }
            ],
        )
        self.eu = Jurisdiction.objects.create(
            code="EU",
            name="European Union",
            law_name="GDPR Art. 17",
            deadline_days=30,
            deadline_unit="calendar",
        )
        self.br = Jurisdiction.objects.create(
            code="BR",
            name="Brazil",
            law_name="LGPD",
            deadline_days=None,
            deadline_unit="calendar",
        )

    def make_request(self, broker, state="APPROVED", jurisdiction=None):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=broker,
            jurisdiction=jurisdiction or self.eu,
            channel="email",
            state=state,
        )
        if state == "APPROVED":
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
        return req

    # ---- required-field gate --------------------------------------------

    def test_required_field_missing_from_plan_blocks_send(self):
        # serasa requires legal_name; the plan omits it → workflow gate.
        req = self.make_request(self.serasa, jurisdiction=self.br)
        plan = DisclosurePlan(fields=["emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        errors = adapter.validate(req, plan)
        self.assertTrue(
            any("workflow requires unavailable fields" in e for e in errors)
        )
        result = adapter.submit(req, plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertEqual(len(mail.outbox), 0)

    def test_required_field_empty_in_payload_blocks_send(self):
        empty = IdentityProfile.objects.create(owner=self.user, label="Empty")
        empty.set_payload(
            {"legal_name": "", "emails": ["synthetic@example.invalid"]}
        )
        empty.save()
        req = RemovalRequest.objects.create(
            profile=empty,
            broker=self.serasa,
            jurisdiction=self.br,
            channel="email",
            state="APPROVED",
        )
        req.approved_at = timezone.now()
        req.approved_by = self.user
        req.save()
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        errors = adapter.validate(req, plan)
        self.assertTrue(
            any("workflow requires unavailable fields" in e for e in errors)
        )
        result = adapter.submit(req, plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(len(mail.outbox), 0)

    # ---- workflow letter path --------------------------------------------

    def test_serasa_workflow_letter_sent(self):
        req = self.make_request(self.serasa, jurisdiction=self.br)
        plan = DisclosurePlan(
            fields=["legal_name", "aliases", "emails"], letter="x"
        )
        adapter = EmailSubmissionAdapter()
        result = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(result.ok)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn(
            "Solicitação de eliminação de dados pessoais", msg.subject
        )
        self.assertIn("LGPD", msg.body)
        self.assertIn("art. 18", msg.body)
        self.assertIn("encarregado", msg.body.lower())
        # Minimization: aliases approved but not a serasa match field.
        self.assertNotIn("Fake Alias", msg.body)
        self.assertIn("Synthetic Person", msg.body)

    def test_192com_workflow_letter_citation(self):
        req = self.make_request(self.nineteen, jurisdiction=self.eu)
        plan = DisclosurePlan(fields=["legal_name", "addresses"], letter="x")
        adapter = EmailSubmissionAdapter()
        result = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(result.ok)
        msg = mail.outbox[0]
        self.assertIn("Article 21", msg.body)
        self.assertIn("Article 17", msg.body)
        self.assertIn(
            "UK GDPR objection and removal request", msg.subject
        )

    # ---- generic path preserved ------------------------------------------

    def test_non_workflow_broker_uses_generic_letter(self):
        # spokeo has no workflow → the generic M5 English letter.
        req = self.make_request(self.spokeo, jurisdiction=self.eu)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        result = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(result.ok)
        msg = mail.outbox[0]
        self.assertIn("Personal data deletion request", msg.subject)
        self.assertNotIn("Solicitação", msg.body)

    # ---- replay short-circuit (owner §3/§5) -------------------------------

    def test_replay_after_success_does_not_resend(self):
        req = self.make_request(self.serasa, jurisdiction=self.br)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        r1 = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(r1.ok)
        self.assertEqual(len(mail.outbox), 1)

        # A replay of the already-delivered request returns the prior
        # outcome and sends nothing a second time.
        r2 = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(r2.ok)
        self.assertIn("idempotency_replay", r2.evidence)
        self.assertEqual(r2.delivery_ref, r1.delivery_ref)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            SubmissionAttempt.objects.filter(removal_request=req).count(), 1
        )

    # ---- transient failure → retry delivers once (Review Focus #5) --------

    def test_transient_failure_then_retry_delivers_exactly_once(self):
        import socket
        from unittest import mock

        from django.core.mail import EmailMessage

        req = self.make_request(self.serasa, jurisdiction=self.br)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()

        original_send = EmailMessage.send
        state = {"calls": 0}

        def flaky_send(self, *args, **kwargs):
            state["calls"] += 1
            if state["calls"] == 1:
                raise socket.timeout("connection timed out")
            return original_send(self, *args, **kwargs)

        with mock.patch.object(EmailMessage, "send", flaky_send):
            r1 = adapter.submit(req, plan, approval=self.user)
            self.assertFalse(r1.ok)
            self.assertEqual(r1.error_class, ErrorClass.TRANSIENT)
            self.assertTrue(r1.retryable)
            self.assertEqual(len(mail.outbox), 0)  # nothing delivered
            req.refresh_from_db()
            self.assertEqual(req.state, "APPROVED")  # still retryable

            r2 = adapter.submit(req, plan, approval=self.user)
            self.assertTrue(r2.ok)

        # At most one delivered message across the attempt sequence.
        self.assertEqual(len(mail.outbox), 1)
        attempts = SubmissionAttempt.objects.filter(removal_request=req)
        self.assertEqual(attempts.filter(state="sent").count(), 1)

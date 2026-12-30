"""Tests for the email submission adapter (M5).

Uses Django's locmem email backend so no real mail is ever sent.
"""

import os
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from core.lifecycle import transition
from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
    SubmissionAttempt,
)
from core.rate_limit import (
    DatabaseRateLimiter,
    RateLimitResult,
    consume_email_budget,
    get_rate_limiter,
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

    # -- outbound email budgets (M7) ----------------------------------------

    def _make_broker(self, slug):
        return Broker.objects.create(
            slug=slug,
            name=slug.title(),
            privacy_email=f"privacy@{slug}.invalid",
            opt_out_url=f"https://{slug}.invalid/optout",
            submission_channels=[
                {
                    "channel": "email",
                    "value": f"privacy@{slug}.invalid",
                    "basis": "sourced",
                }
            ],
        )

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR": "2",
            "UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR": "100",
        },
    )
    def test_email_budget_exhaustion_is_terminal_without_attempt_or_send(self):
        adapter = EmailSubmissionAdapter()
        # Spend the per-user budget through the same helper both send
        # paths call before any SMTP I/O.
        self.assertTrue(consume_email_budget(self.user.pk))
        self.assertTrue(consume_email_budget(self.user.pk))

        req = self.make_request("APPROVED")
        result = adapter.submit(req, self.plan, approval=self.user)

        # Terminal for this window: no send, no attempt row, no state
        # change — the request stays APPROVED for a later window.
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertFalse(result.retryable)
        self.assertEqual(
            result.evidence.get("reason"), "email budget exhausted"
        )
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            SubmissionAttempt.objects.filter(removal_request=req).count(), 0
        )
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR": "100",
            "UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR": "3",
        },
    )
    def test_global_email_budget_is_shared_across_users(self):
        adapter = EmailSubmissionAdapter()
        # Three sends from this user exhaust the global relay budget.
        for i in range(3):
            broker = self._make_broker(f"global-budget-{i}")
            req = RemovalRequest.objects.create(
                profile=self.profile,
                broker=broker,
                jurisdiction=self.eu,
                channel="email",
                state="APPROVED",
            )
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
            result = adapter.submit(req, self.plan, approval=self.user)
            self.assertTrue(result.ok, result.evidence)
        self.assertEqual(len(mail.outbox), 3)

        # A DIFFERENT user with a full per-user quota is blocked too: the
        # global budget protects the operator's relay, not one account.
        other = make_user("other-sender")
        other_profile = IdentityProfile.objects.create(owner=other, label="Other")
        other_profile.set_payload(
            {"legal_name": "Synthetic Person", "emails": ["synthetic@example.invalid"]}
        )
        other_profile.save()
        req2 = RemovalRequest.objects.create(
            profile=other_profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state="APPROVED",
        )
        req2.approved_at = timezone.now()
        req2.approved_by = other
        req2.save()
        result = adapter.submit(req2, self.plan, approval=other)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertEqual(len(mail.outbox), 3)
        self.assertEqual(
            SubmissionAttempt.objects.filter(removal_request=req2).count(), 0
        )

    @mock.patch.dict(
        os.environ,
        {
            "UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR": "20",
            "UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR": "100",
        },
    )
    def test_legitimate_send_consumes_one_budget_slot(self):
        adapter = EmailSubmissionAdapter()
        req = self.make_request("APPROVED")
        result = adapter.submit(req, self.plan, approval=self.user)
        self.assertTrue(result.ok, result.evidence)
        self.assertEqual(len(mail.outbox), 1)
        # Exactly one slot spent on each counter.
        self.assertEqual(
            get_rate_limiter().peek(f"rl:email:user:{self.user.pk}", 3600), 1
        )
        self.assertEqual(get_rate_limiter().peek("rl:email:global", 3600), 1)

    def test_degraded_budget_is_transient_retryable_without_state_change(self):
        # F3 (fresh review): a fail-closed limiter error is NOT budget
        # exhaustion — it must be TRANSIENT/retryable so a transient DB
        # blip never permanently drops an authorized send (exhaustion
        # stays terminal PERMANENT; see the test above).
        degraded = RateLimitResult(
            allowed=False, remaining=0, reset_at=0.0, limit=1, degraded=True
        )
        adapter = EmailSubmissionAdapter()
        req = self.make_request("APPROVED")
        with mock.patch.object(
            DatabaseRateLimiter, "is_limited", return_value=degraded
        ):
            result = adapter.submit(req, self.plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.TRANSIENT)
        self.assertTrue(result.retryable)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            SubmissionAttempt.objects.filter(removal_request=req).count(), 0
        )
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
        import smtplib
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
                # A connection failure is genuinely "not delivered" → safe
                # to retry (TRANSIENT).
                raise smtplib.SMTPConnectError(421, b"connection refused")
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

    def test_socket_timeout_is_ambiguous_not_retried(self):
        # Adversarial review finding 2: a mid-send socket timeout is
        # ambiguous (delivery uncertain — the message may already be
        # queued), so it must NOT be auto-retried (owner §3/§5). Only a
        # connection failure (SMTPConnectError) is transient.
        import socket
        from unittest import mock

        from django.core.mail import EmailMessage

        req = self.make_request(self.serasa, jurisdiction=self.br)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        with mock.patch.object(
            EmailMessage, "send", side_effect=socket.timeout("timed out")
        ):
            r = adapter.submit(req, plan, approval=self.user)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_class, ErrorClass.AMBIGUOUS)
        self.assertFalse(r.retryable)
        attempt = SubmissionAttempt.objects.get(removal_request=req)
        self.assertEqual(attempt.state, "failed")
        self.assertEqual(attempt.error_class, "ambiguous")
        self.assertEqual(len(mail.outbox), 0)

    def test_readministration_after_denial_sends_fresh_letter(self):
        # Adversarial review finding 1: the SENT-attempt short-circuit must
        # NOT silently drop a re-approved request. The lifecycle supports
        # DENIED->APPROVED / REAPPEARED->APPROVED re-submission, and
        # transition() re-stamps approved_at, so the short-circuit (scoped
        # to created_at >= approved_at) must let the re-approved request
        # send a fresh letter instead of returning a stale replay.
        req = self.make_request(self.serasa, jurisdiction=self.br)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        r1 = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(r1.ok)
        self.assertEqual(len(mail.outbox), 1)

        req.refresh_from_db()  # submit transitioned it to SENT
        self.assertEqual(req.state, "SENT")
        transition(req, "DENIED", actor=self.user, now=timezone.now())
        transition(req, "APPROVED", actor=self.user, now=timezone.now())
        self.assertEqual(req.state, "APPROVED")

        r2 = adapter.submit(req, plan, approval=self.user)
        self.assertTrue(r2.ok)
        self.assertNotIn("idempotency_replay", r2.evidence)
        self.assertEqual(len(mail.outbox), 2)  # fresh letter sent
        self.assertEqual(
            SubmissionAttempt.objects.filter(
                removal_request=req, state="sent"
            ).count(),
            2,
        )

    def test_privacy_email_only_broker_has_no_email_route(self):
        # Adversarial review finding 3: privacy_email is display-only.
        # Without a documented email submission channel there is no
        # recipient, so the email route is unavailable (a support contact
        # is never promoted to a removal channel).
        support_broker = Broker.objects.create(
            slug="support-only",
            name="Support Only (fictional)",
            privacy_email="support@example.invalid",
            submission_channels=[],
        )
        req = self.make_request(support_broker, jurisdiction=self.br)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="x")
        adapter = EmailSubmissionAdapter()
        errors = adapter.validate(req, plan)
        self.assertTrue(any("no email channel" in e for e in errors))
        result = adapter.submit(req, plan, approval=self.user)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        self.assertEqual(len(mail.outbox), 0)

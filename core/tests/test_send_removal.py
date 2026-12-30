"""Tests for the send_removal management command (M3).

Uses Django's locmem email backend so no real mail is ever sent.
"""

import os
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
)
from core.rate_limit import DatabaseRateLimiter, RateLimitResult

LOCMEM = {"default": "django.core.mail.backends.locmem.EmailBackend"}


def make_user(username="sender"):
    from django.contrib.auth.models import User

    return User.objects.create_user(username, password="x")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SendRemovalPreviewTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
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
        self.india = Jurisdiction.objects.create(
            code="IN", name="India", law_name="DPDP Act 2023",
            deadline_days=None,
        )
        self.t0 = timezone.now()

    def make_request(self, jurisdiction=None, approve=False):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=jurisdiction or self.eu,
            channel="email",
            state="DRAFT",
        )
        if approve:
            from core.lifecycle import transition

            transition(req, "APPROVED", actor=self.user, now=self.t0)
        return req

    def test_preview_lists_due_requests_and_sends_nothing(self):
        req = self.make_request(approve=True)
        req.next_action_at = self.t0 - timedelta(days=1)
        req.save()
        call_command("send_removal", "--preview")
        self.assertEqual(len(mail.outbox), 0)

    def test_preview_excludes_requests_without_email_channel(self):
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
            next_action_at=self.t0 - timedelta(days=1),
        )
        call_command("send_removal", "--preview")
        self.assertEqual(len(mail.outbox), 0)

    def test_confirm_required_to_send(self):
        self.make_request()
        with self.assertRaisesMessage(
            CommandError, "Use --preview or pass --confirm to send."
        ):
            call_command("send_removal")
        self.assertEqual(len(mail.outbox), 0)

    def test_approve_and_send_creates_email_and_audit_event(self):
        from core.models import AuditEvent

        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state="DRAFT",
        )
        call_command(
            "send_removal",
            "--approve-request",
            str(req.pk),
            "--confirm",
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Spokeo", mail.outbox[0].subject)
        self.assertIn("Synthetic Person", mail.outbox[0].body)
        req.refresh_from_db()
        self.assertEqual(req.state, "SENT")
        self.assertIsNotNone(req.sent_at)
        self.assertIsNotNone(req.deadline_at)
        event = AuditEvent.objects.get(
            action="request.transition", metadata__to_state="SENT"
        )
        self.assertEqual(event.metadata["to_state"], "SENT")

    def test_approve_requires_confirm(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state="DRAFT",
        )
        with self.assertRaisesMessage(
            CommandError, "Use --preview or pass --confirm to send."
        ):
            call_command("send_removal", "--approve-request", str(req.pk))
        self.assertEqual(len(mail.outbox), 0)
        req.refresh_from_db()
        self.assertEqual(req.state, "DRAFT")

    def test_null_deadline_gets_policy_cadence_then_sends(self):
        req = self.make_request(jurisdiction=self.india, approve=True)
        call_command("send_removal", "--confirm")
        self.assertEqual(len(mail.outbox), 1)
        req.refresh_from_db()
        self.assertIsNone(req.deadline_at)
        expected = self.t0 + timedelta(days=30)
        self.assertTrue(
            abs((req.next_action_at - expected).total_seconds()) < 2,
            f"expected {expected}, got {req.next_action_at}",
        )

    def test_only_due_requests_are_sent(self):
        future = self.make_request(approve=True)
        future.next_action_at = self.t0 + timedelta(days=10)
        future.save()
        call_command("send_removal", "--confirm")
        self.assertEqual(len(mail.outbox), 0)

    @mock.patch.dict(os.environ, {"UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR": "1"})
    def test_send_one_skips_when_email_budget_exhausted(self):
        from core.rate_limit import consume_email_budget

        # Spend the window's single slot before the command runs (the CLI
        # path bypasses the adapter, so it must call the same helper).
        self.assertTrue(consume_email_budget(self.user.pk))

        req = self.make_request(approve=True)
        req.next_action_at = self.t0 - timedelta(days=1)
        req.save()
        out = StringIO()
        call_command("send_removal", "--confirm", stdout=out)

        # No mail, no SENT transition: the request stays APPROVED.
        self.assertEqual(len(mail.outbox), 0)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")
        self.assertIn("budget", out.getvalue().lower())

    def test_send_one_skips_when_limiter_unavailable(self):
        # F3 (fresh review): a fail-closed limiter error must still skip
        # (never send unthrottled), but the message must say the limiter
        # is unavailable — not pretend the budget ran out.
        degraded = RateLimitResult(
            allowed=False, remaining=0, reset_at=0.0, limit=1, degraded=True
        )
        req = self.make_request(approve=True)
        req.next_action_at = self.t0 - timedelta(days=1)
        req.save()
        out = StringIO()
        with mock.patch.object(
            DatabaseRateLimiter, "is_limited", return_value=degraded
        ):
            call_command("send_removal", "--confirm", stdout=out)
        self.assertEqual(len(mail.outbox), 0)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")
        self.assertIn("unavailable", out.getvalue().lower())

    def test_send_one_skips_without_documented_recipient(self):
        # M9 S-2: privacy_email is display-only (M6 ruling,
        # adapters/email.py _recipient) — it is NEVER a recipient, even
        # when it is the only address on file. The CLI mirrors the
        # adapter: skip honestly, send nothing, no state change.
        broker = Broker.objects.create(
            slug="no-value-broker",
            name="No Value Broker",
            privacy_email="privacy@novalue.invalid",
            submission_channels=[
                {"channel": "email", "value": "", "basis": "sourced"}
            ],
        )
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=broker,
            jurisdiction=self.eu,
            channel="email",
            state="APPROVED",
            approved_at=self.t0,
            approved_by=self.user,
            next_action_at=self.t0 - timedelta(days=1),
        )
        out = StringIO()
        call_command("send_removal", "--confirm", stdout=out)
        self.assertEqual(len(mail.outbox), 0)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")
        self.assertIn("recipient", out.getvalue().lower())

    def test_approve_request_stamps_owner_actor(self):
        # M9 S-3: CLI approval records the request owner as actor —
        # approved_by is stamped and the audit trail is not actor-less.
        # (Per-operator CLI authentication remains a documented
        # limitation; the output states the approval is on behalf of the
        # owner.)
        from core.models import AuditEvent

        req = self.make_request()  # DRAFT
        out = StringIO()
        call_command(
            "send_removal",
            "--approve-request",
            str(req.pk),
            "--confirm",
            stdout=out,
        )
        req.refresh_from_db()
        self.assertEqual(req.approved_by, self.user)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="request.transition",
                target_type="RemovalRequest",
                target_id=str(req.pk),
                actor=self.user,
            ).exists()
        )
        self.assertIn("on behalf of", out.getvalue().lower())

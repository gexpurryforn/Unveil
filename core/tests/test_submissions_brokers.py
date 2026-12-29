"""End-to-end broker email integration tests (M6 Task 6).

These exercise the real email adapter against the broker workflows with a
locmem backend and synthetic identities only. They pin:

- Review Focus #2: the PT-BR Serasa letter survives subject/body encoding
  through locmem (utf-8) with correct LGPD citations.
- Review Focus #1: letters disclose ONLY match fields (minimization).
- 192.com's UK GDPR citation framing.
- Evidence hygiene: attempt/result evidence carries no identity data.

NOTE: this file replaces the fabricated-adapter ``test_submissions_brokers.py``
removed in Task 1. Nothing here submits to a real broker; locmem means no
email leaves the process.
"""

import json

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
from core.submissions.base import DisclosurePlan


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BrokerEmailIntegrationTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User

        self.user = User.objects.create_user("broker-it", password="x")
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
        self.br = Jurisdiction.objects.create(
            code="BR",
            name="Brazil",
            law_name="LGPD (Lei nº 13.709/2018)",
            deadline_days=None,
            deadline_unit="calendar",
        )
        self.eu = Jurisdiction.objects.create(
            code="EU",
            name="European Union",
            law_name="UK GDPR",
            deadline_days=None,
            deadline_unit="calendar",
        )

    def make_request(self, broker, jurisdiction):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=broker,
            jurisdiction=jurisdiction,
            channel="email",
            state="APPROVED",
        )
        req.approved_at = timezone.now()
        req.approved_by = self.user
        req.save()
        return req

    # ---- Review Focus #2: PT-BR encoding integrity ------------------------

    def test_serasa_ptbr_diacritics_survive_locmem(self):
        req = self.make_request(self.serasa, self.br)
        plan = DisclosurePlan(fields=["legal_name", "emails"], letter="")
        EmailSubmissionAdapter().submit(req, plan, approval=self.user)
        msg = mail.outbox[0]
        # Subject + body keep PT-BR diacritics intact through locmem.
        self.assertIn(
            "Solicitação de eliminação de dados pessoais", msg.subject
        )
        self.assertIn("Lei nº 13.709/2018", msg.body)
        self.assertIn("eliminação", msg.body)
        self.assertIn("Proteção", msg.body)
        self.assertIn("confirmação", msg.body)
        self.assertIn("encarregado", msg.body.lower())
        self.assertIn("art. 16", msg.body)  # retention exceptions cited

    # ---- Review Focus #1: minimization ------------------------------------

    def test_serasa_letter_excludes_non_match_fields(self):
        req = self.make_request(self.serasa, self.br)
        # User approves aliases + DOB + phones; only DOB/phones are serasa
        # preferred fields, aliases is in neither set.
        plan = DisclosurePlan(
            fields=[
                "legal_name",
                "aliases",
                "date_of_birth",
                "emails",
                "phones",
            ],
            letter="",
        )
        EmailSubmissionAdapter().submit(req, plan, approval=self.user)
        msg = mail.outbox[0]
        self.assertIn("Synthetic Person", msg.body)  # required
        self.assertIn("1990-01-15", msg.body)  # DOB preferred
        self.assertIn("+55-11-99999-9999", msg.body)  # phones preferred
        self.assertNotIn("Fake Alias", msg.body)  # aliases never matched

    # ---- 192.com UK GDPR framing ------------------------------------------

    def test_192com_letter_cites_uk_gdpr(self):
        req = self.make_request(self.nineteen, self.eu)
        plan = DisclosurePlan(fields=["legal_name", "addresses"], letter="")
        EmailSubmissionAdapter().submit(req, plan, approval=self.user)
        msg = mail.outbox[0]
        self.assertIn("Article 21", msg.body)
        self.assertIn("Article 17", msg.body)
        self.assertIn("suppression file", msg.body)
        self.assertIn("Legitimate Interests", msg.body)
        self.assertIn(
            "UK GDPR objection and removal request", msg.subject
        )

    # ---- Evidence hygiene (owner §5) --------------------------------------

    def test_attempt_and_result_evidence_carry_no_identity_data(self):
        req = self.make_request(self.serasa, self.br)
        plan = DisclosurePlan(
            fields=["legal_name", "emails", "phones"], letter=""
        )
        result = EmailSubmissionAdapter().submit(
            req, plan, approval=self.user
        )
        self.assertTrue(result.ok)
        attempt = SubmissionAttempt.objects.get(removal_request=req)
        # Attempt evidence is exactly {broker_slug, message_id}.
        self.assertEqual(
            set(attempt.evidence.keys()), {"broker_slug", "message_id"}
        )
        self.assertEqual(attempt.evidence["broker_slug"], "serasa-experian")
        # No identity substring anywhere in the persisted evidence.
        attempt_blob = json.dumps(attempt.evidence, default=str)
        self.assertNotIn("Synthetic Person", attempt_blob)
        self.assertNotIn("synthetic@example.invalid", attempt_blob)
        self.assertNotIn("+55-11-99999-9999", attempt_blob)
        # Nor in the returned result evidence.
        result_blob = json.dumps(result.evidence, default=str)
        self.assertNotIn("Synthetic Person", result_blob)
        self.assertNotIn("synthetic@example.invalid", result_blob)
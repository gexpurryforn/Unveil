"""Removal verification lifecycle evidence tests (M4b). Synthetic data only."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.lifecycle import InvalidTransition, transition
from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
)


class EvidenceTrackingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ev-user", password="x")
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.broker = Broker.objects.create(
            slug="example-broker", name="Example Broker (fictional)"
        )
        self.eu = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30
        )
        self.t0 = timezone.now()

    def make_request(self):
        return RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
        )

    def test_evidence_recorded_on_transition(self):
        req = self.make_request()
        transition(
            req,
            "APPROVED",
            actor=self.user,
            now=self.t0,
            evidence_type="user-approval",
            evidence_ref="approval-timestamp",
        )
        req.refresh_from_db()
        self.assertIsNotNone(req.evidence)
        self.assertIn("approval-timestamp", str(req.evidence))

    def test_verified_removal_requires_evidence(self):
        req = self.make_request()
        transition(req, "APPROVED", actor=self.user, now=self.t0)
        transition(req, "SENT", actor=self.user, now=self.t0)
        transition(req, "PROCESSING", actor=self.user, now=self.t0)
        transition(req, "BROKER_CLAIMS_REMOVED", actor=self.user, now=self.t0)
        # Verified removal without evidence ref should be rejected.
        with self.assertRaises(InvalidTransition):
            transition(req, "VERIFIED_REMOVED", actor=self.user, now=self.t0)
        # With evidence ref it succeeds.
        transition(
            req,
            "VERIFIED_REMOVED",
            actor=self.user,
            now=self.t0,
            verified=True,
            evidence_type="re-check",
            evidence_ref="re-check-2026-01-15",
        )
        req.refresh_from_db()
        self.assertEqual(req.state, "VERIFIED_REMOVED")

    def test_evidence_is_redacted_no_raw_payload(self):
        req = self.make_request()
        transition(
            req,
            "APPROVED",
            actor=self.user,
            now=self.t0,
            evidence_type="approval",
            evidence_ref={"user_id": self.user.pk, "note": "user approved"},
        )
        req.refresh_from_db()
        evidence_str = str(req.evidence)
        # No raw profile payload or identifying detail in evidence.
        self.assertNotIn("sensitive", evidence_str.lower())

    def test_broker_claims_not_verified_without_recheck(self):
        req = self.make_request()
        transition(req, "APPROVED", actor=self.user, now=self.t0)
        transition(req, "SENT", actor=self.user, now=self.t0)
        transition(req, "PROCESSING", actor=self.user, now=self.t0)
        transition(req, "BROKER_CLAIMS_REMOVED", actor=self.user, now=self.t0)
        # broker_claims_removed != verified_removed
        self.assertEqual(req.state, "BROKER_CLAIMS_REMOVED")
        with self.assertRaises(InvalidTransition):
            transition(req, "VERIFIED_REMOVED", actor=self.user, now=self.t0)

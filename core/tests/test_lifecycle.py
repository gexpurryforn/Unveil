from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.lifecycle import InvalidTransition, is_overdue, transition
from core.models import (
    Broker,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
)


class LifecycleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("life-user", password="x")
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.broker = Broker.objects.create(
            slug="example-people-search", name="Example (fictional)"
        )
        self.eu = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR", deadline_days=30
        )
        self.india = Jurisdiction.objects.create(
            code="IN", name="India", law_name="DPDP", deadline_days=None
        )
        self.t0 = timezone.now()

    def make_request(self, jurisdiction=None):
        return RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=jurisdiction or self.eu,
            channel="email",
        )

    def test_happy_path_to_verified(self):
        req = self.make_request()
        self.assertEqual(req.state, "DRAFT")
        transition(req, "APPROVED", now=self.t0)
        transition(req, "SENT", now=self.t0)
        self.assertEqual(req.sent_at, self.t0)
        self.assertEqual(req.deadline_at, self.t0 + timedelta(days=30))
        transition(req, "ACKNOWLEDGED", now=self.t0)
        transition(req, "PROCESSING", now=self.t0)
        transition(req, "BROKER_CLAIMS_REMOVED", now=self.t0)
        transition(req, "VERIFIED_REMOVED", verified=True, now=self.t0)
        self.assertEqual(req.state, "VERIFIED_REMOVED")

    def test_verified_requires_recheck_flag(self):
        req = self.make_request()
        transition(req, "APPROVED", now=self.t0)
        transition(req, "SENT", now=self.t0)
        transition(req, "PROCESSING", now=self.t0)
        with self.assertRaises(InvalidTransition):
            transition(req, "VERIFIED_REMOVED", now=self.t0)

    def test_verified_from_draft_rejected_even_with_flag(self):
        req = self.make_request()
        with self.assertRaises(InvalidTransition):
            transition(req, "VERIFIED_REMOVED", verified=True, now=self.t0)

    def test_illegal_transition_rejected(self):
        req = self.make_request()
        with self.assertRaises(InvalidTransition):
            transition(req, "SENT", now=self.t0)
        self.assertEqual(req.state, "DRAFT")

    def test_null_deadline_jurisdiction_never_overdue(self):
        req = self.make_request(jurisdiction=self.india)
        transition(req, "APPROVED", now=self.t0)
        transition(req, "SENT", now=self.t0)
        self.assertIsNone(req.deadline_at)
        self.assertFalse(is_overdue(req, self.t0 + timedelta(days=3650)))

    def test_overdue_after_deadline(self):
        req = self.make_request()
        transition(req, "APPROVED", now=self.t0)
        transition(req, "SENT", now=self.t0)
        self.assertFalse(is_overdue(req, self.t0 + timedelta(days=1)))
        self.assertTrue(is_overdue(req, self.t0 + timedelta(days=31)))

    def test_reappeared_reopens_cycle(self):
        req = self.make_request()
        for state in ["APPROVED", "SENT", "PROCESSING", "BROKER_CLAIMS_REMOVED"]:
            transition(req, state, now=self.t0)
        transition(req, "VERIFIED_REMOVED", verified=True, now=self.t0)
        transition(req, "REAPPEARED", now=self.t0)
        self.assertEqual(req.state, "REAPPEARED")

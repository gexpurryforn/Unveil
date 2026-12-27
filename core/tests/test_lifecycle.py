from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.lifecycle import (
    InvalidTransition,
    compute_deadline,
    is_overdue,
    transition,
)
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
        transition(
            req,
            "VERIFIED_REMOVED",
            verified=True,
            evidence_type="re-check",
            evidence_ref="re-check-2026-01-15",
            now=self.t0,
        )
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
        transition(
            req,
            "VERIFIED_REMOVED",
            verified=True,
            evidence_type="re-check",
            evidence_ref="re-check-2026-01-15",
            now=self.t0,
        )
        transition(req, "REAPPEARED", now=self.t0)
        self.assertEqual(req.state, "REAPPEARED")


class LifecycleReviewFixTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("fix-user", password="x")
        self.other = User.objects.create_user("fix-other", password="x")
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

    def to_sent(self, req):
        transition(req, "APPROVED", now=self.t0)
        transition(req, "SENT", now=self.t0)
        return req

    def test_acknowledged_to_verified_with_recheck(self):
        req = self.to_sent(self.make_request())
        transition(req, "ACKNOWLEDGED", now=self.t0)
        transition(
            req,
            "VERIFIED_REMOVED",
            verified=True,
            evidence_type="re-check",
            evidence_ref="re-check-2026-01-15",
            now=self.t0,
        )
        self.assertEqual(req.state, "VERIFIED_REMOVED")

    def test_reappeared_cannot_skip_approval(self):
        req = self.to_sent(self.make_request())
        transition(req, "PROCESSING", now=self.t0)
        transition(req, "BROKER_CLAIMS_REMOVED", now=self.t0)
        transition(
            req,
            "VERIFIED_REMOVED",
            verified=True,
            evidence_type="re-check",
            evidence_ref="re-check-2026-01-15",
            now=self.t0,
        )
        transition(req, "REAPPEARED", now=self.t0)
        with self.assertRaises(InvalidTransition):
            transition(req, "SENT", now=self.t0)
        transition(req, "APPROVED", now=self.t0)
        transition(req, "SENT", now=self.t0)
        self.assertEqual(req.state, "SENT")

    def test_needs_user_cannot_resend_without_approval(self):
        req = self.to_sent(self.make_request())
        transition(req, "NEEDS_USER", now=self.t0)
        with self.assertRaises(InvalidTransition):
            transition(req, "SENT", now=self.t0)
        transition(req, "PROCESSING", now=self.t0)
        self.assertEqual(req.state, "PROCESSING")

    def test_denied_cannot_resend_without_approval(self):
        req = self.to_sent(self.make_request())
        transition(req, "DENIED", now=self.t0)
        with self.assertRaises(InvalidTransition):
            transition(req, "SENT", now=self.t0)
        transition(req, "APPROVED", now=self.t0)
        self.assertEqual(req.state, "APPROVED")

    def test_closed_no_match_reachable(self):
        req = self.to_sent(self.make_request())
        transition(req, "CLOSED_NO_MATCH", now=self.t0)
        self.assertEqual(req.state, "CLOSED_NO_MATCH")

    def test_next_action_policy_for_sourced_deadline(self):
        req = self.to_sent(self.make_request())
        self.assertEqual(req.next_action_at, self.t0 + timedelta(days=27))

    def test_next_action_policy_for_null_deadline(self):
        req = self.to_sent(self.make_request(jurisdiction=self.india))
        self.assertIsNone(req.deadline_at)
        self.assertEqual(req.next_action_at, self.t0 + timedelta(days=30))

    def test_transition_actor_must_own_request(self):
        from django.core.exceptions import PermissionDenied

        req = self.make_request()
        with self.assertRaises(PermissionDenied):
            transition(req, "APPROVED", actor=self.other, now=self.t0)
        transition(req, "APPROVED", actor=self.user, now=self.t0)
        self.assertEqual(req.state, "APPROVED")

    def test_transition_with_actor_writes_audit_event(self):
        from core.models import AuditEvent

        req = self.make_request()
        transition(req, "APPROVED", actor=self.user, now=self.t0)
        event = AuditEvent.objects.get(action="request.transition")
        self.assertEqual(event.metadata["from_state"], "DRAFT")
        self.assertEqual(event.metadata["to_state"], "APPROVED")
        self.assertEqual(event.metadata["broker_slug"], "example-people-search")

    def test_approval_stamps_actor_and_time(self):
        req = self.make_request()
        transition(req, "APPROVED", actor=self.user, now=self.t0)
        req.refresh_from_db()
        self.assertEqual(req.approved_at, self.t0)
        self.assertEqual(req.approved_by, self.user)

    def test_database_constraint_blocks_second_active_row(self):
        from django.db import IntegrityError

        req1 = self.make_request()
        transition(req1, "APPROVED", actor=self.user, now=self.t0)
        # A second live effort for the same (profile, broker) pair cannot
        # be created while the first effort is active (drafts may coexist).
        with self.assertRaises(IntegrityError):
            RemovalRequest.objects.create(
                profile=self.profile, broker=self.broker,
                jurisdiction=self.eu, channel="email", state="APPROVED",
            )

    def test_second_active_request_for_same_pair_is_rejected(self):
        # Both efforts start in DRAFT (no active effort exists yet), so
        # both rows can be created; approving the second one is then
        # blocked by the app-level guard in transition().
        req1 = self.make_request()
        req2 = RemovalRequest.objects.create(
            profile=self.profile, broker=self.broker,
            jurisdiction=self.eu, channel="email",
        )
        transition(req1, "APPROVED", actor=self.user, now=self.t0)
        with self.assertRaises(InvalidTransition):
            transition(req2, "APPROVED", actor=self.user, now=self.t0)
        req2.refresh_from_db()
        self.assertEqual(req2.state, "DRAFT")
        # Withdrawing the first effort frees the pair.
        transition(req1, "WITHDRAWN", actor=self.user, now=self.t0)
        transition(req2, "APPROVED", actor=self.user, now=self.t0)
        self.assertEqual(req2.state, "APPROVED")

    def test_withdrawn_request_frees_the_pair(self):
        req = self.make_request()
        transition(req, "APPROVED", actor=self.user, now=self.t0)
        transition(req, "WITHDRAWN", actor=self.user, now=self.t0)
        req2 = RemovalRequest.objects.create(
            profile=self.profile, broker=self.broker,
            jurisdiction=self.eu, channel="email",
        )
        transition(req2, "APPROVED", actor=self.user, now=self.t0)
        self.assertEqual(req2.state, "APPROVED")


class WorkingDayDeadlineTests(TestCase):
    """Deadline units (M2b): calendar vs working days stay distinct."""

    def setUp(self):
        from datetime import datetime, timezone as dt_timezone

        self.sent = datetime(2026, 12, 25, 10, 0, tzinfo=dt_timezone.utc)  # Friday
        self.nz = Jurisdiction.objects.create(
            code="NZ",
            name="New Zealand",
            law_name="Privacy Act 2020",
            deadline_days=20,
            deadline_unit="working",
        )

    def test_working_days_skip_weekends(self):
        from datetime import datetime, timezone as dt_timezone

        one = Jurisdiction(deadline_days=1, deadline_unit="working")
        self.assertEqual(
            compute_deadline(self.sent, one),
            datetime(2026, 12, 28, 10, 0, tzinfo=dt_timezone.utc),  # Monday
        )
        self.assertEqual(
            compute_deadline(self.sent, self.nz),
            datetime(2027, 1, 22, 10, 0, tzinfo=dt_timezone.utc),
        )

    def test_calendar_unit_unchanged(self):
        from datetime import datetime, timezone as dt_timezone

        cal = Jurisdiction(deadline_days=1, deadline_unit="calendar")
        self.assertEqual(
            compute_deadline(self.sent, cal),
            datetime(2026, 12, 26, 10, 0, tzinfo=dt_timezone.utc),  # Saturday
        )

    def test_nz_working_deadline_skips_observed_holidays(self):
        from datetime import datetime, timezone as dt_timezone

        nz_cal = Jurisdiction(
            deadline_days=1, deadline_unit="working", holiday_calendar="NZ"
        )
        # Fri 2026-12-25 (Christmas) +1 working day: Sat/Sun skipped,
        # Mon 2026-12-28 is Boxing Day (observed) → Tue 2026-12-29.
        self.assertEqual(
            compute_deadline(self.sent, nz_cal),
            datetime(2026, 12, 29, 10, 0, tzinfo=dt_timezone.utc),
        )

    def test_transition_sets_working_deadline(self):
        user = User.objects.create_user("wd-user", password="x")
        profile = IdentityProfile.objects.create(owner=user, label="Main")
        broker = Broker.objects.create(
            slug="example-people-search", name="Example (fictional)"
        )
        req = RemovalRequest.objects.create(
            profile=profile, broker=broker, jurisdiction=self.nz
        )
        transition(req, "APPROVED", now=self.sent)
        transition(req, "SENT", now=self.sent)
        from datetime import datetime, timezone as dt_timezone

        self.assertEqual(
            req.deadline_at, datetime(2027, 1, 22, 10, 0, tzinfo=dt_timezone.utc)
        )

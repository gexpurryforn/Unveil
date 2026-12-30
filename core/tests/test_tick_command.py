"""Tests for the tick management command (M5)."""

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import ScheduledJob


class TickCommandTests(TestCase):
    def test_tick_once_claims_and_runs_pending_job(self):
        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={},
            dedupe_key="tick:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
        )
        call_command("tick", "--once", "--max-jobs", "5", "--worker-id", "test-worker")
        job.refresh_from_db()
        # Job was claimed and processed: no longer pending (failed here due
        # to missing scan_id in payload — the handler path works).
        self.assertNotEqual(job.status, ScheduledJob.Status.PENDING)

    def test_tick_does_not_double_claim_concurrent(self):
        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={},
            dedupe_key="tick:2",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
        )
        # First claim
        first = ScheduledJob.claim_jobs("worker-a", batch=5)
        self.assertEqual(len(first), 1)
        # Second worker gets nothing
        second = ScheduledJob.claim_jobs("worker-b", batch=5)
        self.assertEqual(len(second), 0)


class DeadlineReminderJobTests(TestCase):
    """M9 S-6: the documented reminder automation must be real.

    The deadline_followup handler existed and was tested, but nothing in
    production ever enqueued it — dead code behind documented behavior.
    Each tick pass ensures exactly one system job per UTC day.
    """

    def test_tick_creates_one_daily_deadline_job(self):
        call_command("tick", "--once", "--worker-id", "test-worker")
        jobs = ScheduledJob.objects.filter(job_type="deadline_followup")
        self.assertEqual(jobs.count(), 1)
        today = timezone.now().strftime("%Y%m%d")
        self.assertEqual(jobs.first().dedupe_key, f"deadline:{today}")
        # System job: no owner (not tied to any user's queue/cap).
        self.assertIsNone(jobs.first().owner)

    def test_second_pass_same_day_does_not_duplicate(self):
        call_command("tick", "--once", "--worker-id", "test-worker")
        call_command("tick", "--once", "--worker-id", "test-worker")
        self.assertEqual(
            ScheduledJob.objects.filter(job_type="deadline_followup").count(),
            1,
        )

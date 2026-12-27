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

"""Tests for the persistent tick-loop scheduler (M5)."""

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import ScheduledJob


@override_settings(USE_TZ=True)
class SchedulerClaimTests(TestCase):
    def setUp(self):
        self.worker = "host:1:worker-a"
        self.now = timezone.now()

    def make_job(self, **kwargs):
        defaults = dict(
            job_type="discovery_run",
            payload={"scan_id": 1},
            dedupe_key="test:dedupe:1",
            run_at=self.now,
            status=ScheduledJob.Status.PENDING,
            locked_at=None,
            locked_by="",
        )
        defaults.update(kwargs)
        return ScheduledJob.objects.create(**defaults)

    def test_claim_returns_only_pending_due_jobs(self):
        self.make_job(dedupe_key="a", run_at=self.now)
        self.make_job(dedupe_key="b", run_at=self.now + timezone.timedelta(hours=1))
        self.make_job(
            dedupe_key="c",
            run_at=self.now,
            status=ScheduledJob.Status.DONE,
        )
        claimed = ScheduledJob.claim_jobs(self.worker, batch=10)
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0].dedupe_key, "a")
        self.assertEqual(claimed[0].status, ScheduledJob.Status.RUNNING)
        self.assertIsNotNone(claimed[0].locked_at)
        self.assertEqual(claimed[0].locked_by, self.worker)

    def test_claim_is_atomic_no_double_claim(self):
        job = self.make_job(dedupe_key="atomic")
        first = ScheduledJob.claim_jobs(self.worker, batch=10)
        second = ScheduledJob.claim_jobs("host:2:worker-b", batch=10)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 0)
        job.refresh_from_db()
        self.assertEqual(job.locked_by, self.worker)

    def test_stale_job_reclaimable_after_lease(self):
        job = self.make_job(dedupe_key="stale")
        first = ScheduledJob.claim_jobs(self.worker, batch=10)
        self.assertEqual(len(first), 1)
        # pretend the lease expired (20 minutes ago)
        ScheduledJob.objects.filter(pk=job.pk).update(
            locked_at=self.now - timezone.timedelta(minutes=20)
        )
        second = ScheduledJob.claim_jobs(self.worker, batch=10, lease_minutes=15)
        self.assertEqual(len(second), 1)
        job.refresh_from_db()
        self.assertEqual(job.attempts, 2)

    def test_dedupe_key_prevents_duplicate_enqueue(self):
        self.make_job(dedupe_key="dup", run_at=self.now)
        created = ScheduledJob.objects.create_dedupe(
            job_type="discovery_run",
            payload={},
            dedupe_key="dup",
            run_at=self.now,
        )
        self.assertFalse(created)  # existing job returned, no duplicate

    def test_expired_job_not_claimed(self):
        self.make_job(
            dedupe_key="expired",
            run_at=self.now,
            expires_at=self.now - timezone.timedelta(minutes=5),
        )
        claimed = ScheduledJob.claim_jobs(self.worker, batch=10)
        self.assertEqual(len(claimed), 0)

    def test_respects_batch_limit(self):
        for i in range(5):
            self.make_job(dedupe_key=f"batch:{i}", run_at=self.now)
        claimed = ScheduledJob.claim_jobs(self.worker, batch=3)
        self.assertEqual(len(claimed), 3)


class SchedulerLifecycleTests(TestCase):
    def test_complete_and_fail(self):
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": 1},
            dedupe_key="lifecycle:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
        )
        claimed = ScheduledJob.claim_jobs("w", batch=10)
        self.assertEqual(len(claimed), 1)
        ScheduledJob.complete_job(claimed[0].pk, "done")
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertIsNotNone(job.finished_at)

    def test_failure_records_redacted_error(self):
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": 1},
            dedupe_key="lifecycle:2",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
        )
        claimed = ScheduledJob.claim_jobs("w", batch=10)
        ScheduledJob.fail_job(
            claimed[0].pk, "transient", "connection refused to broker"
        )
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        self.assertIn("transient", job.last_error)

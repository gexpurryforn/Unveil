"""Tests for the persistent tick-loop scheduler (M5)."""

import threading
import unittest

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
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


class FailJobAtomicityTests(TestCase):
    """M9 S-8: the attempt counter must be incremented atomically.

    A bare ``job.attempts += 1; job.save()`` is a read-modify-write:
    concurrent fail_job calls (or a fail racing a lease steal) lose
    increments, which can keep a job retrying past its cap.

    Ruling (ledgered): a 16-thread SQLite version of this test was
    tried first and is environment-limited — SQLite raises
    "database table is locked" under the burst instead of queueing
    (the old code failed the same way), so it cannot pin the property
    deterministically on the dev backend. The SQL-mechanism pin below
    is deterministic on every backend (the increment must be column
    arithmetic, never a bound literal), and the true threaded test
    runs on PostgreSQL — the production backend — in
    FailJobThreadedAtomicityTests below (skipped locally).
    """

    def test_fail_job_increment_is_atomic_sql(self):
        import re

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={},
            dedupe_key="lifecycle:atomic-sql",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        with CaptureQueriesContext(connection) as ctx:
            ScheduledJob.fail_job(job.pk, "transient", "race probe")
        updates = [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].upper().startswith("UPDATE")
            and "CORE_SCHEDULEDJOB" in q["sql"].upper()
        ]
        self.assertTrue(updates, "fail_job must issue an UPDATE")

        def _normalize(sql):
            # Strip identifier quotes and the table prefix so the check
            # is backend-agnostic: SQLite renders F() as
            # "attempts" = ("core_scheduledjob"."attempts" + 1),
            # PostgreSQL as attempts = core_scheduledjob.attempts + 1
            # or attempts = attempts + 1.
            sql = sql.replace('"', "")
            return re.sub(r"core_scheduledjob\.", "", sql, flags=re.IGNORECASE)

        # The increment must be column arithmetic (F()), never a bound
        # literal value written from a stale Python-side read.
        atomic = re.compile(
            r"attempts\s*=\s*\(?\s*attempts\s*\+", re.IGNORECASE
        )
        self.assertTrue(
            any(atomic.search(_normalize(sql)) for sql in updates),
            f"expected an atomic attempts increment, got: {updates}",
        )
        # Correctness is preserved (the sequential path still works).
        job.refresh_from_db()
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)

class FailJobThreadedAtomicityTests(TransactionTestCase):
    """M9 S-8 (PostgreSQL only): concurrent fail_job calls are exact.

    Ruling (ledgered, from two CI-first-verification iterations):
    main-thread-created rows are NOT visible to worker connections on
    PostgreSQL under the test framework's transaction handling (the
    framework's main connection holds an open transaction; the workers'
    fresh connections use MVCC snapshots that exclude it — observed:
    attempts stayed 0, and an explicit ``connection.commit()`` raised
    TransactionManagementError inside the active atomic block). The
    proven pattern in this codebase is M7's DatabaseRateLimiter-
    ConcurrencyTests: worker threads create/act through their own
    fresh autocommit connections. So worker 0 creates the job (visible
    immediately), publishes the pk, and all 16 threads fail it; each
    worker closes its connection so DROP DATABASE at teardown does not
    fail with ObjectInUse. The main thread's final read sees everything
    (PostgreSQL READ COMMITTED: per-statement snapshots).
    """

    @unittest.skipUnless(
        connection.vendor == "postgresql",
        "threaded write-concurrency pin runs on PostgreSQL (CI); "
        "SQLite table-locks make it non-deterministic locally",
    )
    def test_concurrent_fail_job_increments_are_exact(self):
        import uuid as uuid_module

        threads_count = 16
        barrier = threading.Barrier(threads_count)
        pk_box = {}
        pk_ready = threading.Event()

        def run_worker(idx):
            try:
                barrier.wait()
                if idx == 0:
                    job = ScheduledJob.objects.create(
                        job_type="discovery_run",
                        payload={},
                        dedupe_key=f"lifecycle:atomic-threads:{uuid_module.uuid4().hex}",
                        run_at=timezone.now(),
                        status=ScheduledJob.Status.RUNNING,
                    )
                    pk_box["pk"] = job.pk
                    pk_ready.set()
                elif not pk_ready.wait(timeout=10):
                    raise RuntimeError("job pk never published")
                ScheduledJob.fail_job(pk_box["pk"], "transient", "race probe")
            finally:
                # Release this thread's connection before teardown.
                connection.close()

        threads = [
            threading.Thread(target=run_worker, args=(i,))
            for i in range(threads_count)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        # Give PostgreSQL a moment to release connections before teardown
        # (avoids "database is being accessed by other users" on DROP DATABASE).
        import time
        time.sleep(0.5)
        # Close the main thread's connection too.
        connection.close()
        job = ScheduledJob.objects.get(pk=pk_box["pk"])
        self.assertEqual(job.attempts, threads_count)

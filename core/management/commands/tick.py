"""Run the tick-loop scheduler once or in a loop.

Safe to run concurrently from multiple processes: job claiming uses a
single atomic conditional UPDATE, so exactly one worker executes each job.
Use --once for cron/systemd/Task Scheduler; --interval for long-running
operation. ``tick`` is optional for manual operation (use
``send_removal --confirm`` for operator-triggered sends) but required for
scheduled automation (reminders, re-checks, polls). Every pass also
prunes stale rate-limit rows (M7 review F2) so attacker-rotated keys
cannot grow the rate-limit table without bound.
"""

import logging
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.jobs import dispatch
from core.models import ScheduledJob

logger = logging.getLogger(__name__)

# Rate-limit rows older than this are pruned on every pass. Every tier
# window is <= 1h, so nothing this old can still affect enforcement; the
# generous age keeps pruning cheap (one indexed DELETE) while bounding
# table growth from IP-rotation / username-grinding key floods.
RATE_LIMIT_PRUNE_AGE_SECONDS = 86_400


class Command(BaseCommand):
    help = "Run the tick-loop scheduler: claim and dispatch due jobs."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Run a single claim/dispatch pass and exit.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=5,
            help="Seconds between passes when not using --once (default 5).",
        )
        parser.add_argument(
            "--max-jobs",
            type=int,
            default=25,
            help="Maximum jobs to claim per pass (default 25).",
        )
        parser.add_argument(
            "--job-type",
            type=str,
            help="Only claim jobs of this type.",
        )
        parser.add_argument(
            "--worker-id",
            type=str,
            default=None,
            help="Worker identifier (default hostname:pid:uuid).",
        )

    def handle(self, *args, **options):
        worker_id = options["worker_id"] or self._default_worker_id()
        once = options["once"]
        interval = options["interval"]
        max_jobs = options["max_jobs"]
        job_type = options["job_type"]

        self.stdout.write(
            f"tick starting (worker={worker_id}, once={once}, "
            f"max_jobs={max_jobs})"
        )

        while True:
            self._prune_rate_limits()
            self._ensure_daily_reminder_job()
            claimed = ScheduledJob.claim_jobs(
                worker_id, batch=max_jobs, job_type=job_type
            )
            for job in claimed:
                dispatch(job)
                self.stdout.write(
                    f"  job #{job.pk} {job.job_type} -> {job.status}"
                )
            if once:
                break
            time.sleep(interval)

    @staticmethod
    def _prune_rate_limits() -> None:
        """Prune stale rate-limit rows; never blocks job dispatch.

        Maintenance, not enforcement (M7 review F2): a prune failure is
        logged and skipped — enforcement itself still fails closed on
        database errors; stopping the scheduler would be worse.
        """
        from core.rate_limit import get_rate_limiter

        try:
            get_rate_limiter().cleanup(
                max_age_seconds=RATE_LIMIT_PRUNE_AGE_SECONDS
            )
        except Exception as exc:  # noqa: BLE001 - maintenance must not stop tick
            logger.warning(
                "rate-limit cleanup failed: %s", type(exc).__name__
            )

    @staticmethod
    def _ensure_daily_reminder_job() -> None:
        """Ensure exactly one deadline_followup job exists per UTC day.

        M9 S-6: the handler existed and was tested, but nothing in
        production ever enqueued it — the documented reminder automation
        ("required for scheduled automation (reminders, ...)") was dead
        code. A daily system job (owner NULL — not tied to any user's
        queue or cap; per-date dedupe key) makes the advertised
        capability real. The handler's once-per-day audit dedupe bounds
        mail to one reminder per request per day; reminder content is
        state + deadline + link only (no identity data).
        """
        today = timezone.now().strftime("%Y%m%d")
        ScheduledJob.objects.create_dedupe(
            job_type="deadline_followup",
            payload={},
            dedupe_key=f"deadline:{today}",
            run_at=timezone.now(),
            owner=None,
        )

    @staticmethod
    def _default_worker_id():
        import socket
        import uuid

        from os import getpid

        return f"{socket.gethostname()}:{getpid()}:{uuid.uuid4().hex[:8]}"

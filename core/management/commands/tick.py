"""Run the tick-loop scheduler once or in a loop.

Safe to run concurrently from multiple processes: job claiming uses a
single atomic conditional UPDATE, so exactly one worker executes each job.
Use --once for cron/systemd/Task Scheduler; --interval for long-running
operation. ``tick`` is optional for manual operation (use
``send_removal --confirm`` for operator-triggered sends) but required for
scheduled automation (reminders, re-checks, polls).
"""

import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.jobs import dispatch
from core.models import ScheduledJob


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
    def _default_worker_id():
        import socket
        import uuid

        from os import getpid

        return f"{socket.gethostname()}:{getpid()}:{uuid.uuid4().hex[:8]}"

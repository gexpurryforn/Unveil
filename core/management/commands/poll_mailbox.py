"""Poll the inbound mailbox once and classify responses.

Gated behind UNVEIL_IMAP_* settings; without them this is a no-op with a
warning. Safe to run from cron/Task Scheduler or via the email_poll
scheduler job.
"""

import logging

from django.core.management.base import BaseCommand

from core.jobs import email_poll_handler
from core.models import ScheduledJob

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Poll the inbound mailbox once and classify responses."

    def handle(self, *args, **options):
        import os

        if not os.environ.get("UNVEIL_IMAP_HOST"):
            self.stdout.write(
                "UNVEIL_IMAP_HOST not set; mailbox poll is a no-op."
            )
            return
        job = ScheduledJob.objects.create(
            job_type="email_poll",
            payload={},
            dedupe_key=f"poll:{__import__('uuid').uuid4().hex[:12]}",
            run_at=__import__("django.utils").timezone.now(),
            status=ScheduledJob.Status.RUNNING,
            owner=None,
        )
        try:
            email_poll_handler(job)
            job.refresh_from_db()
            self.stdout.write(f"Mailbox poll complete: {job.status}.")
        except Exception as exc:
            logger.exception("poll_mailbox failed")
            self.stderr.write(f"Mailbox poll failed: {exc}")

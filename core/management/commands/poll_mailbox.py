"""Poll inbound mailboxes (M5 operator path; M8 per-connection modes).

Modes:
- (no args): legacy operator mailbox (``UNVEIL_IMAP_*`` env), run inline.
  Without the env var this is a no-op with a warning — safe from cron.
- ``--connection PK``: enqueue one guarded ``email_poll`` job for a single
  mailbox connection; the tick scheduler executes it (no inline run).
- ``--all``: enqueue guarded jobs for every connection not in ``error``
  status (errored connections wait for the user to reconnect).

Enqueueing goes through ``core.mail.pipeline.enqueue_mailbox_poll``, which
skips when a pending/running job for the connection already exists —
repeated invocations never pile up jobs.
"""

import logging
import os
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.jobs import email_poll_handler
from core.models import MailboxConnection, ScheduledJob

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Poll inbound mailboxes: legacy operator mailbox inline, or "
        "enqueue guarded per-connection poll jobs."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--connection",
            type=int,
            default=None,
            help="Enqueue a guarded poll job for this mailbox connection.",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            dest="all_connections",
            help="Enqueue guarded poll jobs for every non-error mailbox connection.",
        )

    def handle(self, *args, **options):
        from core.mail.pipeline import enqueue_mailbox_poll

        if options.get("connection") is not None:
            self._enqueue_one(options["connection"], enqueue_mailbox_poll)
            return

        if options.get("all_connections"):
            count = 0
            for conn in MailboxConnection.objects.exclude(
                status=MailboxConnection.Status.ERROR
            ):
                if enqueue_mailbox_poll(conn):
                    count += 1
            self.stdout.write(f"Enqueued mailbox poll jobs for {count} connection(s).")
            return

        # Legacy operator path (M5 behavior, unchanged except redacted
        # stderr): inline run against the UNVEIL_IMAP_* mailbox.
        if not os.environ.get("UNVEIL_IMAP_HOST"):
            self.stdout.write("UNVEIL_IMAP_HOST not set; mailbox poll is a no-op.")
            return
        job = ScheduledJob.objects.create(
            job_type="email_poll",
            payload={},
            dedupe_key=f"poll:{uuid.uuid4().hex[:12]}",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
            owner=None,
        )
        try:
            email_poll_handler(job)
            job.refresh_from_db()
            self.stdout.write(f"Mailbox poll complete: {job.status}.")
        except Exception as exc:
            logger.exception("poll_mailbox failed")
            # Redacted: exception class name only, never message text.
            self.stderr.write(f"Mailbox poll failed: {type(exc).__name__}")

    def _enqueue_one(self, pk, enqueue):
        try:
            conn = MailboxConnection.objects.get(pk=pk)
        except MailboxConnection.DoesNotExist:
            raise CommandError(f"No mailbox connection with pk={pk}.")
        created = enqueue(conn)
        if created:
            self.stdout.write(f"Enqueued poll job for connection {pk}.")
        else:
            self.stdout.write(
                f"Connection {pk} already has a pending poll job."
            )
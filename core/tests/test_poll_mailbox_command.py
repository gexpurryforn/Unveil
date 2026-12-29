"""Tests for the poll_mailbox command modes (M8, spec §9 step 10).

--connection / --all enqueue guarded jobs (the scheduler executes them);
the no-arg legacy operator path is unchanged.
"""

import os
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import MailboxConnection, ScheduledJob


class PollMailboxCommandTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("poller", password="x")

    def _conn(self, **kw):
        kw.setdefault("provider", MailboxConnection.Provider.GENERIC)
        kw.setdefault("email_address", "cmd@mail.invalid")
        kw.setdefault("auth_method", MailboxConnection.AuthMethod.APP_PASSWORD)
        return MailboxConnection.objects.create(user=self.user, **kw)

    def test_connection_mode_enqueues_guarded_job(self):
        conn = self._conn()
        out = StringIO()
        call_command("poll_mailbox", "--connection", str(conn.pk), stdout=out)
        self.assertIn("Enqueued", out.getvalue())
        jobs = ScheduledJob.objects.filter(
            job_type="email_poll", payload__connection_id=conn.pk
        )
        self.assertEqual(jobs.count(), 1)
        job = jobs.first()
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        self.assertEqual(job.owner_id, self.user.pk)
        # Second call: the pending-job guard prevents a duplicate.
        out = StringIO()
        call_command("poll_mailbox", "--connection", str(conn.pk), stdout=out)
        self.assertIn("already has a pending poll job", out.getvalue())
        self.assertEqual(
            ScheduledJob.objects.filter(
                job_type="email_poll", payload__connection_id=conn.pk
            ).count(),
            1,
        )

    def test_connection_mode_unknown_pk(self):
        with self.assertRaises(CommandError):
            call_command("poll_mailbox", "--connection", "999999")

    def test_all_mode_skips_error_connections(self):
        active = self._conn(email_address="a@mail.invalid")
        unverified = self._conn(
            email_address="u@mail.invalid",
            status=MailboxConnection.Status.UNVERIFIED,
        )
        self._conn(
            email_address="e@mail.invalid",
            status=MailboxConnection.Status.ERROR,
        )
        out = StringIO()
        call_command("poll_mailbox", "--all", stdout=out)
        self.assertIn("2 connection(s)", out.getvalue())
        jobs = ScheduledJob.objects.filter(job_type="email_poll")
        self.assertEqual(jobs.count(), 2)
        conn_ids = {job.payload["connection_id"] for job in jobs}
        self.assertEqual(conn_ids, {active.pk, unverified.pk})

    def test_all_mode_respects_guard(self):
        self._conn()
        call_command("poll_mailbox", "--all")
        out = StringIO()
        call_command("poll_mailbox", "--all", stdout=out)
        self.assertIn("0 connection(s)", out.getvalue())
        self.assertEqual(
            ScheduledJob.objects.filter(job_type="email_poll").count(), 1
        )

    def test_no_args_without_env_is_noop(self):
        env = dict(os.environ)
        env.pop("UNVEIL_IMAP_HOST", None)
        out = StringIO()
        with mock.patch.dict(os.environ, env, clear=True):
            call_command("poll_mailbox", stdout=out)
        self.assertIn("no-op", out.getvalue())
        self.assertEqual(
            ScheduledJob.objects.filter(job_type="email_poll").count(), 0
        )
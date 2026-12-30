"""Tests for the rewired email_poll handler (M8, spec §9).

Covers the per-user connection branch (bootstrap, forward-only polling,
failure mapping, rescheduling guards, disconnect no-op), the operator
branch dropping unlinkable mail (spec §5.5), and credential redaction in
stored errors and logs. Synthetic only: fake IMAP server + fake OAuth
endpoint; no real mailbox is ever contacted.
"""

import json
import os
import ssl
import tempfile
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core import jobs
from core.mail.client import RealImapClient
from core.mail.pipeline import enqueue_mailbox_poll  # noqa: F401 (guard covered in task 7)
from core.mail.providers import PROVIDERS, ProviderAdapter
from core.models import (
    Broker,
    IdentityProfile,
    InboundMessage,
    Jurisdiction,
    MailboxConnection,
    RemovalRequest,
    ScheduledJob,
)
from core.tests.imap_test_server import FakeImapServer, MailboxFixture, generate_test_cert
from core.tests.oauth_test_server import FakeOAuthServer

MARKER_PW = "MARKER-PW-do-not-log"
USER_EMAIL = "pipe@mail.invalid"


def rfc822(subject, message_id=None, body="Hello.", in_reply_to=None):
    lines = [f"From: privacy@broker.invalid", f"To: {USER_EMAIL}"]
    if message_id:
        lines.append(f"Message-ID: {message_id}")
    if in_reply_to:
        lines.append(f"In-Reply-To: {in_reply_to}")
    lines.append(f"Subject: {subject}")
    headers = "\r\n".join(lines)
    return f"{headers}\r\n\r\n{body}\r\n"


class HandlerFixtureMixin:
    def make_fixtures(self):
        self.owner = User.objects.create_user("poll-owner", password="x")
        self.jurisdiction = Jurisdiction.objects.create(
            code="US", name="United States", law_name="CCPA", deadline_days=45
        )
        self.broker = Broker.objects.create(slug="poll-broker", name="Poll Broker (fictional)")
        self.profile = IdentityProfile.objects.create(owner=self.owner, label="Mine")

    def make_request(self, reply_token="tok-abc", state="SENT"):
        return RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state=state,
            reply_token=reply_token,
        )

    def make_connection(self, **kw):
        kw.setdefault("provider", MailboxConnection.Provider.GENERIC)
        kw.setdefault("email_address", USER_EMAIL)
        kw.setdefault("auth_method", MailboxConnection.AuthMethod.APP_PASSWORD)
        conn = MailboxConnection.objects.create(user=self.owner, **kw)
        if conn.auth_method == MailboxConnection.AuthMethod.APP_PASSWORD:
            conn.set_secret(MARKER_PW)
            conn.save(update_fields=["secret"])
        return conn

    def make_job(self, connection=None, payload=None):
        return ScheduledJob.objects.create(
            job_type="email_poll",
            payload=payload if payload is not None else {"connection_id": connection.pk},
            dedupe_key=f"testjob:{uuid.uuid4().hex}",
            run_at=timezone.now(),
            owner=connection.user if connection else None,
        )


class PerUserPollTests(HandlerFixtureMixin, TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.cert_path, cls.key_path = generate_test_cert(cls._tmp.name)
        cls.ctx = ssl.create_default_context(cafile=cls.cert_path)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.make_fixtures()
        self.server = FakeImapServer(cert_path=self.cert_path, key_path=self.key_path)
        self.server.auth_expected_user = USER_EMAIL
        self.server.auth_expected_password = MARKER_PW
        self.server.start()
        self.addCleanup(self.server.stop)

        # Seam: build real clients pointed at the fake server.
        patcher = mock.patch.object(jobs, "_build_client", self._fake_build_client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fake_build_client(self, connection, secret_value):
        return RealImapClient(
            "127.0.0.1",
            self.server.port,
            connection.email_address,
            secret_value,
            ssl_context=self.ctx,
            timeout=5,
        )

    def _rec(self):
        return self.server.connections[0]

    # -- happy path ---------------------------------------------------------

    def test_per_user_poll_processes_linked_mail(self):
        req = self.make_request(reply_token="tok-abc")
        conn = self.make_connection(
            imap_host="127.0.0.1",
            imap_port=self.server.port,
            uid_validity="9",
            last_uid=3,  # pre-bootstrapped: next eligible UID
        )
        self.server.mailbox = MailboxFixture(
            uid_validity="9",
            uid_next=3,
            messages=[
                (
                    3,
                    "Auto-Submitted: auto-replied\r\n"
                    + rfc822(
                        "[UVR-tok-abc] Re: your request",
                        message_id="<poll-3@broker.invalid>",
                        body="Contact someone@example.invalid at +1 (555) 987-6543.",
                    ),
                ),
            ],
        )
        job = self.make_job(conn)
        jobs.email_poll_handler(job)

        rows = InboundMessage.objects.all()
        self.assertEqual(rows.count(), 1)
        row = rows.first()
        self.assertEqual(row.removal_request_id, req.pk)
        self.assertEqual(row.mailbox_connection_id, conn.pk)
        self.assertEqual(row.source_uid, "3")
        self.assertEqual(row.uid_validity, "9")
        self.assertEqual(row.message_id, "<poll-3@broker.invalid>")
        self.assertEqual(row.classification, "auto_ack")
        self.assertEqual(row.confidence, "high")
        self.assertIn("[redacted]", row.snippet)
        self.assertNotIn("someone@example.invalid", row.snippet)
        self.assertNotIn("987", row.snippet)
        # high confidence + SENT -> ACKNOWLEDGED via the pipeline gate
        req.refresh_from_db()
        self.assertEqual(req.state, "ACKNOWLEDGED")
        # cursor advanced past the processed UID; sync status ok
        conn.refresh_from_db()
        self.assertEqual(conn.last_uid, 4)
        self.assertEqual(conn.last_sync_status, MailboxConnection.SyncStatus.OK)
        self.assertIsNotNone(conn.last_sync_at)
        # job done; exactly one pending successor for the connection
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        pending = ScheduledJob.objects.filter(
            job_type="email_poll",
            status=ScheduledJob.Status.PENDING,
            payload__connection_id=conn.pk,
        )
        self.assertEqual(pending.count(), 1)

    def test_unlinkable_dropped_per_user(self):
        self.make_request(reply_token="tok-abc")
        conn = self.make_connection(
            imap_host="127.0.0.1",
            imap_port=self.server.port,
            uid_validity="9",
            last_uid=3,
        )
        self.server.mailbox = MailboxFixture(
            uid_validity="9",
            uid_next=3,
            messages=[
                (3, rfc822(
                    "Newsletter: October updates",
                    message_id="<news@other.invalid>",
                    body="Completely unrelated mail.",
                )),
            ],
        )
        job = self.make_job(conn)
        jobs.email_poll_handler(job)

        # Nothing persisted for the unlinkable message...
        self.assertEqual(InboundMessage.objects.count(), 0)
        # ...and its body never crossed the wire (headers only).
        fetches = self._rec()["uid_fetches"]
        self.assertEqual([k for (_u, k) in fetches if _u == 3], ["headers"])
        # cursor still advances (the message is consumed/ignored).
        conn.refresh_from_db()
        self.assertEqual(conn.last_uid, 4)
        self.assertEqual(conn.last_sync_status, MailboxConnection.SyncStatus.OK)

    # -- bootstrap ------------------------------------------------------------

    def test_bootstrap_adopts_uidnext_forward_only(self):
        self.make_request(reply_token="tok-abc")
        conn = self.make_connection(
            imap_host="127.0.0.1", imap_port=self.server.port
        )  # uid_validity="", last_uid=0
        msgs = [(i, rfc822(f"old {i}", message_id=f"<old{i}@b.invalid>")) for i in range(1, 6)]
        self.server.mailbox = MailboxFixture(uid_validity="5", uid_next=6, messages=msgs)
        job = self.make_job(conn)
        jobs.email_poll_handler(job)

        conn.refresh_from_db()
        self.assertEqual(conn.uid_validity, "5")
        self.assertEqual(conn.last_uid, 6)  # == UIDNEXT: nothing historical
        self.assertEqual(conn.last_sync_status, MailboxConnection.SyncStatus.OK)
        self.assertEqual(InboundMessage.objects.count(), 0)

    def test_validity_change_rebootstraps_forward(self):
        self.make_request(reply_token="tok-abc")
        conn = self.make_connection(
            imap_host="127.0.0.1",
            imap_port=self.server.port,
            uid_validity="5",
            last_uid=6,
        )
        # Server rebuilt the mailbox: new epoch, uid_next 20. A re-uploaded
        # old message (uid 15) and a genuinely new one (uid 20) exist.
        self.server.mailbox = MailboxFixture(
            uid_validity="6",
            uid_next=20,
            messages=[
                (15, rfc822("[UVR-tok-abc] re-uploaded old", message_id="<reup@b.invalid>")),
                (20, rfc822("[UVR-tok-abc] fresh reply", message_id="<fresh@b.invalid>")),
            ],
        )
        job = self.make_job(conn)
        jobs.email_poll_handler(job)

        conn.refresh_from_db()
        self.assertEqual(conn.uid_validity, "6")
        self.assertEqual(conn.last_uid, 21)  # adopted 20, processed 20
        rows = InboundMessage.objects.filter(message_id="<fresh@b.invalid>")
        self.assertEqual(rows.count(), 1)
        self.assertEqual(InboundMessage.objects.filter(message_id="<reup@b.invalid>").count(), 0)

    # -- failure mapping ---------------------------------------------------------

    def test_auth_failure_counting_and_error_status(self):
        self.server.auth_fail = True
        conn = self.make_connection(imap_host="127.0.0.1", imap_port=self.server.port)
        for expected in (1, 2):
            job = self.make_job(conn)
            jobs.email_poll_handler(job)
            conn.refresh_from_db()
            self.assertEqual(conn.consecutive_auth_failures, expected)
            self.assertEqual(conn.status, MailboxConnection.Status.ACTIVE)
        # Third failure trips the threshold.
        job = self.make_job(conn)
        jobs.email_poll_handler(job)
        conn.refresh_from_db()
        self.assertEqual(conn.consecutive_auth_failures, 3)
        self.assertEqual(conn.status, MailboxConnection.Status.ERROR)
        self.assertEqual(conn.last_error, "authentication failed - reconnect required")
        connections_before = len(self.server.connections)
        # A further job no-ops without connecting.
        job = self.make_job(conn)
        jobs.email_poll_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(len(self.server.connections), connections_before)

    def test_transient_failure_retries_single_successor(self):
        conn = self.make_connection(imap_host="127.0.0.1", imap_port=self.server.port)

        class BrokenClient:
            def connect(self):
                raise OSError("connection should not be stored verbatim")

            def close(self):
                pass

        with mock.patch.object(jobs, "_build_client", lambda c, s: BrokenClient()):
            job = self.make_job(conn)
            with self.assertLogs("core.jobs", level="DEBUG"):
                jobs.email_poll_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)  # transient retry
        self.assertEqual(job.attempts, 1)
        # M5's fail_job stores "<error_class>: <redacted message>" — the
        # message is the exception class name only, never its text.
        self.assertEqual(job.last_error, "transient: OSError")
        # Exactly one job exists for the connection: the retried row itself.
        self.assertEqual(
            ScheduledJob.objects.filter(
                job_type="email_poll", payload__connection_id=conn.pk
            ).count(),
            1,
        )

    def test_unverified_promotes_to_active(self):
        self.make_request(reply_token="tok-abc")
        conn = self.make_connection(
            imap_host="127.0.0.1",
            imap_port=self.server.port,
            status=MailboxConnection.Status.UNVERIFIED,
            uid_validity="9",
            last_uid=3,
        )
        self.server.mailbox = MailboxFixture(
            uid_validity="9",
            uid_next=3,
            messages=[(3, rfc822("[UVR-tok-abc] hi", message_id="<v@b.invalid>"))],
        )
        job = self.make_job(conn)
        jobs.email_poll_handler(job)
        conn.refresh_from_db()
        self.assertEqual(conn.status, MailboxConnection.Status.ACTIVE)

    def test_running_job_noops_after_disconnect(self):
        conn = self.make_connection(imap_host="127.0.0.1", imap_port=self.server.port)
        job = self.make_job(conn)
        conn.delete()  # user disconnected while the job waited
        jobs.email_poll_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(len(self.server.connections), 0)

    def test_mid_poll_disconnect_enqueues_no_successor(self):
        # M9 B-2: connection deleted DURING the poll (after the handler
        # loaded it). The handler's final state write must be a conditional
        # UPDATE, not a bare instance save() — Django's save() falls back
        # to INSERT when its UPDATE matches no rows, which would RESURRECT
        # the deleted connection (stale cursor + secret ciphertext
        # re-persisted), silently undo the user's disconnect, and enqueue a
        # successor that re-polls the removed connection.
        conn = self.make_connection()
        job = self.make_job(conn)
        client = mock.Mock()
        client.mailbox_status.return_value = ("1", 1)

        def _delete_mid_poll(cursor_uid, max_messages=50):
            MailboxConnection.objects.filter(pk=conn.pk).delete()
            return []

        client.fetch_since.side_effect = _delete_mid_poll
        with mock.patch.object(jobs, "_build_client", return_value=client):
            jobs.email_poll_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        # The disconnect STICKS: no resurrection, no successor.
        self.assertFalse(
            MailboxConnection.objects.filter(pk=conn.pk).exists()
        )
        self.assertFalse(
            ScheduledJob.objects.filter(
                job_type="email_poll",
                status=ScheduledJob.Status.PENDING,
                payload__connection_id=conn.pk,
            ).exists()
        )

    def test_no_credentials_in_errors_or_logs(self):
        # Auth failure: fixed-text errors; the credential never lands in
        # stored fields.
        self.server.auth_fail = True
        conn = self.make_connection(imap_host="127.0.0.1", imap_port=self.server.port)
        job = self.make_job(conn)
        jobs.email_poll_handler(job)
        job.refresh_from_db()
        conn.refresh_from_db()
        stored = (job.last_error or "") + (conn.last_error or "")
        self.assertNotIn(MARKER_PW, stored)

        # Transient failure: the traceback goes to the server log; stored
        # error text is the redacted class name, never the message.
        class BrokenClient:
            def connect(self):
                raise OSError("connection refused")

            def close(self):
                pass

        conn2 = self.make_connection(
            imap_host="127.0.0.1", imap_port=self.server.port,
            email_address="pipe2@mail.invalid",
        )
        job2 = self.make_job(conn2)
        with mock.patch.object(jobs, "_build_client", lambda c, s: BrokenClient()):
            with self.assertLogs("core.jobs", level="DEBUG") as captured:
                jobs.email_poll_handler(job2)
        job2.refresh_from_db()
        haystack = "\n".join(captured.output) + (job2.last_error or "")
        self.assertNotIn(MARKER_PW, haystack)
        self.assertIn("OSError", job2.last_error)  # class name stored
        self.assertNotIn("connection refused", job2.last_error)  # message redacted


class OAuthRefreshTests(HandlerFixtureMixin, TestCase):
    def setUp(self):
        self.oath = FakeOAuthServer()
        self.oath.start()
        self.addCleanup(self.oath.stop)
        self.make_fixtures()

        env = {
            "UNVEIL_OAUTH_GOOGLE_CLIENT_ID": "cid",
            "UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET": "csecret",
        }
        patcher_env = mock.patch.dict(os.environ, env, clear=False)
        patcher_env.start()
        self.addCleanup(patcher_env.stop)

        test_adapter = ProviderAdapter(
            slug="gmail",
            display_name="Gmail (test)",
            imap_host="imap.gmail.test.invalid",
            imap_port=993,
            auth_methods=("oauth2",),
            oauth_client_id_env="UNVEIL_OAUTH_GOOGLE_CLIENT_ID",
            oauth_client_secret_env="UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET",
            authorize_url=f"{self.oath.base_url}/authorize",
            token_url=f"{self.oath.base_url}/token",
            revoke_url=f"{self.oath.base_url}/revoke",
            scopes="fake-scope",
            instructions="",
        )
        patcher = mock.patch.dict(PROVIDERS, {"gmail": test_adapter})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _oauth_connection(self, expires_at):
        conn = MailboxConnection.objects.create(
            user=self.owner,
            provider=MailboxConnection.Provider.GMAIL,
            email_address="someone@gmail.test.invalid",
            auth_method=MailboxConnection.AuthMethod.OAUTH2,
        )
        bundle = {
            "access_token": "old-access",
            "refresh_token": "old-refresh",
            "expires_at": expires_at.isoformat(),
            "scope": "fake-scope",
        }
        conn.set_secret(json.dumps(bundle))
        conn.save(update_fields=["secret"])
        return conn

    def test_invalid_grant_marks_error(self):
        self.oath.token_responses = [(400, {"error": "invalid_grant"})]
        conn = self._oauth_connection(expires_at=timezone.now() - timedelta(hours=1))
        job = self.make_job(conn)
        jobs.email_poll_handler(job)
        conn.refresh_from_db()
        self.assertEqual(conn.status, MailboxConnection.Status.ERROR)
        self.assertEqual(conn.last_error, "reauthorization required")
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)

    def test_fresh_token_skips_refresh(self):
        # expires far in the future: no refresh call, poll proceeds to IMAP
        # (which fails to resolve the fake host -> transient; what matters is
        # that the token endpoint was NOT contacted).
        conn = self._oauth_connection(expires_at=timezone.now() + timedelta(hours=1))
        job = self.make_job(conn)
        with mock.patch.object(jobs, "_build_client") as fake_build:
            fake_build.return_value = mock.Mock(
                connect=mock.Mock(side_effect=OSError("down")), close=mock.Mock()
            )
            # Capture the expected logger.exception output (keeps test
            # output pristine and lets us assert no token material leaked).
            with self.assertLogs("core.jobs", level="DEBUG") as captured:
                jobs.email_poll_handler(job)
        self.assertEqual(self.oath.recorded, [])  # no refresh call
        self.assertNotIn("old-access", "\n".join(captured.output))
        self.assertNotIn("old-refresh", "\n".join(captured.output))
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)  # transient retry


class OperatorBranchTests(HandlerFixtureMixin, TestCase):
    def setUp(self):
        self.make_fixtures()

    def test_operator_branch_drops_unlinkable(self):
        from core.mail.client import FakeImap

        self.make_request(reply_token="tok-abc")
        linked = rfc822("[UVR-tok-abc] Re: request", message_id="<op-1@b.invalid>")
        unlinked = rfc822("Neville newsletter", message_id="<op-2@b.invalid>")
        fake = FakeImap([linked, unlinked])
        with mock.patch.object(jobs, "_get_imap_client", lambda: fake):
            job = self.make_job(payload={})  # operator job: no connection_id
            jobs.email_poll_handler(job)

        rows = InboundMessage.objects.all()
        self.assertEqual(rows.count(), 1)  # only the linked message persisted
        self.assertEqual(rows.first().message_id, "<op-1@b.invalid>")
        self.assertIsNone(rows.first().mailbox_connection_id)
        self.assertEqual(rows.first().source_uid, "0")
        # Legacy \Seen contract: everything fetched is marked seen.
        self.assertEqual(fake.seen, {0, 1})
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)

    def test_operator_noop_without_env(self):
        env = dict(os.environ)
        env.pop("UNVEIL_IMAP_HOST", None)
        with mock.patch.dict(os.environ, env, clear=True):
            job = self.make_job(payload={})
            jobs.email_poll_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(InboundMessage.objects.count(), 0)
"""Cross-cutting security & privacy audit tests (M8, plan task 13).

Pins the guarantees that span tasks: credentials never reach logs, DB
error fields, audit rows, or stored snippets; unrelated/phishing mail is
never persisted or body-fetched; refresh rotation persists; the refresh
threshold boundary holds; XOAUTH2 never falls back to a password; user
connections are always TLS; account deletion cascades cleanly; and
phishing that links via a stolen token can at most reach
BROKER_CLAIMS_REMOVED review — never VERIFIED_REMOVED.

Synthetic only: fake IMAP server + fake OAuth endpoint. No real mailbox,
provider, or network is ever contacted.
"""

import json
import logging
import os
import ssl
import tempfile
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import jobs
from core.mail.client import RealImapClient
from core.mail.pipeline import TRANSITION_MAP
from core.mail.providers import PROVIDERS, ProviderAdapter
from core.models import (
    AuditEvent,
    Broker,
    IdentityProfile,
    InboundMessage,
    Jurisdiction,
    MailboxConnection,
    RemovalRequest,
    ScheduledJob,
)
from core.tests.imap_test_server import (
    FakeImapServer,
    MailboxFixture,
    generate_test_cert,
)
from core.tests.oauth_test_server import FakeOAuthServer

PW_MARKER = "MARKER-PW-742"
AT_MARKER = "MARKER-AT-742"
RT_MARKER = "MARKER-RT-742"

OAUTH_ENV = {
    "UNVEIL_OAUTH_GOOGLE_CLIENT_ID": "cid-test",
    "UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET": "csecret-test",
}


class _CaptureHandler(logging.Handler):
    """Collects formatted output of every log record (incl. tracebacks)."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.output = []

    def emit(self, record):
        try:
            self.output.append(self.format(record))
        except Exception:
            pass


def rfc822(subject, message_id=None, frm="privacy@broker.invalid", body="Hello."):
    lines = [f"From: {frm}", "To: someone@mail.invalid"]
    if message_id:
        lines.append(f"Message-ID: {message_id}")
    lines.append(f"Subject: {subject}")
    return "\r\n".join(lines) + f"\r\n\r\n{body}\r\n"


class MailboxSecurityTests(TestCase):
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
        self.user = User.objects.create_user("sec-user", password="x")
        self.jurisdiction = Jurisdiction.objects.create(
            code="US", name="United States", law_name="CCPA", deadline_days=45
        )
        self.broker = Broker.objects.create(
            slug="sec-broker", name="Security Broker (fictional)"
        )
        self.profile = IdentityProfile.objects.create(owner=self.user, label="Mine")

        self.imap = FakeImapServer(
            cert_path=self.cert_path, key_path=self.key_path
        )
        self.imap.auth_expected_user = "someone@mail.invalid"
        self.imap.auth_expected_password = PW_MARKER
        self.imap.auth_expected_token = AT_MARKER
        self.imap.start()
        self.addCleanup(self.imap.stop)

        self.oath = FakeOAuthServer()
        self.oath.start()
        self.addCleanup(self.oath.stop)

        env_patch = mock.patch.dict(os.environ, OAUTH_ENV, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        test_adapter = ProviderAdapter(
            slug="gmail",
            display_name="Gmail (test)",
            imap_host="imap.gmail.test.invalid",
            imap_port=993,
            auth_methods=("app_password", "oauth2"),
            oauth_client_id_env="UNVEIL_OAUTH_GOOGLE_CLIENT_ID",
            oauth_client_secret_env="UNVEIL_OAUTH_GOOGLE_CLIENT_SECRET",
            authorize_url=f"{self.oath.base_url}/authorize",
            token_url=f"{self.oath.base_url}/token",
            revoke_url=f"{self.oath.base_url}/revoke",
            scopes="fake-scope",
            instructions="",
        )
        provider_patch = mock.patch.dict(PROVIDERS, {"gmail": test_adapter})
        provider_patch.start()
        self.addCleanup(provider_patch.stop)

        # Capture ALL log output for credential-leak scans.
        self.capture = _CaptureHandler()
        root = logging.getLogger()
        root.addHandler(self.capture)
        self.addCleanup(root.removeHandler, self.capture)

    # -- helpers ----------------------------------------------------------------

    def make_app_password_conn(self, **kw):
        kw.setdefault("provider", MailboxConnection.Provider.GENERIC)
        kw.setdefault("email_address", "someone@mail.invalid")
        kw.setdefault(
            "auth_method", MailboxConnection.AuthMethod.APP_PASSWORD
        )
        kw.setdefault("imap_host", "127.0.0.1")
        kw.setdefault("imap_port", self.imap.port)
        conn = MailboxConnection.objects.create(user=self.user, **kw)
        conn.set_secret(PW_MARKER)
        conn.save(update_fields=["secret"])
        return conn

    def make_oauth_conn(
        self,
        refresh_token=RT_MARKER,
        expires_delta=timedelta(hours=-1),
        email="someone@gmail.test.invalid",
    ):
        conn = MailboxConnection.objects.create(
            user=self.user,
            provider=MailboxConnection.Provider.GMAIL,
            email_address=email,
            auth_method=MailboxConnection.AuthMethod.OAUTH2,
        )
        bundle = {
            "access_token": AT_MARKER,
            "refresh_token": refresh_token,
            "expires_at": (timezone.now() + expires_delta).isoformat(),
            "scope": "fake-scope",
        }
        conn.set_secret(json.dumps(bundle))
        conn.save(update_fields=["secret"])
        return conn

    def make_job(self, conn):
        return ScheduledJob.objects.create(
            job_type="email_poll",
            payload={"connection_id": conn.pk},
            dedupe_key=f"secjob:{uuid.uuid4().hex}",
            run_at=timezone.now(),
            owner=self.user,
        )

    def real_client_factory(self, timeout=2):
        def _build(connection, secret_value):
            kwargs = {"ssl_context": self.ctx, "timeout": timeout}
            if connection.is_oauth2():
                # Mirror jobs._build_client: the secret is the access
                # token, never a LOGIN password.
                return RealImapClient(
                    "127.0.0.1",
                    self.imap.port,
                    connection.email_address,
                    "",
                    oauth2_token=secret_value,
                    **kwargs,
                )
            return RealImapClient(
                "127.0.0.1",
                self.imap.port,
                connection.email_address,
                secret_value,
                **kwargs,
            )

        return _build

    def haystack(self):
        """Everything an attacker-with-a-read-footprint could see."""
        parts = list(self.capture.output)
        for conn in MailboxConnection.objects.all():
            parts += [conn.secret, conn.last_error, conn.email_address]
        for job in ScheduledJob.objects.all():
            parts += [job.last_error, json.dumps(job.payload, default=str)]
        for audit in AuditEvent.objects.all():
            parts.append(audit.action + audit.target_type + str(audit.target_id))
            parts.append(json.dumps(audit.metadata, default=str))
        for msg in InboundMessage.objects.all():
            parts += [msg.snippet, msg.message_id]
        return "\n".join(str(p) for p in parts)

    def broken_client(self):
        return mock.Mock(
            connect=mock.Mock(side_effect=OSError("down")), close=mock.Mock()
        )

    # -- cross-stack credential leak ------------------------------------------

    def test_no_credentials_in_any_log_across_stack(self):
        # Phase A: app-password poll — auth-failure run, then a transient
        # timeout run (which does log a traceback).
        conn = self.make_app_password_conn()
        self.imap.auth_fail = True
        self.imap.mailbox = MailboxFixture(uid_validity="1", uid_next=2)
        with mock.patch.object(jobs, "_build_client", self.real_client_factory()):
            jobs.email_poll_handler(self.make_job(conn))
        self.imap.auth_fail = False
        self.imap.delay_before_greeting = 1.0
        with mock.patch.object(
            jobs, "_build_client", self.real_client_factory(timeout=0.5)
        ):
            jobs.email_poll_handler(self.make_job(conn))
        self.imap.delay_before_greeting = 0.0

        # Phase B: OAuth refresh hits invalid_grant (the refresh token goes
        # over the wire to the fake endpoint — must not land in logs/DB).
        oath_conn = self.make_oauth_conn()
        self.oath.token_responses = [(400, {"error": "invalid_grant"})]
        with mock.patch.object(jobs, "_build_client", self.real_client_factory()):
            jobs.email_poll_handler(self.make_job(oath_conn))
        oath_conn.refresh_from_db()
        self.assertEqual(oath_conn.status, MailboxConnection.Status.ERROR)

        # Phase C: disconnect the OAuth connection (revocation path logs
        # the outcome, never the token).
        self.client.force_login(self.user)
        self.client.post(
            reverse("mailbox-disconnect", args=[oath_conn.pk]), {"confirm": "yes"}
        )

        hay = self.haystack()
        for marker in (PW_MARKER, AT_MARKER, RT_MARKER):
            self.assertNotIn(marker, hay)
        # Sanity: the phases actually ran (refresh was attempted).
        self.assertTrue(
            any(r["path"] == "/token" for r in self.oath.recorded),
            "expected a token-endpoint call during phase B",
        )

    # -- refresh lifecycle -------------------------------------------------------

    def test_refresh_rotation_persisted(self):
        conn = self.make_oauth_conn(refresh_token=RT_MARKER)
        self.oath.token_responses = [
            (
                200,
                {
                    "access_token": "new-at",
                    "refresh_token": "new-rt",
                    "expires_in": 3600,
                    "scope": "fake-scope",
                },
            )
        ]
        with mock.patch.object(jobs, "_build_client") as fake_build:
            fake_build.return_value = self.broken_client()
            jobs.email_poll_handler(self.make_job(conn))
        conn.refresh_from_db()
        bundle = json.loads(conn.get_secret())
        self.assertEqual(bundle["refresh_token"], "new-rt")  # rotated token persisted
        self.assertEqual(bundle["access_token"], "new-at")
        sent = [r for r in self.oath.recorded if r["path"] == "/token"]
        self.assertEqual(len(sent), 1)
        self.assertIn(b"refresh_token=" + RT_MARKER.encode(), sent[0]["body"])

    def test_refresh_threshold_boundary(self):
        # now + 119s -> inside the 120s window: refresh attempted.
        conn = self.make_oauth_conn(
            email="b1@mail.test.invalid", expires_delta=timedelta(seconds=119)
        )
        with mock.patch.object(jobs, "_build_client") as fake_build:
            fake_build.return_value = self.broken_client()
            jobs.email_poll_handler(self.make_job(conn))
        tokens = [r for r in self.oath.recorded if r["path"] == "/token"]
        self.assertEqual(len(tokens), 1)

        # now + 121s -> outside the window: no refresh call.
        conn2 = self.make_oauth_conn(
            email="b2@mail.test.invalid", expires_delta=timedelta(seconds=121)
        )
        self.oath.reset()
        with mock.patch.object(jobs, "_build_client") as fake_build:
            fake_build.return_value = self.broken_client()
            jobs.email_poll_handler(self.make_job(conn2))
        tokens = [r for r in self.oath.recorded if r["path"] == "/token"]
        self.assertEqual(len(tokens), 0)

    def test_xoauth2_never_falls_back_to_password(self):
        conn = self.make_oauth_conn()
        self.imap.auth_fail = True
        self.imap.mailbox = MailboxFixture(uid_validity="1", uid_next=2)
        with mock.patch.object(jobs, "_build_client", self.real_client_factory()):
            jobs.email_poll_handler(self.make_job(conn))
        rec = self.imap.connections[0]
        self.assertIn("AUTHENTICATE", rec["commands"])
        self.assertNotIn("LOGIN", rec["commands"])
        conn.refresh_from_db()
        self.assertEqual(conn.consecutive_auth_failures, 1)

    def test_generic_host_tls_only(self):
        # _build_client always produces a TLS-configured client, and the
        # socket it opens is IMAP4_SSL — there is no plaintext path for
        # user connections (the legacy operator env path is separate).
        conn = self.make_app_password_conn()
        client = jobs._build_client(conn, PW_MARKER)
        self.assertIsInstance(client, RealImapClient)
        self.assertTrue(client.use_ssl)
        with mock.patch("core.mail.client.imaplib.IMAP4_SSL") as ssl_ctor, mock.patch(
            "core.mail.client.imaplib.IMAP4"
        ) as plain_ctor:
            client.connect()
        ssl_ctor.assert_called_once()
        plain_ctor.assert_not_called()

        oauth_conn = self.make_oauth_conn()
        oauth_client = jobs._build_client(oauth_conn, AT_MARKER)
        self.assertTrue(oauth_client.use_ssl)
        self.assertEqual(oauth_client.oauth2_token, AT_MARKER)
        with mock.patch("core.mail.client.imaplib.IMAP4_SSL") as ssl_ctor, mock.patch(
            "core.mail.client.imaplib.IMAP4"
        ) as plain_ctor:
            oauth_client.connect()
        ssl_ctor.assert_called_once()
        plain_ctor.assert_not_called()

    # -- DB hygiene ----------------------------------------------------------------

    def test_no_raw_body_or_unrelated_mail_in_db(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="SENT",
            reply_token="sec-tok",
        )
        conn = self.make_app_password_conn(uid_validity="9", last_uid=3)
        self.imap.mailbox = MailboxFixture(
            uid_validity="9",
            uid_next=3,
            messages=[
                (
                    3,
                    rfc822(
                        "[UVR-sec-tok] Re: request",
                        message_id="<sec-3@b.invalid>",
                        body="SECRET-BODY-LINKED-xyz accepted.",
                    ),
                ),
                (
                    4,
                    rfc822(
                        "Neville newsletter",
                        message_id="<sec-4@b.invalid>",
                        body="SECRET-BODY-UNLINKED-abc newsletter content.",
                    ),
                ),
                (
                    5,
                    rfc822(
                        "Opt-out confirmed",
                        message_id="<sec-5@b.invalid>",
                        frm="spoofed@not-the-broker.invalid",
                        body="SECRET-BODY-PHISHING-qqq we removed everything.",
                    ),
                ),
            ],
        )
        with mock.patch.object(jobs, "_build_client", self.real_client_factory()):
            jobs.email_poll_handler(self.make_job(conn))

        rows = list(InboundMessage.objects.all())
        self.assertEqual(len(rows), 1)  # only the linked message persists
        self.assertEqual(rows[0].removal_request_id, req.pk)
        persisted = "\n".join(r.snippet + r.message_id for r in rows)
        self.assertNotIn("SECRET-BODY-UNLINKED", persisted)
        self.assertNotIn("SECRET-BODY-PHISHING", persisted)
        for r in rows:
            self.assertLessEqual(len(r.snippet), 500)
        # Server-side: the body crossed the wire only for the linked UID.
        fetches = self.imap.connections[0]["uid_fetches"]
        body_uids = {u for (u, kind) in fetches if kind == "body"}
        self.assertEqual(body_uids, {3})

    def test_account_deletion_cascades(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="SENT",
        )
        conn = self.make_app_password_conn()
        msg = InboundMessage.objects.create(
            removal_request=req,
            mailbox_connection=conn,
            classification="auto_ack",
            confidence="high",
            snippet="redacted snippet.",
        )
        self.make_job(conn)

        user_pk = self.user.pk  # the instance is unusable after deletion
        self.user.delete()

        self.assertEqual(MailboxConnection.objects.count(), 0)
        self.assertEqual(
            ScheduledJob.objects.filter(owner_id=user_pk).count(), 0
        )
        # Redacted metadata rows survive detached (audit precedent), with
        # both foreign keys nulled — never dangling ciphertext references.
        msg.refresh_from_db()
        self.assertTrue(InboundMessage.objects.filter(pk=msg.pk).exists())
        self.assertIsNone(msg.mailbox_connection_id)
        self.assertIsNone(msg.removal_request_id)

    # -- phishing --------------------------------------------------------------------

    def test_phishing_linked_mail_is_broker_claim_only(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="SENT",
            reply_token="sec-tok",
        )
        conn = self.make_app_password_conn(uid_validity="9", last_uid=3)
        self.imap.mailbox = MailboxFixture(
            uid_validity="9",
            uid_next=3,
            messages=[
                (
                    3,
                    rfc822(
                        "[UVR-sec-tok] Opt-out confirmed",
                        message_id="<phish@b.invalid>",
                        frm="spoofed@not-the-broker.invalid",
                        body="Your data has been removed from all our services.",
                    ),
                )
            ],
        )
        with mock.patch.object(jobs, "_build_client", self.real_client_factory()):
            jobs.email_poll_handler(self.make_job(conn))

        rows = InboundMessage.objects.all()
        self.assertEqual(rows.count(), 1)
        row = rows.first()
        # Spoofed sender + stolen token links it; the claim is recorded as
        # the broker's claim, at classifier confidence (medium) — which by
        # the owner-confirmed gate never auto-transitions, and the map has
        # no path to VERIFIED_REMOVED at all.
        self.assertEqual(row.classification, "removal_confirmed")
        req.refresh_from_db()
        self.assertEqual(req.state, "SENT")
        self.assertNotIn("VERIFIED_REMOVED", TRANSITION_MAP.values())
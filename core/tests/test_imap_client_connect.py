"""Tests for the production IMAP client: connect/auth/status/close (M8).

Runs exclusively against the in-process protocol-level fake IMAP server
(core/tests/imap_test_server.py) over loopback TLS with a test-generated
certificate. No real IMAP server, mailbox, or credential is ever touched.
"""

import imaplib
import ssl
import tempfile

from django.test import TestCase

from core.mail.client import RealImapClient
from core.tests.imap_test_server import FakeImapServer, MailboxFixture, generate_test_cert

EXPECTED_USER = "tester@example.invalid"
EXPECTED_PASSWORD = "pw-marker"
EXPECTED_TOKEN = "tok-marker"


class ClientConnectTests(TestCase):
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
        self.server = FakeImapServer(
            cert_path=self.cert_path,
            key_path=self.key_path,
            mailbox=MailboxFixture(uid_validity="7", uid_next=123),
        )
        self.server.auth_expected_user = EXPECTED_USER
        self.server.auth_expected_password = EXPECTED_PASSWORD
        self.server.auth_expected_token = EXPECTED_TOKEN
        self.server.start()

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def _client(self, **kw):
        kw.setdefault("host", "127.0.0.1")
        kw.setdefault("port", self.server.port)
        kw.setdefault("user", EXPECTED_USER)
        kw.setdefault("password", EXPECTED_PASSWORD)
        kw.setdefault("ssl_context", self.ctx)
        kw.setdefault("timeout", 5)
        return RealImapClient(**kw)

    def _rec(self, idx=0):
        return self.server.connections[idx]

    # -- connect / auth ---------------------------------------------------

    def test_connect_login_examine(self):
        client = self._client()
        client.connect()
        rec = self._rec()
        self.assertIn("LOGIN", rec["commands"])
        self.assertIn("EXAMINE", rec["commands"])
        self.assertNotIn("SELECT", rec["commands"])
        self.assertTrue(rec["saw_expected_password"])
        client.close()
        self.assertIn("LOGOUT", self._rec()["commands"])

    def test_connect_auth_failure_raises(self):
        self.server.auth_fail = True
        client = self._client()
        with self.assertRaises((imaplib.IMAP4.error, OSError)):
            client.connect()
        # close() must be safe after a failed connect
        client.close()

    def test_connect_xoauth2_bearer_format(self):
        client = self._client(oauth2_token=EXPECTED_TOKEN)
        client.connect()
        rec = self._rec()
        self.assertIn("AUTHENTICATE", rec["commands"])
        self.assertNotIn("LOGIN", rec["commands"])
        self.assertEqual(rec["authenticate_mechanisms"], ["XOAUTH2"])
        self.assertTrue(rec["saw_expected_token"])
        client.close()

    def test_connect_xoauth2_wrong_token_fails(self):
        client = self._client(oauth2_token="wrong-token")
        with self.assertRaises((imaplib.IMAP4.error, OSError)):
            client.connect()

    def test_connect_timeout(self):
        self.server.delay_before_greeting = 2.0
        client = self._client(timeout=1)
        with self.assertRaises((TimeoutError, OSError, imaplib.IMAP4.error, imaplib.IMAP4.abort)):
            client.connect()
        client.close()  # safe after timeout

    def test_default_ssl_context_validates(self):
        # ssl_context=None must use create_default_context(): the
        # self-signed test cert is NOT trusted by system CAs, so the
        # handshake must fail. Proves verification is on by default.
        client = self._client(ssl_context=None)
        with self.assertRaises((ssl.SSLError, OSError, imaplib.IMAP4.abort)):
            client.connect()
        client.close()

    # -- status ------------------------------------------------------------

    def test_mailbox_status_parses(self):
        client = self._client()
        client.connect()
        self.assertEqual(client.mailbox_status(), ("7", 123))
        client.close()

    def test_mailbox_status_malformed_degrades(self):
        self.server.malformed_responses = {"STATUS"}
        client = self._client()
        client.connect()
        # Must not raise; degrade to ("", 0)
        self.assertEqual(client.mailbox_status(), ("", 0))
        client.close()

    def test_connect_malformed_login_raises_cleanly(self):
        self.server.malformed_responses = {"LOGIN"}
        client = self._client()
        with self.assertRaises((imaplib.IMAP4.error, OSError)):
            client.connect()

    # -- close -------------------------------------------------------------

    def test_close_idempotent(self):
        client = self._client()
        client.close()  # never connected
        client.connect()
        client.close()
        client.close()  # double close
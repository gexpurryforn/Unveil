"""Tests for UID-cursor sync primitives + the forward-only bootstrap suite.

Pins spec §5.7(1): the cursor stores the server's UIDNEXT ("the next UID
the server will assign"); searches are INCLUSIVE from the cursor; all
pre-existing mail is skipped; the first message arriving after connect
(UID == stored cursor) IS fetched. Bodies are fetched only on explicit
request and never over the size cap.
"""

import imaplib
import ssl
import tempfile

from django.test import TestCase

from core.mail.client import RealImapClient
from core.tests.imap_test_server import (
    FakeImapServer,
    MailboxFixture,
    generate_test_cert,
)

EXPECTED_USER = "tester@example.invalid"
EXPECTED_PASSWORD = "pw-marker"


def rfc822(subject="Broker reply", message_id="<m@broker.invalid>", body="Hello."):
    return (
        f"Subject: {subject}\r\n"
        f"From: privacy@broker.invalid\r\n"
        f"To: {EXPECTED_USER}\r\n"
        f"Message-ID: {message_id}\r\n"
        f"\r\n{body}\r\n"
    )


class ClientSyncTests(TestCase):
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
            cert_path=self.cert_path, key_path=self.key_path
        )
        self.server.auth_expected_user = EXPECTED_USER
        self.server.auth_expected_password = EXPECTED_PASSWORD
        self.server.start()

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def _client(self):
        return RealImapClient(
            "127.0.0.1",
            self.server.port,
            EXPECTED_USER,
            EXPECTED_PASSWORD,
            ssl_context=self.ctx,
            timeout=5,
        )

    def _rec(self):
        return self.server.connections[0]

    # 1. empty mailbox ------------------------------------------------------

    def test_bootstrap_empty_mailbox(self):
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=1, messages=[])
        client = self._client()
        client.connect()
        self.assertEqual(client.mailbox_status(), ("1", 1))
        self.assertEqual(client.fetch_since(1), [])
        client.close()

    # 2. existing messages skipped ------------------------------------------

    def test_bootstrap_existing_messages_skipped(self):
        msgs = [(i, rfc822(subject=f"old {i}")) for i in range(1, 6)]
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=6, messages=msgs)
        client = self._client()
        client.connect()
        _, uid_next = client.mailbox_status()
        self.assertEqual(uid_next, 6)
        self.assertEqual(client.fetch_since(uid_next), [])
        # No FETCH of any kind for existing UIDs; the search started at 6.
        self.assertEqual(self._rec()["uid_fetches"], [])
        self.assertIn("SEARCH UID 6:*", self._rec()["uid_searches"])
        client.close()

    # 3. first message after connect IS fetched (inclusive cursor) -----------

    def test_message_arriving_after_connect_is_fetched(self):
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=6, messages=[])
        client = self._client()
        client.connect()
        _, cursor = client.mailbox_status()
        self.assertEqual(cursor, 6)
        # New mail arrives with UID == stored cursor (UIDNEXT semantics).
        self.server.mailbox.messages.append((6, rfc822(subject="Fresh reply")))
        results = client.fetch_since(cursor)
        self.assertEqual(len(results), 1)
        uid, msg = results[0]
        self.assertEqual(uid, "6")
        self.assertEqual(msg["Subject"], "Fresh reply")
        # Headers only: no body fetch happened (spec §5.4 header-first).
        kinds = [k for (u, k) in self._rec()["uid_fetches"] if u == 6]
        self.assertEqual(kinds, ["headers"])
        client.close()

    # 4. UID gaps -------------------------------------------------------------

    def test_uid_gaps_never_backfilled(self):
        msgs = [
            (1, rfc822(subject="a")),
            (2, rfc822(subject="b")),
            (5, rfc822(subject="c")),
            (9, rfc822(subject="d")),
        ]
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=10, messages=msgs)
        client = self._client()
        client.connect()
        _, cursor = client.mailbox_status()
        self.assertEqual(cursor, 10)
        self.assertEqual(client.fetch_since(cursor), [])
        self.server.mailbox.messages.append((10, rfc822(subject="new")))
        results = client.fetch_since(cursor)
        self.assertEqual([uid for uid, _ in results], ["10"])
        fetched_uids = {u for (u, k) in self._rec()["uid_fetches"]}
        self.assertEqual(fetched_uids, {10})
        client.close()

    # 5. repeated polls, statelessness ----------------------------------------

    def test_repeated_poll_no_double_fetch(self):
        self.server.mailbox = MailboxFixture(
            uid_validity="1", uid_next=2, messages=[(1, rfc822())]
        )
        client = self._client()
        client.connect()
        _, cursor = client.mailbox_status()
        self.assertEqual(client.fetch_since(cursor), [])  # nothing new
        self.assertEqual(client.fetch_since(cursor), [])  # still nothing
        self.server.mailbox.messages.append((2, rfc822(subject="second")))
        results = client.fetch_since(cursor)
        self.assertEqual([uid for uid, _ in results], ["2"])
        # Client is stateless: with the cursor advanced past 2, nothing new.
        self.assertEqual(client.fetch_since(3), [])
        client.close()

    # 6. validity change reported ----------------------------------------------

    def test_validity_change_reported(self):
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=5, messages=[])
        client = self._client()
        client.connect()
        self.assertEqual(client.mailbox_status(), ("1", 5))
        self.server.mailbox.uid_validity = "2"
        self.assertEqual(client.mailbox_status(), ("2", 5))
        client.close()

    # 7. bounded retrieval -------------------------------------------------------

    def test_max_messages_bound(self):
        msgs = [(i, rfc822(subject=f"m{i}")) for i in range(1, 61)]
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=61, messages=msgs)
        client = self._client()
        client.connect()
        results = client.fetch_since(1, max_messages=50)
        self.assertEqual(len(results), 50)
        self.assertEqual([uid for uid, _ in results], [str(i) for i in range(1, 51)])
        client.close()

    # 8. size cap: over-limit bodies never cross the wire --------------------------

    def test_size_cap_skips_body_download(self):
        big = rfc822(subject="big", body="x" * (300 * 1024))
        small = rfc822(subject="small", body="y" * 1024)
        self.server.mailbox = MailboxFixture(
            uid_validity="1", uid_next=3, messages=[(1, big), (2, small)]
        )
        client = self._client()
        client.connect()
        self.assertIsNone(client.fetch_body("1", max_size_bytes=256 * 1024))
        payload = client.fetch_body("2", max_size_bytes=256 * 1024)
        self.assertIsNotNone(payload)
        self.assertIn(b"Subject: small", payload)
        fetches = self._rec()["uid_fetches"]
        self.assertIn((1, "size"), fetches)
        self.assertNotIn((1, "body"), fetches)  # over-limit body never downloaded
        self.assertIn((2, "body"), fetches)
        client.close()

    # 9. malformed degradation ----------------------------------------------------------------

    def test_malformed_uid_command_degrades(self):
        self.server.malformed_responses = {"UID"}
        self.server.mailbox = MailboxFixture(
            uid_validity="1", uid_next=2, messages=[(1, rfc822())]
        )
        client = self._client()
        client.connect()
        self.assertEqual(client.fetch_since(1), [])  # graceful, no raise
        client.close()

    def test_malformed_per_uid_fetch_skipped(self):
        msgs = [(1, rfc822(subject="bad")), (2, rfc822(subject="good"))]
        self.server.mailbox = MailboxFixture(uid_validity="1", uid_next=3, messages=msgs)
        self.server.malformed_uid_fetch = {1}
        client = self._client()
        client.connect()
        results = client.fetch_since(1)
        self.assertEqual([uid for uid, _ in results], ["2"])  # bad skipped, good returned
        with self.assertRaises(imaplib.IMAP4.error):
            client.fetch_body("1")  # explicit failure for the job layer to classify
        client.close()
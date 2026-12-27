"""Tests for the FakeImap test double (M5)."""

from django.test import TestCase

from core.mail.client import FakeImap


RFC822_1 = """Subject: Opt-out confirmed
From: privacy@spokeo.invalid

Your data has been removed.
"""

RFC822_2 = """Subject: Verify your identity
From: support@broker.invalid

Please verify your identity.
"""


class FakeImapTests(TestCase):
    def test_fetch_unseen_returns_parsed_messages(self):
        imap = FakeImap([RFC822_1, RFC822_2])
        messages = imap.fetch_unseen()
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0][1]["Subject"], "Opt-out confirmed")
        self.assertEqual(messages[1][1]["Subject"], "Verify your identity")

    def test_mark_seen_prevents_refetch(self):
        imap = FakeImap([RFC822_1])
        first = imap.fetch_unseen()
        self.assertEqual(len(first), 1)
        imap.mark_seen(first[0][0])
        second = imap.fetch_unseen()
        self.assertEqual(len(second), 0)

    def test_oversized_message_skipped(self):
        big = "Subject: Big\n\n" + "x" * (300 * 1024)
        imap = FakeImap([big])
        messages = imap.fetch_unseen(max_size_bytes=256 * 1024)
        self.assertEqual(len(messages), 0)

    def test_max_messages_limit(self):
        imap = FakeImap([RFC822_1, RFC822_2, RFC822_1])
        messages = imap.fetch_unseen(max_messages=2)
        self.assertEqual(len(messages), 2)

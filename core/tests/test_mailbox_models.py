"""Tests for MailboxConnection and the M8 InboundMessage additions.

Synthetic data only; no real mailboxes or credentials.
"""

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase

from core.crypto import VaultError
from core.models import InboundMessage, MailboxConnection


def make_user(name):
    return User.objects.create_user(name, password="x")


class MailboxConnectionModelTests(TestCase):
    def setUp(self):
        self.user = make_user("mailboxer")

    def _conn(self, **kw):
        kw.setdefault("provider", MailboxConnection.Provider.GMAIL)
        kw.setdefault("email_address", "synthetic@gmail.invalid")
        kw.setdefault(
            "auth_method", MailboxConnection.AuthMethod.APP_PASSWORD
        )
        return MailboxConnection.objects.create(user=self.user, **kw)

    def test_defaults(self):
        conn = self._conn()
        self.assertEqual(conn.status, MailboxConnection.Status.ACTIVE)
        self.assertEqual(conn.last_uid, 0)
        self.assertEqual(conn.last_sync_status, MailboxConnection.SyncStatus.NEVER)
        self.assertEqual(conn.last_error, "")
        self.assertEqual(conn.consecutive_auth_failures, 0)
        self.assertEqual(conn.secret, "")
        self.assertIsNone(conn.last_sync_at)

    def test_secret_round_trip_and_not_plaintext(self):
        conn = self._conn()
        conn.set_secret("app-password-marker-123")
        conn.save(update_fields=["secret"])
        conn.refresh_from_db()
        self.assertNotIn("app-password-marker-123", conn.secret)
        self.assertTrue(conn.secret.startswith("v1:"))
        self.assertEqual(conn.get_secret(), "app-password-marker-123")

    def test_secret_aad_binds_owner(self):
        conn = self._conn()
        conn.set_secret("marker")
        conn.save(update_fields=["secret"])
        # Transplant to another user's row: AAD mismatch must fail closed.
        conn.user_id = make_user("other").pk
        with self.assertRaises(VaultError):
            conn.get_secret()

    def test_secret_aad_binds_connection_pk(self):
        conn = self._conn()
        conn.set_secret("marker")
        conn.save(update_fields=["secret"])
        conn.pk = conn.pk + 1000
        with self.assertRaises(VaultError):
            conn.get_secret()

    def test_set_secret_requires_owner_and_pk(self):
        conn = MailboxConnection(
            provider=MailboxConnection.Provider.GENERIC,
            email_address="synthetic@mail.invalid",
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
        )
        with self.assertRaises(VaultError):
            conn.set_secret("marker")

    def test_unique_per_user_email(self):
        self._conn()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._conn()

    def test_user_deletion_cascades(self):
        conn = self._conn()
        conn.set_secret("marker")
        pk = conn.pk
        self.user.delete()
        self.assertFalse(MailboxConnection.objects.filter(pk=pk).exists())

    def test_is_oauth2(self):
        self.assertFalse(self._conn().is_oauth2())
        oauth = MailboxConnection(
            user=self.user,
            provider=MailboxConnection.Provider.OUTLOOK,
            email_address="synthetic@outlook.invalid",
            auth_method=MailboxConnection.AuthMethod.OAUTH2,
        )
        self.assertTrue(oauth.is_oauth2())


class InboundMessageM8FieldsTests(TestCase):
    def setUp(self):
        self.user = make_user("inboxer")
        self.conn = MailboxConnection.objects.create(
            user=self.user,
            provider=MailboxConnection.Provider.GENERIC,
            email_address="synthetic@mail.invalid",
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
        )

    def test_medium_confidence_is_a_choice(self):
        choices = dict(
            InboundMessage._meta.get_field("confidence").choices
        )
        self.assertIn("medium", choices)
        self.assertIn("high", choices)
        self.assertIn("low", choices)

    def test_provenance_fields(self):
        msg = InboundMessage.objects.create(
            classification="processing",
            confidence="high",
            snippet="received",
            message_id="<abc@mail.invalid>",
            mailbox_connection=self.conn,
            source_uid="42",
            uid_validity="1",
        )
        msg.refresh_from_db()
        self.assertEqual(msg.mailbox_connection_id, self.conn.pk)
        self.assertEqual(msg.source_uid, "42")
        self.assertEqual(msg.uid_validity, "1")

    def test_inbound_outlives_connection_deletion(self):
        msg = InboundMessage.objects.create(
            classification="processing",
            confidence="high",
            snippet="received",
            mailbox_connection=self.conn,
        )
        pk = msg.pk
        self.conn.delete()
        msg.refresh_from_db()
        self.assertIsNone(msg.mailbox_connection_id)
        self.assertTrue(InboundMessage.objects.filter(pk=pk).exists())
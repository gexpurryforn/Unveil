"""Session- and deletion-lifecycle security tests (M9, whole-system review).

Pins the session-invalidation properties the integrated app relies on:

- Password change keeps the CURRENT session valid and kills the user's
  other sessions. Django 5.2 enforces this itself (stock
  ``PasswordChangeView.form_valid`` calls ``update_session_auth_hash``;
  ``get_user`` verifies the password-derived session auth hash on every
  request and flushes mismatched sessions). The recon's "stolen session
  survives password change" finding was a false positive on the installed
  Django — these tests pin the real property against regressions and
  future upgrades (M9 finding A-1, ledgered ruling).
- Password-reset confirm kills the user's other sessions (same mechanism).
- Account deletion ACTIVELY removes every session row of the user — no
  residual session data referencing a deleted user may survive (M9
  finding V-8) — and must not touch anonymous sessions.
"""

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.models import Session
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.models import (
    Broker,
    IdentityProfile,
    InboundMessage,
    Jurisdiction,
    MailboxConnection,
    RemovalRequest,
)

LOGIN_URL = "/accounts/login/"


class SessionInvalidationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "sess-user", password="old-pass-123"
        )

    def _second_logged_in_client(self):
        client = self.client_class()
        client.force_login(self.user)
        return client

    def test_password_change_keeps_current_session(self):
        # Pin: the user who just changed their password stays logged in.
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("password_change"),
            {
                "old_password": "old-pass-123",
                "new_password1": "new-pass-456",
                "new_password2": "new-pass-456",
            },
        )
        self.assertIn(resp.status_code, (200, 302))
        self.assertEqual(
            self.client.get(reverse("dashboard")).status_code, 200
        )

    def test_password_change_invalidates_other_sessions(self):
        # Pin: a session stolen BEFORE the password change is dead on the
        # next request (Django's per-request auth-hash verification).
        self.client.force_login(self.user)
        other = self._second_logged_in_client()
        self.assertEqual(other.get(reverse("dashboard")).status_code, 200)
        self.client.post(
            reverse("password_change"),
            {
                "old_password": "old-pass-123",
                "new_password1": "new-pass-456",
                "new_password2": "new-pass-456",
            },
        )
        resp = other.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith(LOGIN_URL))

    def test_password_reset_confirm_invalidates_other_sessions(self):
        # Pin: completing a reset kills the user's other sessions.
        other = self._second_logged_in_client()
        self.assertEqual(other.get(reverse("dashboard")).status_code, 200)

        anon = self.client_class()
        uidb64 = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        resp = anon.get(
            reverse(
                "password_reset_confirm",
                kwargs={"uidb64": uidb64, "token": token},
            )
        )
        # Token URL redirects to the token-less set-password URL.
        self.assertEqual(resp.status_code, 302)
        set_url = resp["Location"]
        resp = anon.post(
            set_url,
            {
                "new_password1": "reset-pass-789",
                "new_password2": "reset-pass-789",
            },
        )
        self.assertIn(resp.status_code, (200, 302))

        resp = other.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith(LOGIN_URL))


class AccountDeletionSessionCleanupTests(TestCase):
    """M9 V-8: account deletion must not leave residual session rows."""

    def setUp(self):
        self.user = User.objects.create_user(
            "del-user", password="del-pass-123"
        )

    def test_account_deletion_removes_all_user_session_rows(self):
        other = self.client_class()
        other.force_login(self.user)
        self.client.force_login(self.user)
        # Two authenticated sessions exist.
        self.assertEqual(Session.objects.count(), 2)
        resp = self.client.post(
            reverse("account-delete"), {"password": "del-pass-123"}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        # Every session row of the user is actively removed — no residual
        # data referencing the deleted user survives account deletion.
        self.assertEqual(Session.objects.count(), 0)

    def test_deletion_cleanup_leaves_anonymous_sessions_alone(self):
        # An anonymous browsing session must survive the user's deletion
        # (the cleanup is user-scoped, not a table wipe). The reset-confirm
        # GET provably writes the session (INTERNAL_RESET_SESSION_TOKEN).
        anon = self.client_class()
        uidb64 = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        anon.get(
            reverse(
                "password_reset_confirm",
                kwargs={"uidb64": uidb64, "token": token},
            )
        )
        self.client.force_login(self.user)
        self.assertEqual(Session.objects.count(), 2)
        self.client.post(
            reverse("account-delete"), {"password": "del-pass-123"}
        )
        remaining = list(Session.objects.values_list("session_key", flat=True))
        self.assertEqual(len(remaining), 1)
        anon_key = anon.session.session_key
        self.assertIn(anon_key, remaining)


class AccountDeletionInboundCleanupTests(TestCase):
    """M9 V-4: account deletion must not orphan InboundMessage rows.

    Both InboundMessage FKs are SET_NULL, so the user cascade would
    leave classification + redacted-snippet rows behind forever (they
    can carry PII beyond the email/phone redaction). Deletion removes
    the user's messages explicitly — and only the user's: other users'
    messages and legacy operator-path messages (both FKs NULL) survive.
    """

    def setUp(self):
        self.user = User.objects.create_user(
            "orphan-user", password="orphan-pass-123"
        )
        self.other = User.objects.create_user(
            "orphan-other", password="other-pass-123"
        )
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.broker = Broker.objects.create(
            slug="orphan-broker",
            name="Orphan Broker",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "privacy@orphan.invalid",
                    "basis": "sourced",
                }
            ],
        )
        self.jurisdiction = Jurisdiction.objects.create(
            code="OR",
            name="Orphanland",
            law_name="Orphan Data Law",
            deadline_days=30,
            deadline_unit="calendar",
        )
        self.conn = MailboxConnection.objects.create(
            user=self.user,
            provider=MailboxConnection.Provider.GENERIC,
            email_address="orphan@example.invalid",
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
        )
        self.req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            channel="email",
            state="APPROVED",
        )
        self.req.approved_at = timezone.now()
        self.req.approved_by = self.user
        self.req.save()
        # User's messages: one via connection, one via removal request.
        InboundMessage.objects.create(
            mailbox_connection=self.conn,
            classification="processing",
            confidence="high",
            snippet="user-one-conn-snippet",
        )
        InboundMessage.objects.create(
            removal_request=self.req,
            classification="auto_ack",
            confidence="medium",
            snippet="user-one-req-snippet",
        )
        # Another user's message: must survive.
        other_conn = MailboxConnection.objects.create(
            user=self.other,
            provider=MailboxConnection.Provider.GENERIC,
            email_address="other@example.invalid",
            auth_method=MailboxConnection.AuthMethod.APP_PASSWORD,
        )
        InboundMessage.objects.create(
            mailbox_connection=other_conn,
            classification="processing",
            confidence="high",
            snippet="user-two-snippet",
        )
        # Legacy operator-path message (both FKs NULL): must survive.
        InboundMessage.objects.create(
            classification="ambiguous",
            confidence="low",
            snippet="legacy-operator-snippet",
        )
        self.client.force_login(self.user)

    def test_account_deletion_removes_user_inbound_messages(self):
        resp = self.client.post(
            reverse("account-delete"), {"password": "orphan-pass-123"}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        remaining = set(
            InboundMessage.objects.values_list("snippet", flat=True)
        )
        # The deleted user's messages are gone — no orphans.
        self.assertNotIn("user-one-conn-snippet", remaining)
        self.assertNotIn("user-one-req-snippet", remaining)
        # Other users' and legacy operator messages survive.
        self.assertEqual(
            remaining, {"user-two-snippet", "legacy-operator-snippet"}
        )
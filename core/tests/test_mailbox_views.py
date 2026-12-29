"""Tests for the mailbox connection views (M8, spec §10).

Synthetic only: trial logins go through the _trial_client seam; provider
revocation through a patched revoke_google. No real mailbox, provider, or
network is ever contacted.
"""

import imaplib
import json
import os
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.mailbox_views import TRIAL_LOGIN_TIMEOUT
from core.models import MailboxConnection, ScheduledJob

CONNECT_URL = "/mailbox/connect/"
APP_PASSWORD = "secret-app-pw-123"


class MailboxViewTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("mbx-user", password="x")
        self.other = User.objects.create_user("mbx-other", password="x")

    def login(self):
        self.client.force_login(self.user)

    def make_connection(self, user=None, **kw):
        user = user or self.user
        kw.setdefault("provider", MailboxConnection.Provider.GENERIC)
        kw.setdefault("email_address", "someone@mail.invalid")
        kw.setdefault(
            "auth_method", MailboxConnection.AuthMethod.APP_PASSWORD
        )
        return MailboxConnection.objects.create(user=user, **kw)


class MailboxPageTests(MailboxViewTestCase):
    def test_page_requires_login(self):
        response = self.client.get(reverse("mailbox"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_page_renders_design_system_and_permission_copy(self):
        self.login()
        response = self.client.get(reverse("mailbox"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        # Frozen M4e design-system classes only.
        self.assertIn('class="card', body)
        self.assertIn("btn btn-primary", body)
        self.assertIn("text-muted", body)
        # Permission explanation: forward-only promise + header/body split
        # + redaction + no-flag-mutation.
        self.assertIn("only new mail", body)
        self.assertIn("body only", body)
        self.assertIn("redacted snippet", body)
        self.assertIn("never changes mail flags", body)
        # Provider-side revocation distinction (spec §4.6).
        self.assertIn("account.live.com/consent/Manage", body)

    def test_page_lists_connections_with_status_and_last_sync(self):
        self.login()
        conn = self.make_connection(
            status=MailboxConnection.Status.UNVERIFIED,
            last_error="could not verify at connect time; first poll will retry",
        )
        response = self.client.get(reverse("mailbox"))
        self.assertContains(response, conn.email_address)
        self.assertContains(response, "first poll will retry")

    def test_settings_links_to_mailbox(self):
        self.login()
        response = self.client.get(reverse("settings"))
        self.assertContains(response, reverse("mailbox"))


class ConnectAppPasswordTests(MailboxViewTestCase):
    def _post(self, **overrides):
        data = {
            "provider": "generic",
            "email": "someone@mail.invalid",
            "app_password": APP_PASSWORD,
            "imap_host": "mail.example.invalid",
            "imap_port": "993",
        }
        data.update(overrides)
        return self.client.post(reverse("mailbox-connect"), data)

    def _mock_trial(self, connect_side_effect=None, status=("9", 123)):
        patcher = mock.patch("core.mailbox_views._trial_client")
        fake = patcher.start()
        self.addCleanup(patcher.stop)
        client = mock.Mock()
        client.connect.side_effect = connect_side_effect
        client.mailbox_status.return_value = status
        fake.return_value = client
        return fake, client

    def test_connect_app_password_success(self):
        self.login()
        fake, client = self._mock_trial()
        response = self._post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mailbox"))

        conn = MailboxConnection.objects.get(user=self.user)
        self.assertEqual(conn.provider, MailboxConnection.Provider.GENERIC)
        self.assertEqual(conn.email_address, "someone@mail.invalid")
        self.assertEqual(conn.auth_method, MailboxConnection.AuthMethod.APP_PASSWORD)
        self.assertEqual(conn.status, MailboxConnection.Status.ACTIVE)
        self.assertEqual(conn.imap_host, "mail.example.invalid")
        self.assertEqual(conn.imap_port, 993)
        self.assertEqual(conn.uid_validity, "9")
        self.assertEqual(conn.last_uid, 123)
        # Credential encrypted at rest; plaintext never in the field.
        self.assertNotIn(APP_PASSWORD, conn.secret)
        self.assertEqual(conn.get_secret(), APP_PASSWORD)
        # First poll enqueued (guarded, owner = the user).
        job = ScheduledJob.objects.get(job_type="email_poll", owner=self.user)
        self.assertEqual(job.payload["connection_id"], conn.pk)
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        # Bounded trial-login timeout; client closed.
        args = fake.call_args[0]
        self.assertEqual(args[-1], TRIAL_LOGIN_TIMEOUT)
        client.close.assert_called_once()

    def test_connect_auth_failure_inline_error_no_row(self):
        self.login()
        self._mock_trial(connect_side_effect=imaplib.IMAP4.error("[PRIVACY] login failed"))
        response = self._post(app_password="wrong-pw")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Authentication failed")
        self.assertEqual(MailboxConnection.objects.count(), 0)
        self.assertEqual(ScheduledJob.objects.filter(job_type="email_poll").count(), 0)

    def test_connect_timeout_saves_unverified(self):
        self.login()
        self._mock_trial(connect_side_effect=TimeoutError())
        response = self._post()
        self.assertEqual(response.status_code, 302)
        conn = MailboxConnection.objects.get(user=self.user)
        self.assertEqual(conn.status, MailboxConnection.Status.UNVERIFIED)
        self.assertEqual(conn.uid_validity, "")
        self.assertEqual(conn.last_uid, 0)
        self.assertIn("first poll will retry", conn.last_error)
        # First poll still enqueued: it retries verification.
        job = ScheduledJob.objects.get(job_type="email_poll", owner=self.user)
        self.assertEqual(job.payload["connection_id"], conn.pk)
        # The page surfaces the unverified wording.
        page = self.client.get(reverse("mailbox"))
        self.assertContains(page, "first poll will retry")

    def test_connect_unreadable_status_saves_unverified(self):
        self.login()
        # Connects fine but STATUS is unreadable -> ("", 0): no guessing.
        self._mock_trial(status=("", 0))
        response = self._post()
        self.assertEqual(response.status_code, 302)
        conn = MailboxConnection.objects.get(user=self.user)
        self.assertEqual(conn.status, MailboxConnection.Status.UNVERIFIED)
        self.assertEqual(conn.last_uid, 0)

    def test_connect_generic_requires_host(self):
        self.login()
        response = self._post(imap_host="")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "hostname")
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_connect_gmail_uses_provider_host(self):
        self.login()
        fake, _client = self._mock_trial()
        response = self._post(
            provider="gmail", email="someone@gmail.invalid",
            imap_host="", imap_port="",
        )
        self.assertEqual(response.status_code, 302)
        conn = MailboxConnection.objects.get(user=self.user)
        self.assertEqual(conn.provider, MailboxConnection.Provider.GMAIL)
        # Trial client got the provider's host/port, not user input.
        args = fake.call_args[0]
        self.assertEqual(args[1], "imap.gmail.com")
        self.assertEqual(args[2], 993)

    def test_connect_duplicate_email_rejected(self):
        self.login()
        self.make_connection(email_address="someone@mail.invalid")
        response = self._post()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already connected")
        self.assertEqual(MailboxConnection.objects.count(), 1)

    def test_connect_invalid_email_rejected(self):
        self.login()
        response = self._post(email="not-an-email")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_connect_missing_app_password_rejected(self):
        self.login()
        response = self._post(app_password="")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MailboxConnection.objects.count(), 0)

    def test_connect_rate_limited(self):
        self.login()
        self._mock_trial()
        with mock.patch.dict(
            os.environ, {"UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR": "2"}
        ):
            # Distinct emails: the duplicate-email rule would otherwise
            # mask the rate limit on the second POST.
            self.assertEqual(self._post(email="a@mail.invalid").status_code, 302)
            self.assertEqual(self._post(email="b@mail.invalid").status_code, 302)
            response = self._post(email="c@mail.invalid")
        self.assertEqual(response.status_code, 429)

    def test_connect_csrf_protected(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        response = strict.post(
            reverse("mailbox-connect"),
            {
                "provider": "generic",
                "email": "someone@mail.invalid",
                "app_password": APP_PASSWORD,
                "imap_host": "mail.example.invalid",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(MailboxConnection.objects.count(), 0)


class DisconnectTests(MailboxViewTestCase):
    def test_disconnect_cancels_queued_jobs_and_deletes(self):
        from django.utils import timezone

        self.login()
        conn = self.make_connection()
        job = ScheduledJob.objects.create(
            job_type="email_poll",
            payload={"connection_id": conn.pk},
            dedupe_key="queued-1",
            run_at=timezone.now(),
            owner=self.user,
            status=ScheduledJob.Status.PENDING,
        )
        response = self.client.post(
            reverse("mailbox-disconnect", args=[conn.pk]), {"confirm": "yes"}
        )
        self.assertEqual(response.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.CANCELLED)
        self.assertFalse(MailboxConnection.objects.filter(pk=conn.pk).exists())

    def test_disconnect_requires_confirm(self):
        self.login()
        conn = self.make_connection()
        response = self.client.post(reverse("mailbox-disconnect", args=[conn.pk]), {})
        self.assertEqual(response.status_code, 302)  # bounced back, no deletion
        self.assertTrue(MailboxConnection.objects.filter(pk=conn.pk).exists())

    def test_disconnect_requires_ownership(self):
        conn = self.make_connection(user=self.user)
        self.client.force_login(self.other)
        response = self.client.post(
            reverse("mailbox-disconnect", args=[conn.pk]), {"confirm": "yes"}
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(MailboxConnection.objects.filter(pk=conn.pk).exists())

    def _oauth_connection(self, provider):
        conn = MailboxConnection.objects.create(
            user=self.user,
            provider=provider,
            email_address="someone@provider.invalid",
            auth_method=MailboxConnection.AuthMethod.OAUTH2,
        )
        conn.set_secret(
            json.dumps(
                {
                    "access_token": "access-tok",
                    "refresh_token": "refresh-tok",
                    "expires_at": "2099-01-01T00:00:00+00:00",
                    "scope": "s",
                }
            )
        )
        conn.save(update_fields=["secret"])
        return conn

    def test_disconnect_google_calls_revoke_best_effort(self):
        self.login()
        conn = self._oauth_connection(MailboxConnection.Provider.GMAIL)
        pk = conn.pk
        with mock.patch("core.mail.oauth.revoke_google", return_value=True) as rev:
            response = self.client.post(
                reverse("mailbox-disconnect", args=[pk]), {"confirm": "yes"}
            )
        self.assertEqual(response.status_code, 302)
        rev.assert_called_once()
        # The stored refresh token is what gets revoked.
        self.assertEqual(rev.call_args[0][0], "refresh-tok")
        self.assertFalse(MailboxConnection.objects.filter(pk=pk).exists())

    def test_disconnect_google_revoke_failure_still_deletes(self):
        self.login()
        conn = self._oauth_connection(MailboxConnection.Provider.GMAIL)
        pk = conn.pk
        with mock.patch("core.mail.oauth.revoke_google", return_value=False):
            response = self.client.post(
                reverse("mailbox-disconnect", args=[pk]), {"confirm": "yes"}
            )
        self.assertEqual(response.status_code, 302)
        # Local deletion is the guarantee; provider-side failure changes
        # nothing about it.
        self.assertFalse(MailboxConnection.objects.filter(pk=pk).exists())

    def test_disconnect_microsoft_makes_no_revocation_call(self):
        self.login()
        conn = self._oauth_connection(MailboxConnection.Provider.OUTLOOK)
        pk = conn.pk
        with mock.patch("core.mail.oauth.revoke_google") as rev:
            response = self.client.post(
                reverse("mailbox-disconnect", args=[pk]), {"confirm": "yes"}
            )
        self.assertEqual(response.status_code, 302)
        rev.assert_not_called()  # Microsoft exposes no app-callable revocation
        self.assertFalse(MailboxConnection.objects.filter(pk=pk).exists())

    def test_disconnect_app_password_no_revocation(self):
        self.login()
        conn = self.make_connection()
        pk = conn.pk
        with mock.patch("core.mail.oauth.revoke_google") as rev:
            self.client.post(
                reverse("mailbox-disconnect", args=[pk]), {"confirm": "yes"}
            )
        rev.assert_not_called()
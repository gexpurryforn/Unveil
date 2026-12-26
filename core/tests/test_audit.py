from django.contrib.auth.models import User
from django.test import TestCase

from core.audit import record_event, redact
from core.models import AuditEvent


class RedactTests(TestCase):
    def test_redactor_strips_sensitive_keys_and_keeps_safe_ones(self):
        cleaned = redact(
            {
                "status": "sent",
                "smtp_password": "should-never-be-logged",
                "Email_Body": "also-never",
                "nested": {"auth_token": "nope", "broker_slug": "example"},
            }
        )
        self.assertEqual(cleaned["status"], "sent")
        self.assertNotIn("smtp_password", cleaned)
        self.assertNotIn("Email_Body", cleaned)
        # Allowlist redactor: unknown container keys are dropped entirely.
        self.assertNotIn("nested", cleaned)
        self.assertNotIn("should-never-be-logged", str(cleaned))


class RecordEventTests(TestCase):
    def test_record_event_stores_only_redacted_metadata(self):
        user = User.objects.create_user("auditor", password="x")
        event = record_event(
            user,
            "request.sent",
            "RemovalRequest",
            "42",
            {"broker_slug": "example", "payload": {"legal_name": "Synthetic"}},
        )
        stored = AuditEvent.objects.get(pk=event.pk)
        self.assertEqual(stored.action, "request.sent")
        self.assertEqual(stored.metadata, {"broker_slug": "example"})


class AllowlistRedactorTests(TestCase):
    def test_obvious_identifiers_are_stripped(self):
        cleaned = redact(
            {
                "status": "ok",
                "email": "a@b.org",
                "api_key": "secret-key",
                "legal_name": "Synthetic Person",
                "address": "1 Example Street",
                "phone": "+1-555-0100",
                "dob": "1990-01-01",
                "notes": "call a@b.org",
            }
        )
        self.assertEqual(cleaned, {"status": "ok"})

    def test_nested_containers_do_not_leak(self):
        cleaned = redact(
            {
                "status": "ok",
                "detail": [[{"email": "leak@example.org"}], {"state": "sent"}],
            }
        )
        self.assertNotIn("leak@example.org", str(cleaned))

    def test_record_event_sanitizes_action_and_target(self):
        user = User.objects.create_user("sanitizer", password="x")
        event = record_event(
            user,
            "auth.login evil@example.org",
            "User; DROP TABLE",
            "42",
            {"status": "ok"},
        )
        self.assertEqual(event.action, "unknown.action")
        self.assertEqual(event.target_type, "")

    def test_login_emits_audit_event(self):
        User.objects.create_user("login-user", password="Xq7!vortex-42-banana")
        response = self.client.post(
            "/accounts/login/",
            {"username": "login-user", "password": "Xq7!vortex-42-banana"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            AuditEvent.objects.filter(action="auth.login").exists()
        )


class AuditValueScrubTests(TestCase):
    def test_email_like_values_are_scrubbed(self):
        user = User.objects.create_user("scrub-user", password="x")
        event = record_event(
            user,
            "probe.event",
            "User",
            user.pk,
            {"status": "contact jane@example.org now"},
        )
        self.assertNotIn("@", str(event.metadata["status"]))

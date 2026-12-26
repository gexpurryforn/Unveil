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
        self.assertEqual(cleaned["nested"], {"broker_slug": "example"})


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

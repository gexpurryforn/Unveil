"""Tests for the email classifier (M5, extended M8)."""

import re
from email.message import EmailMessage
from django.test import TestCase

from core.mail.classify import classify


def _make_message(subject, body=""):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg.set_content(body)
    return msg


class ClassifyTests(TestCase):
    def test_delivery_failure_permanent(self):
        msg = _make_message("Delivery Status Notification (Failure)", "")
        msg["Status"] = "5.0.0"
        c, conf, snip = classify(msg)
        self.assertEqual(c, "delivery_failure")
        self.assertEqual(conf, "high")

    def test_delivery_failure_transient(self):
        msg = _make_message("Delivery delayed", "")
        msg["Status"] = "4.4.7"
        c, conf, _ = classify(msg)
        self.assertEqual(c, "delivery_failure")
        self.assertEqual(conf, "high")

    def test_auto_ack(self):
        msg = _make_message("Out of office reply", "I am away.")
        msg["Auto-Submitted"] = "auto-replied"
        c, conf, _ = classify(msg)
        self.assertEqual(c, "auto_ack")
        self.assertEqual(conf, "high")

    def test_identity_verification_required(self):
        msg = _make_message("Verify your identity", "Please verify who you are.")
        c, conf, _ = classify(msg)
        self.assertEqual(c, "identity_verification_required")
        self.assertEqual(conf, "high")

    def test_info_requested(self):
        msg = _make_message("We need more information", "Please provide your address.")
        c, conf, _ = classify(msg)
        self.assertEqual(c, "info_requested")
        self.assertEqual(conf, "high")

    def test_rejected(self):
        msg = _make_message("Request rejected", "We cannot process this.")
        c, conf, _ = classify(msg)
        self.assertEqual(c, "rejected")
        self.assertEqual(conf, "high")

    def test_processing(self):
        msg = _make_message("Your request is being processed", "")
        c, conf, _ = classify(msg)
        self.assertEqual(c, "processing")
        self.assertEqual(conf, "medium")

    def test_removal_confirmed_broker_claim(self):
        msg = _make_message("Opt-out confirmed", "Your data has been removed.")
        c, conf, _ = classify(msg)
        self.assertEqual(c, "removal_confirmed")
        self.assertEqual(conf, "medium")

    def test_ambiguous_unknown(self):
        msg = _make_message("Hello", "Just checking in.")
        c, conf, _ = classify(msg)
        self.assertEqual(c, "ambiguous")
        self.assertEqual(conf, "low")

    def test_none_message(self):
        c, conf, snip = classify(None)
        self.assertEqual(c, "ambiguous")
        self.assertEqual(conf, "low")
        self.assertEqual(snip, "")

    def test_snippet_redacts_emails(self):
        msg = _make_message("Removed", "Contact user@example.invalid for details.")
        c, conf, snip = classify(msg)
        self.assertEqual(c, "removal_confirmed")
        self.assertNotIn("user@example.invalid", snip)
        self.assertIn("[redacted]", snip)

    def test_snippet_truncated(self):
        msg = _make_message("Hello", "x" * 1000)
        c, conf, snip = classify(msg)
        self.assertEqual(len(snip), 500)

    # --- M8: phone-like redaction (spec §9 "Snippet redaction") ---

    def test_snippet_redacts_phone_like_sequences(self):
        cases = [
            "Please call +1 (555) 123-4567 tomorrow.",
            "Reach me at 555.123.4567 anytime.",
            "Dial 5551234567 now.",
        ]
        for body in cases:
            msg = _make_message("Hello", body)
            _, _, snip = classify(msg)
            self.assertIn("[redacted]", snip, body)
            self.assertNotIn("4567", snip, body)
            self.assertIsNone(re.search(r"\d{7,}", snip), body)

    def test_snippet_keeps_short_numbers(self):
        for body in ("Your order 12345 shipped.", "2FA code 4321 expires."):
            msg = _make_message("Hello", body)
            _, _, snip = classify(msg)
            self.assertIn("12345" if "order" in body else "4321", snip)
            self.assertNotIn("[redacted]", snip)

    def test_snippet_redacts_email_and_phone_together(self):
        msg = _make_message(
            "Hello",
            "Email user@example.invalid or call 5551234567 for details.",
        )
        _, _, snip = classify(msg)
        self.assertNotIn("user@example.invalid", snip)
        self.assertNotIn("5551234567", snip)
        self.assertEqual(snip.count("[redacted]"), 2)

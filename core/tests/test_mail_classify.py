"""Tests for the email classifier (M5)."""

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

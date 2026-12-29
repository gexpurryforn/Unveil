"""Tests for the read-only Inbound responses section (M8, spec §5.7 ruling 2).

The section renders classification, confidence, received time, and the
redacted snippet of owner-scoped InboundMessage rows on the removal-request
detail page. It is strictly read-only: no forms, no buttons, and no
user-driven state transitions from inbound mail.
"""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import (
    Broker,
    IdentityProfile,
    InboundMessage,
    Jurisdiction,
    RemovalRequest,
)


class InboundResponsesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("viewer", password="x")
        self.other = User.objects.create_user("outsider", password="x")
        self.jurisdiction = Jurisdiction.objects.create(
            code="US", name="United States", law_name="CCPA", deadline_days=45
        )
        self.broker = Broker.objects.create(
            slug="inb-broker", name="Inbound Broker (fictional)"
        )
        self.profile = IdentityProfile.objects.create(owner=self.user, label="Mine")
        self.other_profile = IdentityProfile.objects.create(
            owner=self.other, label="Theirs"
        )
        self.req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="SENT",
        )
        self.other_req = RemovalRequest.objects.create(
            profile=self.other_profile,
            broker=self.broker,
            jurisdiction=self.jurisdiction,
            state="SENT",
        )

    def _msg(self, request, **kw):
        kw.setdefault("classification", "auto_ack")
        kw.setdefault("confidence", "high")
        kw.setdefault("snippet", "Acknowledgement received.")
        return InboundMessage.objects.create(removal_request=request, **kw)

    def test_requires_login(self):
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        self.assertEqual(response.status_code, 302)

    def test_section_renders_classification_confidence_and_snippet(self):
        msg = self._msg(self.req, message_id="<a@b.invalid>")
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Inbound responses", body)
        # Classification human label, confidence word, redacted snippet.
        self.assertIn(msg.get_classification_display(), body)
        self.assertIn("confidence: high", body)
        self.assertIn("Acknowledgement received.", body)
        # Received timestamp rendered.
        self.assertIn(msg.received_at.strftime("%d, %Y"), body)

    def test_medium_confidence_word_rendered(self):
        self._msg(self.req, classification="processing", confidence="medium")
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        self.assertContains(response, "confidence: medium")

    def test_redacted_snippet_rendered_as_stored(self):
        self._msg(self.req, snippet="Contact [redacted] for details.")
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        self.assertContains(response, "Contact [redacted] for details.")

    def test_empty_state(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        self.assertContains(response, "No inbound responses recorded.")

    def test_section_is_read_only(self):
        # The inbound section itself must contain no controls. (Page-level
        # chrome like the logout form in the nav is out of scope; the SENT
        # state renders no approve/confirm controls in the content area.)
        import re

        self._msg(self.req)
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        body = response.content.decode()
        match = re.search(
            r"Inbound responses</h3>(.*?)<div class=\"mt-5\">", body, re.DOTALL
        )
        self.assertIsNotNone(match, "inbound section not found")
        section = match.group(1)
        self.assertNotIn("<form", section)
        self.assertNotIn("<button", section)
        self.assertNotIn("<a ", section)
        # A SENT request renders no state-action controls either.
        self.assertNotIn("Approve removal request", body)

    def test_other_users_messages_never_appear(self):
        mine = self._msg(self.req, snippet="My broker reply.")
        theirs = self._msg(self.other_req, snippet="Their private reply.")
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        body = response.content.decode()
        self.assertIn("My broker reply.", body)
        self.assertNotIn("Their private reply.", body)
        # And the other user's request stays 404 for me (existing isolation).
        response = self.client.get(
            reverse("removal-request-detail", args=[self.other_req.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_capped_at_twenty_rows(self):
        for i in range(25):
            self._msg(self.req, snippet=f"Reply number {i}.")
        self.client.force_login(self.user)
        response = self.client.get(reverse("removal-request-detail", args=[self.req.pk]))
        self.assertEqual(len(response.context["inbound_messages"]), 20)
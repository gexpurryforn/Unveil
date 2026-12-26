"""Deletion-letter builder rules (M3): disclosure minimization,
no invented legal claims, representative authority never assumed."""

from django.test import SimpleTestCase

from core.letters import build_deletion_email
from core.models import Jurisdiction

PAYLOAD = {
    "legal_name": "Synthetic Person",
    "emails": ["synthetic@example.invalid"],
    "phones": ["+1-555-0100"],
    "date_of_birth": "1990-01-15",
}

EU = Jurisdiction(
    code="EU", name="European Union", law_name="GDPR Art. 17",
    deadline_days=30, deadline_unit="calendar",
)
IN = Jurisdiction(
    code="IN", name="India", law_name="DPDP Act 2023", deadline_days=None,
)


class DeletionLetterTests(SimpleTestCase):
    def test_discloses_only_listed_fields(self):
        subject, body = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name", "emails"],
        )
        self.assertIn("Synthetic Person", body)
        self.assertIn("synthetic@example.invalid", body)
        self.assertNotIn("1990-01-15", body)
        self.assertNotIn("+1-555-0100", body)
        self.assertNotIn("Synthetic Person", subject)

    def test_sensitive_field_included_only_when_explicitly_listed(self):
        _, body = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name", "date_of_birth"],
        )
        self.assertIn("1990-01-15", body)

    def test_empty_disclose_fields_rejected(self):
        with self.assertRaises(ValueError):
            build_deletion_email(
                profile_payload=PAYLOAD,
                broker_name="Example Broker",
                jurisdiction=EU,
                disclose_fields=[],
            )

    def test_missing_payload_field_rejected(self):
        with self.assertRaises(ValueError):
            build_deletion_email(
                profile_payload=PAYLOAD,
                broker_name="Example Broker",
                jurisdiction=EU,
                disclose_fields=["passport_number"],
            )

    def test_legal_deadline_cited_only_when_sourced(self):
        _, body_eu = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name", "emails"],
        )
        self.assertIn("30", body_eu)
        _, body_in = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=IN,
            disclose_fields=["legal_name", "emails"],
        )
        self.assertNotIn("within 30", body_in)
        self.assertNotIn("days", body_in)

    def test_representative_claim_requires_authority_summary(self):
        with self.assertRaises(ValueError):
            build_deletion_email(
                profile_payload=PAYLOAD,
                broker_name="Example Broker",
                jurisdiction=EU,
                disclose_fields=["legal_name"],
                representative_name="Helper Person",
            )
        _, body = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name"],
            representative_name="Helper Person",
            representative_authority_summary=(
                "Written authorization from the data subject dated 2026-12-01."
            ),
        )
        self.assertIn("authorized representative", body)
        self.assertIn("Written authorization", body)

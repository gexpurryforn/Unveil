"""Deletion-letter builder rules (M3): disclosure minimization,
no invented legal claims, representative authority never assumed."""

from django.test import SimpleTestCase

from core.letters import build_deletion_email, format_disclosure_block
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


GOLDEN_SUBJECT = "Personal data deletion request — Example Broker"

GOLDEN_BODY = "\n".join(
    [
        "To Example Broker:",
        "",
        "I request deletion/erasure of my personal data held by you, "
        "including sale/sharing of that data.",
        "This request is made in connection with: GDPR Art. 17.",
        "Please complete this request within the applicable period "
        "of 30 days and confirm completion.",
        "",
        "Information to identify my records (only what is needed "
        "to locate them):",
        "- Full legal name: Synthetic Person",
        "- Email address(es): synthetic@example.invalid",
        "",
        "Please use this information only to process this request, and "
        "confirm when deletion is complete or explain any exception relied on.",
        "",
        "Synthetic Person",
    ]
)


class LetterHelpersTests(SimpleTestCase):
    """M6 additive helpers — the default output must stay byte-identical."""

    def test_golden_output_unchanged_without_extra_lines(self):
        subject, body = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name", "emails"],
        )
        self.assertEqual(subject, GOLDEN_SUBJECT)
        self.assertEqual(body, GOLDEN_BODY)

    def test_extra_lines_none_and_empty_are_byte_identical(self):
        for extra in (None, []):
            subject, body = build_deletion_email(
                profile_payload=PAYLOAD,
                broker_name="Example Broker",
                jurisdiction=EU,
                disclose_fields=["legal_name", "emails"],
                extra_lines=extra,
            )
            self.assertEqual(subject, GOLDEN_SUBJECT)
            self.assertEqual(body, GOLDEN_BODY)

    def test_extra_lines_inserted_between_deadline_block_and_disclosure(self):
        _, body = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name", "emails"],
            extra_lines=["EXTRA-LINE-ONE", "EXTRA-LINE-TWO"],
        )
        self.assertIn("EXTRA-LINE-ONE", body)
        self.assertIn("EXTRA-LINE-TWO", body)
        idx_deadline = body.index("confirm completion.")
        idx_extra = body.index("EXTRA-LINE-ONE")
        idx_intro = body.index("Information to identify my records")
        self.assertLess(idx_deadline, idx_extra)
        self.assertLess(idx_extra, idx_intro)
        self.assertLess(body.index("EXTRA-LINE-TWO"), idx_intro)

    def test_format_disclosure_block_matches_embedded_lines(self):
        block = format_disclosure_block(
            ["legal_name", "emails"], PAYLOAD
        )
        self.assertEqual(
            block,
            [
                "- Full legal name: Synthetic Person",
                "- Email address(es): synthetic@example.invalid",
            ],
        )
        _, body = build_deletion_email(
            profile_payload=PAYLOAD,
            broker_name="Example Broker",
            jurisdiction=EU,
            disclose_fields=["legal_name", "emails"],
        )
        for line in block:
            self.assertIn(line, body)

    def test_format_disclosure_block_custom_labels(self):
        block = format_disclosure_block(
            ["legal_name", "date_of_birth"],
            PAYLOAD,
            labels={"legal_name": "Nome completo", "date_of_birth": "Nascimento"},
        )
        self.assertEqual(
            block,
            ["- Nome completo: Synthetic Person", "- Nascimento: 1990-01-15"],
        )

    def test_format_disclosure_block_unknown_field_uses_raw_key(self):
        block = format_disclosure_block(["passport_number"], {"passport_number": "X123"})
        self.assertEqual(block, ["- passport_number: X123"])

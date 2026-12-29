"""Tests for the broker email-workflow foundation (M6).

Workflows are small per-broker modules declaring which identity fields the
broker's documented matching plausibly needs (required/preferred), the
letter framing (legal citations, sourced period, limitations), and the
evidence sources behind the research. The email adapter consults them to
build minimized, broker-specific letters; the registry maps broker slug →
workflow.

Synthetic identities only.
"""

from types import SimpleNamespace

from django.test import SimpleTestCase

from core.models import Broker, Jurisdiction
from core.submissions.workflows import get_workflow, register_workflow
from core.submissions.workflows.base import BrokerEmailWorkflow
from core.submissions.workflows.serasa_experian import (
    PT_LABELS,
    SerasaExperianWorkflow,
)
from core.submissions.workflows.nineteen_twenty_com import (
    OneNineTwoComWorkflow,
)
from core.submissions.workflows.whitepages import WhitepagesWorkflow
from core.submissions.workflows.bangladesh_whitepages import (
    BangladeshWhitepagesWorkflow,
)
from core.submissions.workflows.amar_porichoy import AmarPorichoyWorkflow


EU = Jurisdiction(
    code="EU",
    name="European Union",
    law_name="GDPR Art. 17",
    deadline_days=30,
    deadline_unit="calendar",
)

BR = Jurisdiction(
    code="BR",
    name="Brazil",
    law_name="LGPD (Lei nº 13.709/2018)",
    deadline_days=None,
    deadline_unit="calendar",
)

GB = Jurisdiction(
    code="GB",
    name="United Kingdom",
    law_name="UK GDPR",
    deadline_days=None,
    deadline_unit="calendar",
)

US = Jurisdiction(
    code="US",
    name="United States",
    law_name="CCPA",
    deadline_days=None,
    deadline_unit="calendar",
)

BD = Jurisdiction(
    code="BD",
    name="Bangladesh",
    law_name="",
    deadline_days=None,
    deadline_unit="calendar",
)

PAYLOAD = {
    "legal_name": "Synthetic Person",
    "aliases": ["Fake Alias"],
    "date_of_birth": "1990-01-15",
    "emails": ["synthetic@example.invalid"],
    "phones": ["+1-555-0100"],
}

# Fuller payload for the English workflows (adds an address so the
# address-preferred brokers can be exercised without tripping the
# missing-field guard).
FULL_PAYLOAD = {
    "legal_name": "Synthetic Person",
    "aliases": ["Fake Alias"],
    "date_of_birth": "1990-01-15",
    "emails": ["synthetic@example.invalid"],
    "phones": ["+1-555-0100"],
    "addresses": ["1 Test Street, Testville"],
}

ALL_FIELDS = [
    "legal_name",
    "aliases",
    "date_of_birth",
    "emails",
    "phones",
    "addresses",
]


class DummyWorkflow(BrokerEmailWorkflow):
    slug = "dummy-test"
    request_kind = "erasure"
    required_fields = ("legal_name", "date_of_birth")
    preferred_fields = ("emails", "phones")
    subject_override = "Special request — {broker_name}"
    extra_lines = ("EXTRA: dummy framing line",)
    expected_period = "30 days"
    limitations = "none documented"
    evidence_sources = (("https://example.invalid/policy", "2026-12-29"),)


class GenericSubjectWorkflow(BrokerEmailWorkflow):
    slug = "dummy-generic"
    request_kind = "erasure"
    required_fields = ("legal_name",)
    preferred_fields = ()
    subject_override = ""
    extra_lines = ()
    expected_period = ""
    limitations = ""
    evidence_sources = ()


class WorkflowRegistryTests(SimpleTestCase):
    def test_register_and_lookup_round_trip(self):
        register_workflow(DummyWorkflow())
        self.assertIsInstance(get_workflow("dummy-test"), DummyWorkflow)

    def test_unknown_slug_returns_none(self):
        self.assertIsNone(get_workflow("no-such-broker"))

    def test_workflows_registry_is_a_dict(self):
        self.assertIsInstance(get_workflow.__globals__["WORKFLOWS"], dict)


class MatchFieldsTests(SimpleTestCase):
    def setUp(self):
        self.wf = DummyWorkflow()

    def test_required_first_then_preferred_filtered_to_disclosed(self):
        disclosed = ["aliases", "emails", "legal_name", "phones"]
        self.assertEqual(
            self.wf.match_fields(disclosed),
            # required first (date_of_birth not disclosed → skipped),
            # then preferred in declaration order; aliases is neither.
            ["legal_name", "emails", "phones"],
        )

    def test_order_stable_regardless_of_disclosed_order(self):
        a = self.wf.match_fields(["phones", "legal_name", "emails"])
        b = self.wf.match_fields(["emails", "phones", "legal_name"])
        self.assertEqual(a, b)

    def test_unknown_fields_never_match(self):
        self.assertEqual(
            self.wf.match_fields(["passport_number", "aliases"]), []
        )


class BuildRequestTests(SimpleTestCase):
    def setUp(self):
        self.wf = DummyWorkflow()
        self.broker = Broker(name="Dummy Broker")

    def build(self, disclose):
        return self.wf.build_request(
            profile_payload=PAYLOAD,
            broker=self.broker,
            jurisdiction=EU,
            disclose_fields=disclose,
        )

    def test_subject_override_formatted_with_broker_name(self):
        subject, _ = self.build(["legal_name", "emails"])
        self.assertEqual(subject, "Special request — Dummy Broker")

    def test_generic_subject_when_no_override(self):
        wf = GenericSubjectWorkflow()
        subject, _ = wf.build_request(
            profile_payload=PAYLOAD,
            broker=Broker(name="Dummy Broker"),
            jurisdiction=EU,
            disclose_fields=["legal_name"],
        )
        self.assertEqual(
            subject, "Personal data deletion request — Dummy Broker"
        )

    def test_extra_lines_and_match_fields_only(self):
        _, body = self.build(
            ["legal_name", "aliases", "emails", "phones"]
        )
        # extra framing present, between legal block and disclosure intro
        self.assertIn("EXTRA: dummy framing line", body)
        self.assertLess(
            body.index("confirm completion."),
            body.index("EXTRA: dummy framing line"),
        )
        self.assertLess(
            body.index("EXTRA: dummy framing line"),
            body.index("Information to identify my records"),
        )
        # match fields disclosed...
        self.assertIn("Synthetic Person", body)
        self.assertIn("synthetic@example.invalid", body)
        self.assertIn("+1-555-0100", body)
        # ...and nothing else: aliases not in required/preferred, DOB not
        # disclosed → both absent.
        self.assertNotIn("Fake Alias", body)
        self.assertNotIn("1990-01-15", body)

    def test_empty_match_raises_value_error(self):
        # disclosed fields contain no match field → build_deletion_email
        # rejects an empty disclosure (validate() prevents this upstream).
        with self.assertRaises(ValueError):
            self.build(["aliases"])

    def test_missing_payload_field_rejected(self):
        payload = dict(PAYLOAD)
        del payload["legal_name"]
        with self.assertRaises(ValueError):
            self.wf.build_request(
                profile_payload=payload,
                broker=self.broker,
                jurisdiction=EU,
                disclose_fields=["legal_name", "emails"],
            )


class WorkflowAttributeDefaultsTests(SimpleTestCase):
    def test_defaults(self):
        wf = DummyWorkflow()
        self.assertEqual(wf.language, "en")
        self.assertIsInstance(wf.required_fields, tuple)
        self.assertIsInstance(wf.preferred_fields, tuple)
        self.assertIsInstance(wf.extra_lines, tuple)
        self.assertIsInstance(wf.evidence_sources, tuple)
        self.assertEqual(wf.evidence_sources[0][1], "2026-12-29")

    def test_str_repr_uses_slug(self):
        self.assertIn("dummy-test", str(DummyWorkflow()))


class SerasaExperianWorkflowTests(SimpleTestCase):
    """Serasa Experian LGPD email workflow (pt-BR), Task 4.

    Evidence: docs/research/m6-broker-procedures.md §1 (official privacy
    policy documents dpo@br.experian.com as the rights-request channel;
    the web LGPD form requires a selfie + ID photos, so it is manual-only
    and never transmitted by Unveil). Synthetic identities only.
    """

    def setUp(self):
        self.wf = SerasaExperianWorkflow()
        self.broker = Broker(name="Serasa Experian")

    def build(self, disclose, payload=None):
        return self.wf.build_request(
            profile_payload=PAYLOAD if payload is None else payload,
            broker=self.broker,
            jurisdiction=BR,
            disclose_fields=disclose,
        )

    # ---- registration & declared metadata ---------------------------------

    def test_registered_for_slug(self):
        wf = get_workflow("serasa-experian")
        self.assertIsInstance(wf, SerasaExperianWorkflow)
        self.assertEqual(wf.slug, "serasa-experian")
        self.assertEqual(wf.language, "pt-br")
        self.assertEqual(wf.request_kind, "lgpd_erasure")

    def test_required_and_preferred_fields(self):
        self.assertEqual(self.wf.required_fields, ("legal_name",))
        self.assertEqual(
            self.wf.preferred_fields,
            ("date_of_birth", "addresses", "emails", "phones"),
        )

    def test_expected_period_records_sourced_nuance(self):
        self.assertEqual(
            self.wf.expected_period,
            "Web LGPD form: até 5 dias úteis (official help article); "
            "LGPD art. 19: 15 days for confirmation/access; "
            "DPO email route: 'prazo razoável' per policy "
            "(researched 2026-12-29)",
        )

    def test_limitations_record_cpf_gap_and_id_document_wall(self):
        low = self.wf.limitations.lower()
        # CPF-keyed matching gap is recorded, not worked around.
        self.assertIn("cpf", low)
        # The web route's selfie + ID-document requirement is recorded and
        # explicitly never transmitted by Unveil.
        self.assertIn("selfie", low)
        self.assertIn("never", low)

    def test_evidence_sources_are_official_and_dated(self):
        self.assertTrue(self.wf.evidence_sources)
        urls = [url for url, _ in self.wf.evidence_sources]
        self.assertTrue(
            any("serasaexperian.com.br" in u for u in urls),
            "official privacy policy must be an evidence source",
        )
        for url, accessed in self.wf.evidence_sources:
            self.assertTrue(url.startswith("https://"))
            self.assertEqual(accessed, "2026-12-29")

    def test_pt_labels_cover_required_and_preferred_fields(self):
        for field in self.wf.required_fields + self.wf.preferred_fields:
            self.assertIn(field, PT_LABELS)

    # ---- subject ----------------------------------------------------------

    def test_subject_override_exact(self):
        subject, _ = self.build(["legal_name"])
        self.assertEqual(
            subject,
            "Solicitação de eliminação de dados pessoais "
            "(LGPD, art. 18) — Serasa Experian",
        )

    # ---- letter content (pt-BR) -------------------------------------------

    def test_ptbr_markers_present(self):
        _, body = self.build(["legal_name", "emails"])
        for marker in ("eliminação", "LGPD", "art. 18", "encarregado"):
            self.assertIn(marker, body)

    def test_legal_citations_and_retention_acknowledgment(self):
        _, body = self.build(["legal_name"])
        # LGPD cited precisely (lei number + article + inciso range).
        self.assertIn("Lei nº 13.709/2018", body)
        self.assertIn("art. 18", body)
        self.assertIn("incisos IV a VI", body)
        # Retention exceptions (art. 16) acknowledged, written confirmation
        # requested.
        self.assertIn("art. 16", body)
        self.assertIn("confirmação por escrito", body)

    def test_no_unsourced_deadline_in_letter(self):
        # The letter cites LGPD directly and does not hard-code a response
        # deadline; the sourced period lives in expected_period only.
        _, body = self.build(["legal_name"])
        self.assertNotIn("5 dias úteis", body)
        self.assertNotIn("15 days", body)

    def test_disclosure_block_uses_pt_labels_not_english(self):
        _, body = self.build(["legal_name", "date_of_birth"])
        self.assertIn("- Nome completo: Synthetic Person", body)
        self.assertIn("- Data de nascimento: 1990-01-15", body)
        # English labels from the generic builder must not leak in.
        self.assertNotIn("Full legal name", body)
        self.assertNotIn("Date of birth", body)

    def test_non_ascii_integrity(self):
        # Review focus #2: PT-BR diacritics survive as proper str through
        # subject/body construction (locmem/DB encoding is pinned in Task
        # 6's adapter tests).
        subject, body = self.build(["legal_name", "emails"])
        self.assertIn("Solicitação", subject)
        self.assertIn("eliminação", subject)
        self.assertIn("nº 13.709/2018", body)
        self.assertIn("Proteção", body)
        self.assertIn("consentimento", body)
        self.assertIn("confirmação", body)

    # ---- disclosure minimization ------------------------------------------

    def test_legal_name_always_disclosed_and_signed(self):
        _, body = self.build(["legal_name"])
        self.assertIn("- Nome completo: Synthetic Person", body)
        # legal_name is required, so it is also the signature line.
        self.assertTrue(body.rstrip().endswith("Synthetic Person"))

    def test_aliases_never_disclosed(self):
        # aliases is in neither required nor preferred → never matched,
        # even when the user approves it.
        _, body = self.build(["legal_name", "aliases", "emails"])
        self.assertIn("Synthetic Person", body)
        self.assertIn("synthetic@example.invalid", body)
        self.assertNotIn("Fake Alias", body)

    def test_preferred_fields_disclosed_when_available(self):
        _, body = self.build(
            ["legal_name", "aliases", "date_of_birth", "emails", "phones"]
        )
        self.assertIn("1990-01-15", body)  # DOB preferred & disclosed
        self.assertIn("+1-555-0100", body)
        self.assertNotIn("Fake Alias", body)  # aliases still excluded

    def test_undisclosed_contact_blocks_omitted(self):
        # Only legal_name disclosed → no email/phone/address/DOB lines.
        _, body = self.build(["legal_name"])
        self.assertNotIn("Endereço(s) de e-mail", body)
        self.assertNotIn("Telefone(s)", body)
        self.assertNotIn("Data de nascimento", body)
        self.assertNotIn("- Endereço(s): ", body)

    # ---- guard rails (mirror the base builder) ----------------------------

    def test_empty_match_raises_value_error(self):
        # aliases is not a match field → empty disclosure is rejected.
        with self.assertRaises(ValueError):
            self.build(["aliases"])

    def test_missing_payload_field_rejected(self):
        payload = dict(PAYLOAD)
        del payload["legal_name"]
        with self.assertRaises(ValueError):
            self.build(["legal_name"], payload=payload)


# ---------------------------------------------------------------------------
# Task 5 — English workflows (192.com, Whitepages, Bangladesh Whitepages,
# Amar Porichoy). These use the base builder (generic English letter +
# extra_lines + subject_override); tests pin subject, citation markers,
# minimization, and declared metadata.
# ---------------------------------------------------------------------------


class EnglishWorkflowRegistryTests(SimpleTestCase):
    def test_all_four_registered(self):
        for slug, cls in (
            ("192-com", OneNineTwoComWorkflow),
            ("whitepages", WhitepagesWorkflow),
            ("bangladesh-whitepages", BangladeshWhitepagesWorkflow),
            ("amar-porichoy", AmarPorichoyWorkflow),
        ):
            wf = get_workflow(slug)
            self.assertIsInstance(
                wf, cls, f"slug {slug!r} should resolve to {cls.__name__}"
            )
            self.assertEqual(wf.slug, slug)
            self.assertEqual(wf.language, "en")


class OneNineTwoComWorkflowTests(SimpleTestCase):
    def setUp(self):
        self.wf = OneNineTwoComWorkflow()
        self.broker = Broker(name="192.com")

    def build(self, disclose):
        return self.wf.build_request(
            profile_payload=FULL_PAYLOAD,
            broker=self.broker,
            jurisdiction=GB,
            disclose_fields=disclose,
        )

    def test_declared_fields(self):
        self.assertEqual(self.wf.required_fields, ("legal_name",))
        self.assertEqual(self.wf.preferred_fields, ("addresses",))

    def test_subject_exact(self):
        subject, _ = self.build(["legal_name", "addresses"])
        self.assertEqual(
            subject,
            "UK GDPR objection and removal request — 192.com",
        )

    def test_citation_markers_present(self):
        _, body = self.build(["legal_name", "addresses"])
        # UK GDPR art. 21 objection (legitimate interests) + art. 17 erasure.
        self.assertIn("Article 21", body)
        self.assertIn("Article 17", body)
        self.assertIn("Legitimate Interests", body)
        # Suppression-file addition + written confirmation asked for.
        self.assertIn("suppression file", body)
        self.assertIn("confirm in writing", body)
        # One-name-per-address reality noted.
        self.assertIn("name-and-address", body)

    def test_minimization_name_and_address_only(self):
        # preferred is addresses only → aliases/emails/phones/DOB never match.
        _, body = self.build(ALL_FIELDS)
        self.assertIn("Synthetic Person", body)
        self.assertIn("1 Test Street, Testville", body)
        self.assertNotIn("Fake Alias", body)
        self.assertNotIn("synthetic@example.invalid", body)
        self.assertNotIn("+1-555-0100", body)
        self.assertNotIn("1990-01-15", body)

    def test_expected_period_and_limitations(self):
        self.assertIn("2 working days", self.wf.expected_period)
        low = self.wf.limitations.lower()
        self.assertIn("immediate family", low)
        self.assertIn("electoral", low)
        self.assertIn("proof of identity", low)

    def test_evidence_sources(self):
        urls = [u for u, _ in self.wf.evidence_sources]
        self.assertTrue(
            any("192.com/misc/privacy-policy" in u for u in urls),
            "official Privacy Notice must back the email-removal channel",
        )
        for url, accessed in self.wf.evidence_sources:
            self.assertTrue(url.startswith("https://"))
            self.assertEqual(accessed, "2026-12-29")


class WhitepagesWorkflowTests(SimpleTestCase):
    def setUp(self):
        self.wf = WhitepagesWorkflow()
        self.broker = Broker(name="Whitepages")

    def build(self, disclose):
        return self.wf.build_request(
            profile_payload=FULL_PAYLOAD,
            broker=self.broker,
            jurisdiction=US,
            disclose_fields=disclose,
        )

    def test_declared_fields(self):
        self.assertEqual(self.wf.required_fields, ("legal_name",))
        self.assertEqual(self.wf.preferred_fields, ("addresses",))

    def test_subject_exact(self):
        subject, _ = self.build(["legal_name", "addresses"])
        self.assertEqual(
            subject,
            "CCPA opt-out (sale/sharing) and deletion request — Whitepages",
        )

    def test_citation_markers_present(self):
        _, body = self.build(["legal_name", "addresses"])
        # CCPA deletion + opt-out of sale/sharing citations.
        self.assertIn("1798.105", body)
        self.assertIn("1798.120", body)
        self.assertIn("sale/sharing", body)
        # Written confirmation + listing-URL matching note.
        self.assertIn("confirm in writing", body)
        self.assertIn("listing URL", body)

    def test_minimization_name_and_address_only(self):
        _, body = self.build(ALL_FIELDS)
        self.assertIn("Synthetic Person", body)
        self.assertIn("1 Test Street, Testville", body)
        self.assertNotIn("Fake Alias", body)
        self.assertNotIn("synthetic@example.invalid", body)
        self.assertNotIn("+1-555-0100", body)
        self.assertNotIn("1990-01-15", body)

    def test_expected_period_and_limitations(self):
        self.assertIn("two business days", self.wf.expected_period)
        self.assertIn("72h", self.wf.expected_period)
        low = self.wf.limitations.lower()
        self.assertIn("phone verification", low)
        self.assertIn("public information", low)

    def test_evidence_sources(self):
        urls = [u for u, _ in self.wf.evidence_sources]
        self.assertTrue(
            any("whitepages.com/privacy/consumer-rights" in u for u in urls),
            "official consumer-rights page must back privacyrequest@ route",
        )
        for url, accessed in self.wf.evidence_sources:
            self.assertTrue(url.startswith("https://"))
            self.assertEqual(accessed, "2026-12-29")


class BangladeshWhitepagesWorkflowTests(SimpleTestCase):
    def setUp(self):
        self.wf = BangladeshWhitepagesWorkflow()
        self.broker = Broker(name="Bangladesh Whitepages")

    def build(self, disclose):
        return self.wf.build_request(
            profile_payload=FULL_PAYLOAD,
            broker=self.broker,
            jurisdiction=BD,
            disclose_fields=disclose,
        )

    def test_declared_fields(self):
        self.assertEqual(self.wf.required_fields, ("legal_name",))
        self.assertEqual(
            self.wf.preferred_fields, ("phones", "emails", "addresses")
        )

    def test_generic_subject_when_no_override(self):
        # Plan: generic subject is acceptable — no override.
        self.assertEqual(self.wf.subject_override, "")
        subject, _ = self.build(["legal_name"])
        self.assertEqual(
            subject,
            "Personal data deletion request — Bangladesh Whitepages",
        )

    def test_citation_markers_present(self):
        _, body = self.build(["legal_name", "phones", "emails", "addresses"])
        # Cites the site's own rights policy + deletion ask + 30-day window.
        self.assertIn("privacy policy", body.lower())
        self.assertIn("deletion", body.lower())
        self.assertIn("30 days", body)
        self.assertIn("confirm in writing", body)

    def test_minimization_contact_fields_only(self):
        # preferred = phones/emails/addresses → aliases & DOB never match.
        _, body = self.build(ALL_FIELDS)
        self.assertIn("Synthetic Person", body)
        self.assertIn("+1-555-0100", body)
        self.assertIn("synthetic@example.invalid", body)
        self.assertIn("1 Test Street, Testville", body)
        self.assertNotIn("Fake Alias", body)
        self.assertNotIn("1990-01-15", body)

    def test_expected_period_and_limitations(self):
        self.assertIn("30 days", self.wf.expected_period)
        low = self.wf.limitations.lower()
        self.assertIn("retain", low)  # retention-obligation caveat

    def test_evidence_sources(self):
        urls = [u for u, _ in self.wf.evidence_sources]
        self.assertTrue(
            any("whitepagesbd.com/privacy" in u for u in urls),
            "official privacy policy must back the rights/deletion channel",
        )
        for url, accessed in self.wf.evidence_sources:
            self.assertTrue(url.startswith("https://"))
            self.assertEqual(accessed, "2026-12-29")


class AmarPorichoyWorkflowTests(SimpleTestCase):
    def setUp(self):
        self.wf = AmarPorichoyWorkflow()
        self.broker = Broker(name="Amar Porichoy")

    def build(self, disclose):
        return self.wf.build_request(
            profile_payload=FULL_PAYLOAD,
            broker=self.broker,
            jurisdiction=BD,
            disclose_fields=disclose,
        )

    def test_declared_fields(self):
        self.assertEqual(self.wf.required_fields, ("legal_name",))
        self.assertEqual(self.wf.preferred_fields, ("phones", "emails"))

    def test_subject_exact(self):
        subject, _ = self.build(["legal_name", "phones", "emails"])
        self.assertEqual(
            subject,
            "Account and personal data deletion request — Amar Porichoy",
        )

    def test_citation_markers_present(self):
        _, body = self.build(["legal_name", "phones", "emails"])
        # References the documented delete-account page + privacy contact.
        self.assertIn("delete-account", body)
        self.assertIn("profiles and data", body)
        self.assertIn("confirm in writing", body)

    def test_minimization_contact_fields_only(self):
        # preferred = phones/emails → aliases, DOB, addresses never match.
        _, body = self.build(ALL_FIELDS)
        self.assertIn("Synthetic Person", body)
        self.assertIn("+1-555-0100", body)
        self.assertIn("synthetic@example.invalid", body)
        self.assertNotIn("Fake Alias", body)
        self.assertNotIn("1990-01-15", body)
        self.assertNotIn("1 Test Street, Testville", body)

    def test_expected_period_and_limitations(self):
        self.assertIn("24 hours", self.wf.expected_period)
        low = self.wf.limitations.lower()
        self.assertIn("privacy contact", low)
        self.assertIn("account login", low)

    def test_evidence_sources(self):
        urls = [u for u, _ in self.wf.evidence_sources]
        self.assertTrue(
            any("amarporicoy.com/contact" in u for u in urls),
            "official contact page must back the privacy-contact channel",
        )
        for url, accessed in self.wf.evidence_sources:
            self.assertTrue(url.startswith("https://"))
            self.assertEqual(accessed, "2026-12-29")
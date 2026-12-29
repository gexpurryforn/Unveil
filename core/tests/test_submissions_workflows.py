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


EU = Jurisdiction(
    code="EU",
    name="European Union",
    law_name="GDPR Art. 17",
    deadline_days=30,
    deadline_unit="calendar",
)

PAYLOAD = {
    "legal_name": "Synthetic Person",
    "aliases": ["Fake Alias"],
    "date_of_birth": "1990-01-15",
    "emails": ["synthetic@example.invalid"],
    "phones": ["+1-555-0100"],
}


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
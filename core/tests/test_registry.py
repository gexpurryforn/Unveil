import json
import tempfile
from pathlib import Path

from django.test import TestCase

from core.models import Broker, BrokerFact, Jurisdiction
from core.registry import RegistryError, import_brokers, import_jurisdictions

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"


def write_json(payload):
    fh = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(payload, fh)
    fh.close()
    return fh.name


def channels_payload(**overrides):
    channels = [
        {"channel": "email", "value": "privacy@example.invalid", "basis": "sourced"},
        {"channel": "web_form", "value": "https://example.invalid/opt-out", "basis": "sourced"},
    ]
    if "submission_channels" in overrides:
        channels = overrides["submission_channels"]
    return channels


def broker_payload(**overrides):
    payload = {
        "slug": "example-people-search",
        "name": "Example People Search (fictional)",
        "category": "people_search",
        "regions": ["US"],
        "privacy_email": "privacy@example.invalid",
        "opt_out_url": "https://example.invalid/opt-out",
        "submission_channels": channels_payload(),
        "requires_identity_document": False,
        "parent_company": "",
        "source_url": "https://example.invalid/source",
        "source_license": "example-only",
    }
    payload.update(overrides)
    return payload


class JurisdictionImportTests(TestCase):
    def test_import_creates_then_updates(self):
        rec = {
            "code": "EU",
            "name": "European Union",
            "law_name": "GDPR",
            "deadline_days": 30,
            "extension_days": 60,
            "citation_url": "https://gdpr-info.eu/art-17-gdpr/",
        }
        path = write_json([rec])
        created, updated = import_jurisdictions(path)
        self.assertEqual((created, updated), (1, 0))

        rec["law_name"] = "GDPR (updated)"
        created, updated = import_jurisdictions(write_json([rec]))
        self.assertEqual((created, updated), (0, 1))
        self.assertEqual(Jurisdiction.objects.count(), 1)
        self.assertEqual(Jurisdiction.objects.get(code="EU").law_name, "GDPR (updated)")

    def test_import_rejects_missing_code(self):
        path = write_json([{"name": "Nowhere", "law_name": "None"}])
        with self.assertRaises(RegistryError):
            import_jurisdictions(path)


class BrokerImportTests(TestCase):
    def test_import_creates_then_updates(self):
        path = write_json([broker_payload()])
        created, updated = import_brokers(path)
        self.assertEqual((created, updated), (1, 0))

        created, updated = import_brokers(
            write_json([broker_payload(name="Renamed Example")])
        )
        self.assertEqual((created, updated), (0, 1))
        self.assertEqual(Broker.objects.count(), 1)
        self.assertEqual(Broker.objects.get().name, "Renamed Example")

    def test_import_rejects_missing_name(self):
        payload = broker_payload()
        del payload["name"]
        with self.assertRaises(RegistryError):
            import_brokers(write_json([payload]))

    def test_import_rejects_duplicate_slug_in_file(self):
        path = write_json([broker_payload(), broker_payload(name="Copy")])
        with self.assertRaises(RegistryError):
            import_brokers(path)


class SeedFileTests(TestCase):
    def test_seed_jurisdictions_load_with_sourced_deadlines(self):
        created, _ = import_jurisdictions(str(DATA_DIR / "jurisdictions.json"))
        self.assertGreaterEqual(created, 5)
        self.assertEqual(Jurisdiction.objects.get(code="EU").deadline_days, 30)
        self.assertEqual(Jurisdiction.objects.get(code="US-CA").deadline_days, 45)
        self.assertEqual(Jurisdiction.objects.get(code="GB").deadline_days, 30)
        self.assertEqual(Jurisdiction.objects.get(code="CA").deadline_days, 30)
        self.assertEqual(Jurisdiction.objects.get(code="BR").deadline_days, 15)
        self.assertEqual(Jurisdiction.objects.get(code="AU").deadline_days, 30)
        self.assertEqual(Jurisdiction.objects.get(code="KR").deadline_days, 10)
        # NZ is 20 *working* days — modeled with the working unit, never
        # flattened into calendar days.
        nz = Jurisdiction.objects.get(code="NZ")
        self.assertEqual(nz.deadline_days, 20)
        self.assertEqual(nz.deadline_unit, "working")
        self.assertEqual(nz.holiday_calendar, "NZ")
        # India DPDP is modeled honestly: no fabricated deadline.
        self.assertIsNone(Jurisdiction.objects.get(code="IN").deadline_days)

    def test_seed_brokers_are_clearly_fictional(self):
        created, _ = import_brokers(str(FIXTURE_DIR / "brokers.example.json"))
        self.assertEqual(created, 3)
        for broker in Broker.objects.all():
            self.assertIn("example", broker.source_license)
            self.assertTrue(
                broker.privacy_email.endswith("@example.invalid")
                or broker.privacy_email == ""
            )


class RegistryHardeningTests(TestCase):
    def test_partial_import_rolls_back(self):
        good = broker_payload()
        good2 = broker_payload(slug="example-two", name="Example Two (fictional)")
        bad = broker_payload(slug="example-bad")
        del bad["name"]
        with self.assertRaises(RegistryError):
            import_brokers(write_json([good, good2, bad]))
        self.assertEqual(Broker.objects.count(), 0)

    def test_create_requires_provenance(self):
        payload = broker_payload()
        del payload["source_license"]
        with self.assertRaises(RegistryError):
            import_brokers(write_json([payload]))
        self.assertEqual(Broker.objects.count(), 0)

    def test_partial_update_preserves_provenance(self):
        import_brokers(write_json([broker_payload()]))
        minimal = {"slug": "example-people-search", "name": "Renamed Example"}
        import_brokers(write_json([minimal]))
        broker = Broker.objects.get()
        self.assertEqual(broker.name, "Renamed Example")
        self.assertEqual(broker.source_url, "https://example.invalid/source")
        self.assertEqual(broker.source_license, "example-only")

    def test_javascript_url_rejected(self):
        payload = broker_payload(opt_out_url="javascript:alert(1)")
        with self.assertRaises(RegistryError):
            import_brokers(write_json([payload]))

    def test_bad_category_rejected(self):
        payload = broker_payload(category="unknown_cat")
        with self.assertRaises(RegistryError):
            import_brokers(write_json([payload]))

    def test_bad_slug_rejected(self):
        payload = broker_payload(slug="Bad Slug!")
        with self.assertRaises(RegistryError):
            import_brokers(write_json([payload]))

    def test_non_dict_record_rejected_as_registry_error(self):
        with self.assertRaises(RegistryError):
            import_brokers(write_json(["not-a-dict"]))

    def test_string_deadline_rejected(self):
        rec = {
            "code": "EU",
            "name": "European Union",
            "law_name": "GDPR",
            "deadline_days": "30",
        }
        with self.assertRaises(RegistryError):
            import_jurisdictions(write_json([rec]))


def fact_payload(**overrides):
    fact = {
        "field": "opt_out_url",
        "basis": "sourced",
        "summary": "Opt-out page listed in example source.",
        "source_url": "https://example.invalid/source",
        "source_license": "example-only",
        "checked_at": "2026-12-26",
    }
    fact.update(overrides)
    return fact


class BrokerFactImportTests(TestCase):
    def test_import_creates_facts(self):
        payload = broker_payload(facts=[fact_payload()])
        created, _ = import_brokers(write_json([payload]))
        self.assertEqual(created, 1)
        fact = BrokerFact.objects.get()
        self.assertEqual(fact.field_name, "opt_out_url")
        self.assertEqual(fact.basis, "sourced")

    def test_reimport_without_facts_preserves_them(self):
        import_brokers(write_json([broker_payload(facts=[fact_payload()])]))
        import_brokers(write_json([broker_payload(name="Renamed Example")]))
        self.assertEqual(BrokerFact.objects.count(), 1)

    def test_reimport_with_facts_replaces_them(self):
        import_brokers(write_json([broker_payload(facts=[fact_payload()])]))
        new_fact = fact_payload(field_name="privacy_email", basis="verified")
        # importer accepts "field" as alias for field_name
        import_brokers(write_json([broker_payload(facts=[new_fact])]))
        facts = list(BrokerFact.objects.all())
        self.assertEqual(len(facts), 1)
        self.assertIn(facts[0].field_name, ("privacy_email", "opt_out_url"))
        self.assertEqual(facts[0].basis, "verified")

    def test_invalid_basis_rejected_and_rolled_back(self):
        payload = broker_payload(facts=[fact_payload(basis="guessed")])
        with self.assertRaises(RegistryError):
            import_brokers(write_json([payload]))
        self.assertEqual(Broker.objects.count(), 0)
        self.assertEqual(BrokerFact.objects.count(), 0)


class FreshnessAndUnitTests(TestCase):
    def test_invalid_deadline_unit_rejected(self):
        rec = {
            "code": "EU",
            "name": "European Union",
            "law_name": "GDPR",
            "deadline_days": 30,
            "deadline_unit": "lunar",
        }
        with self.assertRaises(RegistryError):
            import_jurisdictions(write_json([rec]))

    def test_next_review_imported_and_preserved_for_jurisdiction(self):
        rec = {
            "code": "EU",
            "name": "European Union",
            "law_name": "GDPR",
            "deadline_days": 30,
            "next_review_at": "2027-06-30",
        }
        import_jurisdictions(write_json([rec]))
        self.assertEqual(
            str(Jurisdiction.objects.get(code="EU").next_review_at), "2027-06-30"
        )
        rec2 = {"code": "EU", "name": "European Union", "law_name": "GDPR v2"}
        import_jurisdictions(write_json([rec2]))
        self.assertEqual(
            str(Jurisdiction.objects.get(code="EU").next_review_at), "2027-06-30"
        )

    def test_next_review_preserved_for_broker_partial_update(self):
        import_brokers(
            write_json([broker_payload(next_review_at="2027-03-01")])
        )
        minimal = {"slug": "example-people-search", "name": "Renamed Example"}
        import_brokers(write_json([minimal]))
        self.assertEqual(
            str(Broker.objects.get().next_review_at), "2027-03-01"
        )

    def test_review_status_helper(self):
        import datetime

        from core.registry import review_status

        today = datetime.date(2026, 12, 26)
        self.assertEqual(review_status(None, today), "unknown")
        self.assertEqual(
            review_status(datetime.date(2027, 1, 1), today), "current"
        )
        self.assertEqual(review_status(today, today), "due_today")
        self.assertEqual(
            review_status(datetime.date(2026, 12, 25), today), "overdue"
        )

    def test_channels_never_inferred_from_jurisdiction_rights(self):
        # A broker record with no channel evidence stays channel-less,
        # even though jurisdictions provide deletion rights.
        payload = broker_payload()
        del payload["submission_channels"]
        import_brokers(write_json([payload]))
        self.assertEqual(Broker.objects.get().submission_channels, [])


class TestedBasisAndResearchedSeedTests(TestCase):
    def test_tested_basis_accepted_by_importer(self):
        payload = broker_payload(
            facts=[fact_payload(basis="tested", field_name="tested_outcome")]
        )
        import_brokers(write_json([payload]))
        self.assertEqual(BrokerFact.objects.get().basis, "tested")

    def test_researched_seed_file_loads_five_brokers(self):
        created, _ = import_brokers(str(DATA_DIR / "brokers.researched.json"))
        self.assertEqual(created, 10)
        spokeo = Broker.objects.get(slug="spokeo")
        self.assertEqual(
            [c["channel"] for c in spokeo.submission_channels], ["web_form"]
        )
        # Bot-walled broker: no channel may be asserted.
        fps = Broker.objects.get(slug="fastpeoplesearch")
        self.assertEqual(fps.submission_channels, [])
        # Nothing in the researched seed claims a tested outcome.
        self.assertFalse(
            BrokerFact.objects.filter(field_name="tested_outcome").exists()
        )

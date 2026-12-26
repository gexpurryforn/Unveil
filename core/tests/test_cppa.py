"""CPPA import pipeline tests — synthetic fixture rows only (fictional
companies), using the real header names inspected from the official
CPPA registry CSV on 2026-12-26."""

import tempfile
from datetime import date
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from core.cpparegistry import CppaTransformError, build_payloads
from core.models import Broker, BrokerFact

HEADERS = [
    "Broker ID",
    "Data broker name:",
    "Doing Business As (DBA), if applicable:",
    "Data broker primary website:",
    "Data broker primary contact email address:",
    "Data broker's primary website that contains details on how consumers can exercise their CA Consumer Privacy rights:",
    "Data broker collects consumers' precise geolocation",
    "Data broker collects consumers' biometric data",
    "Requests to delete - Total requests received",
    "Requests to delete - Total requests received - Complied in whole",
    "Requests to delete - The number of days to respond substantively to a request to delete in 2024 - Mean",
]

CHECKED = date(2026, 12, 26)


def row(**overrides):
    base = {h: "" for h in HEADERS}
    base.update(
        {
            "Broker ID": "9001",
            "Data broker name:": "Example Analytics, Inc.",
            "Data broker primary website:": "https://example.invalid",
            "Data broker primary contact email address:": "privacy@example.invalid",
            "Data broker's primary website that contains details on how consumers can exercise their CA Consumer Privacy rights:": "https://example.invalid/ca-rights",
            "Data broker collects consumers' precise geolocation": "Yes",
            "Requests to delete - Total requests received": "12",
            "Requests to delete - Total requests received - Complied in whole": "10",
            "Requests to delete - The number of days to respond substantively to a request to delete in 2024 - Mean": "20",
        }
    )
    base.update(overrides)
    return base


class CppaTransformTests(TestCase):
    def test_maps_row_to_broker_payload_with_sourced_facts(self):
        payloads = build_payloads([row()], CHECKED)
        self.assertEqual(len(payloads), 1)
        payload = payloads[0]
        self.assertEqual(payload["slug"], "example-analytics-inc")
        self.assertEqual(payload["privacy_email"], "privacy@example.invalid")
        # The CA-rights page is the opt-out URL, not the primary website.
        self.assertEqual(payload["opt_out_url"], "https://example.invalid/ca-rights")
        # Distinct-concept discipline: registry filing proves nothing
        # about channels, regions, or that deletion is supported.
        self.assertEqual(payload["removal_channels"], [])
        self.assertEqual(payload["regions"], [])
        self.assertEqual(payload["category"], "other")
        self.assertEqual(payload["next_review_at"], "2027-12-26")
        self.assertEqual(payload["last_verified_at"], "2026-12-26")
        self.assertIn("CPPA", payload["source_license"])

        facts = {f["field_name"]: f for f in payload["facts"]}
        self.assertEqual(facts["california_registration"]["basis"], "sourced")
        self.assertEqual(facts["opt_out_url"]["basis"], "sourced")
        self.assertIn("precise geolocation", facts["collects_categories"]["summary"])
        self.assertIn("12", facts["reported_request_metrics"]["summary"])
        for fact in payload["facts"]:
            self.assertEqual(fact["basis"], "sourced")
            self.assertEqual(fact["checked_at"], "2026-12-26")

    def test_duplicate_names_get_broker_id_suffix_and_bad_email_omitted(self):
        rows = [
            row(),
            row(
                **{
                    "Broker ID": "9002",
                    "Data broker primary contact email address:": "not-an-email",
                    "Doing Business As (DBA), if applicable:": "Example DBA",
                }
            ),
        ]
        payloads = build_payloads(rows, CHECKED)
        self.assertEqual(payloads[0]["slug"], "example-analytics-inc")
        self.assertEqual(payloads[1]["slug"], "example-analytics-inc-9002")
        self.assertEqual(payloads[1]["privacy_email"], "")
        dba_facts = [f for f in payloads[1]["facts"] if f["field_name"] == "dba"]
        self.assertEqual(len(dba_facts), 1)
        self.assertIn("Example DBA", dba_facts[0]["summary"])

    def test_missing_name_is_transform_error(self):
        with self.assertRaises(CppaTransformError):
            build_payloads([row(**{"Data broker name:": ""})], CHECKED)


class CppaCommandTests(TestCase):
    def write_csv(self, rows):
        import csv
        import io

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
        fh = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8", newline=""
        )
        fh.write(buf.getvalue())
        fh.close()
        return fh.name

    def test_dry_run_writes_nothing(self):
        path = self.write_csv([row(), row(**{"Broker ID": "9002"})])
        call_command("import_cppa", path, checked_at="2026-12-26", dry_run=True)
        self.assertEqual(Broker.objects.count(), 0)

    def test_import_creates_brokers_and_is_idempotent(self):
        path = self.write_csv(
            [
                row(),
                row(
                    **{
                        "Broker ID": "9002",
                        "Data broker name:": "Second Example LLC",
                    }
                ),
            ]
        )
        call_command("import_cppa", path, checked_at="2026-12-26")
        self.assertEqual(Broker.objects.count(), 2)
        self.assertGreater(BrokerFact.objects.count(), 0)
        call_command("import_cppa", path, checked_at="2026-12-26")
        self.assertEqual(Broker.objects.count(), 2)

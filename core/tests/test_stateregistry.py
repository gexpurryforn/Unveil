"""State-registry operator-export importer tests (M2c).

Fictional fixture rows only. Headers mirror fields each official
portal actually displays (VT SOS search: name/record#/status;
TX SOS registry search; OR DCBS licensee/opt-out information).
"""

import csv
import io
import tempfile
from datetime import date

from django.core.management import call_command
from django.test import TestCase

from core.models import Broker, BrokerFact
from core.stateregistry import StateTransformError, build_payloads

CHECKED = date(2026, 12, 26)


class StateTransformTests(TestCase):
    def test_vt_export_maps_name_record_and_status(self):
        rows = [
            {
                "Record Number": "VT-100",
                "Data Broker Name": "Example Vermont Broker LLC",
                "Filing Status": "Active",
            }
        ]
        payloads = build_payloads(rows, "VT", CHECKED)
        payload = payloads[0]
        self.assertEqual(payload["slug"], "example-vermont-broker-llc")
        self.assertEqual(payload["removal_channels"], [])
        self.assertEqual(payload["regions"], [])
        facts = {f["field_name"]: f for f in payload["facts"]}
        self.assertIn("vt_registration", facts)
        self.assertEqual(facts["license_id"]["basis"], "sourced")
        self.assertIn("VT-100", facts["license_id"]["summary"])
        self.assertIn("Active", facts["registration_status"]["summary"])
        for fact in payload["facts"]:
            self.assertEqual(fact["basis"], "sourced")

    def test_tx_export_maps_opt_out_url_and_email(self):
        rows = [
            {
                "Name": "Example Texas Broker Inc",
                "Email": "privacy@example.invalid",
                "Opt Out URL": "https://example.invalid/tx-opt-out",
                "Website": "https://example.invalid",
            }
        ]
        payload = build_payloads(rows, "TX", CHECKED)[0]
        self.assertEqual(payload["privacy_email"], "privacy@example.invalid")
        self.assertEqual(payload["opt_out_url"], "https://example.invalid/tx-opt-out")

    def test_or_narrative_becomes_fact_not_url(self):
        narrative = "Consumers may opt out " + ("by email or form. " * 40)
        rows = [
            {
                "Licensee Name": "Example Oregon Broker",
                "License Number": "OR-DATA-001",
                "Opt Out Methods": narrative,
                "Email": "not-an-email",
            }
        ]
        payload = build_payloads(rows, "OR", CHECKED)[0]
        self.assertEqual(payload["opt_out_url"], "")
        self.assertEqual(payload["privacy_email"], "")
        facts = {f["field_name"]: f for f in payload["facts"]}
        self.assertIn("opt_out_narrative", facts)
        self.assertLessEqual(len(facts["opt_out_narrative"]["summary"]), 700)
        self.assertIn("OR-DATA-001", facts["license_id"]["summary"])

    def test_missing_name_column_is_transform_error(self):
        with self.assertRaises(StateTransformError):
            build_payloads([{"Something": "x"}], "VT", CHECKED)

    def test_unknown_state_rejected(self):
        with self.assertRaises(StateTransformError):
            build_payloads([{"Name": "Example"}], "XX", CHECKED)


class StateCommandTests(TestCase):
    def write_csv(self, headers, rows):
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
        fh = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, encoding="utf-8", newline=""
        )
        fh.write(buf.getvalue())
        fh.close()
        return fh.name

    def test_dry_run_then_import_idempotent(self):
        path = self.write_csv(
            ["Data Broker Name", "Record Number"],
            [
                {"Data Broker Name": "Example Vermont Broker LLC", "Record Number": "VT-100"},
                {"Data Broker Name": "Second Example Broker", "Record Number": "VT-101"},
            ],
        )
        call_command(
            "import_state_registry", path, state="VT",
            checked_at="2026-12-26", dry_run=True,
        )
        self.assertEqual(Broker.objects.count(), 0)
        call_command(
            "import_state_registry", path, state="VT", checked_at="2026-12-26"
        )
        self.assertEqual(Broker.objects.count(), 2)
        self.assertGreater(BrokerFact.objects.count(), 0)
        call_command(
            "import_state_registry", path, state="VT", checked_at="2026-12-26"
        )
        self.assertEqual(Broker.objects.count(), 2)

"""California (CPPA) Data Broker Registry → Broker payload transform.

Source inspected 2026-12-26: https://cppa.ca.gov/data_broker_registry/registry.csv
(625 rows at inspection). Registration facts are broker-submitted data
republished by a regulator: basis is therefore ``sourced``, never
``verified``, and a filing proves nothing about whether a deletion
procedure works — channels/regions stay empty (unknown) by design.
Street addresses and phone numbers from the filing are deliberately
not imported (data minimization).
"""

import csv
import datetime
import json
import re
import tempfile
import unicodedata
from urllib.parse import urlparse

from django.core.validators import ValidationError, validate_email
from django.db import transaction

from .registry import import_brokers

SOURCE_URL = "https://cppa.ca.gov/data_broker_registry/"
SOURCE_LICENSE = "California public record (CPPA Data Broker Registry filing)"

ID_COL = "Broker ID"
NAME_COL = "Data broker name:"
DBA_COL = "Doing Business As (DBA), if applicable:"
EMAIL_COL = "Data broker primary contact email address:"
RIGHTS_URL_COL = "Data broker's primary website that contains details on how consumers can exercise their CA Consumer Privacy rights:"

COLLECT_MAP = {
    "Data broker collects personal information of minors": "minors",
    "Data broker collects consumers' account logins or numbers with security codes that grant access to third-party accounts": "account logins/security codes",
    "Data broker collects consumers' government-issued identification numbers used to verify an individual's identity": "government IDs",
    "Data broker collects consumers' citizenship data, including immigration status": "citizenship/immigration status",
    "Data broker collects consumers' union membership status": "union membership",
    "Data broker collects consumers' sexual orientation status": "sexual orientation",
    "Data broker collects consumers' gender identity and gender expression data": "gender identity/expression",
    "Data broker collects consumers' biometric data": "biometric data",
    "Data broker collects consumers' precise geolocation": "precise geolocation",
    "Data broker collects consumers' reproductive health care data:": "reproductive health care",
}

REGULATED_MAP = {
    "The data broker or any of its subsidiaries is regulated by the federal Fair Credit Reporting Act": "FCRA",
    "The data broker or any of its subsidiaries is regulated by the Gramm-Leach-Bliley Act (GLBA) and implementing regulations": "GLBA",
    "The data broker or any of its subsidiaries is regulated by the California Insurance Information and Privacy Protection Act (IIPPA)": "IIPPA",
    "The data broker or any of its subsidiaries is regulated by the California Confidentiality of Medical Information Act (CMIA)": "CMIA",
    "The data broker or any of its subsidiaries is regulated by the HIPAA privacy, security, and breach-notification rules": "HIPAA",
}

DELETE_TOTAL_COL = "Requests to delete - Total requests received"
DELETE_WHOLE_COL = "Requests to delete - Total requests received - Complied in whole"
DELETE_PART_COL = "Requests to delete - Total requests received - Complied in part"
DELETE_DENIED_COL = "Requests to delete - Total requests received - Denied"
DELETE_MEAN_COL = "Requests to delete - The number of days to respond substantively to a request to delete in 2024 - Mean"


class CppaTransformError(Exception):
    pass


def slugify_name(name):
    ascii_name = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    )
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def _valid_http_url(value):
    parsed = urlparse(value or "")
    return value if parsed.scheme in ("http", "https") and parsed.netloc else ""


def _valid_email(value):
    candidate = (value or "").split(";")[0].split(",")[0].strip()
    if not candidate:
        return ""
    try:
        validate_email(candidate)
    except ValidationError:
        return ""
    return candidate


def _fact(field_name, summary, checked_at):
    return {
        "field_name": field_name,
        "basis": "sourced",
        "summary": summary,
        "source_url": SOURCE_URL,
        "source_license": SOURCE_LICENSE,
        "checked_at": checked_at.isoformat(),
    }


def _yes_labels(row, mapping):
    return [
        label
        for col, label in mapping.items()
        if (row.get(col) or "").strip().lower() == "yes"
    ]


def _metrics_summary(row):
    total = (row.get(DELETE_TOTAL_COL) or "").strip()
    if not total:
        return ""
    whole = (row.get(DELETE_WHOLE_COL) or "").strip()
    part = (row.get(DELETE_PART_COL) or "").strip()
    denied = (row.get(DELETE_DENIED_COL) or "").strip()
    mean = (row.get(DELETE_MEAN_COL) or "").strip()
    summary = f"2024 CPPA filing reports {total} delete requests received"
    detail = []
    if whole:
        detail.append(f"{whole} complied in whole")
    if part:
        detail.append(f"{part} in part")
    if denied:
        detail.append(f"{denied} denied")
    if detail:
        summary += " (" + ", ".join(detail) + ")"
    if mean:
        summary += f"; mean {mean} days to respond"
    return summary + "."


def row_to_payload(row, checked_at, seen_slugs):
    broker_id = (row.get(ID_COL) or "").strip()
    name = (row.get(NAME_COL) or "").strip()
    if not broker_id or not name:
        raise CppaTransformError(
            f"CPPA row missing Broker ID or name (Broker ID={broker_id!r})"
        )
    base_slug = slugify_name(name) or f"broker-{broker_id}"
    slug = base_slug if base_slug not in seen_slugs else f"{base_slug}-{broker_id}"
    seen_slugs.add(slug)

    rights_url = _valid_http_url((row.get(RIGHTS_URL_COL) or "").strip())
    privacy_email = _valid_email(row.get(EMAIL_COL) or "")
    checked_iso = checked_at.isoformat()

    facts = [
        _fact(
            "california_registration",
            f"Registered in CPPA Data Broker Registry (Broker ID {broker_id}); "
            f"filing snapshot checked {checked_iso}.",
            checked_at,
        )
    ]
    if rights_url:
        facts.append(
            _fact(
                "opt_out_url",
                "CA Consumer Privacy rights page URL from CPPA filing "
                "(procedure untested — channel unknown).",
                checked_at,
            )
        )
    if privacy_email:
        facts.append(
            _fact(
                "privacy_email",
                "Primary contact email from CPPA filing.",
                checked_at,
            )
        )
    dba = (row.get(DBA_COL) or "").strip()
    if dba:
        facts.append(_fact("dba", f"DBA per CPPA filing: {dba}", checked_at))
    collected = _yes_labels(row, COLLECT_MAP)
    if collected:
        facts.append(
            _fact(
                "collects_categories",
                "CPPA filing reports collecting: " + ", ".join(collected) + ".",
                checked_at,
            )
        )
    regulated = _yes_labels(row, REGULATED_MAP)
    if regulated:
        facts.append(
            _fact(
                "regulated_frameworks",
                "Subsidiaries regulated under (per filing): "
                + ", ".join(regulated)
                + ".",
                checked_at,
            )
        )
    metrics = _metrics_summary(row)
    if metrics:
        facts.append(_fact("reported_request_metrics", metrics, checked_at))

    return {
        "slug": slug,
        "name": name,
        "category": "other",
        "regions": [],
        "privacy_email": privacy_email,
        "opt_out_url": rights_url,
        "removal_channels": [],
        "verification_notes": (
            "Imported from CPPA registry filing only; removal procedure "
            "untested (tested-outcome facts arrive with M3+)."
        ),
        "requires_identity_document": False,
        "parent_company": "",
        "source_url": SOURCE_URL,
        "source_license": SOURCE_LICENSE,
        "last_verified_at": checked_iso,
        "next_review_at": (checked_at + datetime.timedelta(days=365)).isoformat(),
        "status": "active",
        "facts": facts,
    }


def build_payloads(rows, checked_at):
    seen_slugs = set()
    return [row_to_payload(row, checked_at, seen_slugs) for row in rows]


def parse_csv_file(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        fieldnames = reader.fieldnames or []
        missing = [c for c in (ID_COL, NAME_COL) if c not in fieldnames]
        if missing:
            raise CppaTransformError(
                f"CPPA CSV missing required columns: {', '.join(missing)}"
            )
        return list(reader)


def run_import(payloads, dry_run=False):
    """Import via the atomic JSON importer; dry-run rolls everything back."""
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as fh:
        json.dump(payloads, fh)
        temp_path = fh.name
    if dry_run:
        with transaction.atomic():
            counts = import_brokers(temp_path)
            transaction.set_rollback(True)
        return counts
    return import_brokers(temp_path)

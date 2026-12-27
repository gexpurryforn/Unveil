"""JSON importers for the broker registry and jurisdiction seed data.

Hardened per final review: every record is validated before any write,
the whole import runs in one transaction (bad record ⇒ nothing lands),
updates preserve fields absent from the update file (provenance can
never be silently wiped), and creating a broker requires provenance
(source_url + source_license).
"""

import datetime
import json
import re
from urllib.parse import urlparse

from django.core.validators import ValidationError, validate_email
from django.db import transaction

from .models import Broker, BrokerFact, Jurisdiction


class RegistryError(Exception):
    pass


_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,15}")
_CATEGORIES = {choice for choice, _label in Broker.CATEGORY_CHOICES}


def _load_records(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistryError(f"cannot read registry file: {path}") from exc
    if not isinstance(data, list):
        raise RegistryError("registry file must contain a JSON list")
    return data


def _require(record, field, label):
    value = record.get(field)
    if not value or (isinstance(value, str) and not value.strip()):
        raise RegistryError(f"{label} record missing required field: {field}")
    return value


def _check_duplicates(records, key, label):
    seen = set()
    for record in records:
        value = record.get(key) if isinstance(record, dict) else None
        if value in seen:
            raise RegistryError(f"duplicate {key} in {label} file: {value}")
        seen.add(value)


def _check_url(value, field, label):
    if value in (None, ""):
        return
    parsed = urlparse(str(value))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise RegistryError(f"{label} record has invalid {field}: {value!r}")


def _check_days(value, field, label):
    if value is None:
        return
    if type(value) is not int or value < 0:
        raise RegistryError(f"{label} record has invalid {field}: {value!r}")


def _check_date(value, field, label):
    if value in (None, ""):
        return
    try:
        datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise RegistryError(f"{label} record has invalid {field}: {value!r}") from exc


def review_status(next_review_at, today=None):
    """Freshness bucket for a record's next_review_at date."""
    if next_review_at is None:
        return "unknown"
    today = today or datetime.date.today()
    if next_review_at < today:
        return "overdue"
    if next_review_at == today:
        return "due_today"
    return "current"


def _validate_jurisdiction(record):
    if not isinstance(record, dict):
        raise RegistryError("jurisdiction record must be a JSON object")
    code = _require(record, "code", "jurisdiction")
    _require(record, "name", "jurisdiction")
    _require(record, "law_name", "jurisdiction")
    if not _CODE_RE.fullmatch(str(code)):
        raise RegistryError(f"jurisdiction record has invalid code: {code!r}")
    _check_days(record.get("deadline_days"), "deadline_days", "jurisdiction")
    _check_days(record.get("extension_days"), "extension_days", "jurisdiction")
    if "deadline_unit" in record and record["deadline_unit"] not in (
        "calendar",
        "working",
    ):
        raise RegistryError(
            f"jurisdiction record has invalid deadline_unit: {record['deadline_unit']!r}"
        )
    _check_url(record.get("citation_url"), "citation_url", "jurisdiction")
    _check_date(record.get("verified_at"), "verified_at", "jurisdiction")
    _check_date(record.get("next_review_at"), "next_review_at", "jurisdiction")
    if "holiday_calendar" in record and record["holiday_calendar"] not in ("", "NZ"):
        raise RegistryError(
            f"jurisdiction record has invalid holiday_calendar: {record['holiday_calendar']!r}"
        )


_FACT_BASES = {"verified", "sourced", "tested", "inferred", "unknown"}
_FACT_FIELD_RE = re.compile(r"[a-z][a-z0-9_]*")


def _validate_fact(fact, slug):
    if not isinstance(fact, dict):
        raise RegistryError(f"broker {slug} fact must be a JSON object")
    field_name = fact.get("field_name") or fact.get("field")
    if not field_name or not _FACT_FIELD_RE.fullmatch(str(field_name)):
        raise RegistryError(f"broker {slug} fact has invalid field: {field_name!r}")
    if fact.get("basis") not in _FACT_BASES:
        raise RegistryError(
            f"broker {slug} fact has invalid basis: {fact.get('basis')!r}"
        )
    _require(fact, "summary", f"broker {slug} fact")
    _check_url(fact.get("source_url"), "source_url", f"broker {slug} fact")
    if fact.get("checked_at"):
        import datetime

        try:
            datetime.date.fromisoformat(str(fact["checked_at"]))
        except ValueError as exc:
            raise RegistryError(
                f"broker {slug} fact has invalid checked_at: {fact['checked_at']!r}"
            ) from exc


def _validate_broker(record):
    if not isinstance(record, dict):
        raise RegistryError("broker record must be a JSON object")
    slug = _require(record, "slug", "broker")
    _require(record, "name", "broker")
    if not _SLUG_RE.fullmatch(str(slug)):
        raise RegistryError(f"broker record has invalid slug: {slug!r}")
    if "category" in record and record["category"] not in _CATEGORIES:
        raise RegistryError(f"broker record has invalid category: {record['category']!r}")
    if record.get("privacy_email"):
        try:
            validate_email(record["privacy_email"])
        except ValidationError as exc:
            raise RegistryError(
                f"broker record has invalid privacy_email: {record['privacy_email']!r}"
            ) from exc
    _check_url(record.get("opt_out_url"), "opt_out_url", "broker")
    _check_url(record.get("source_url"), "source_url", "broker")
    _check_date(record.get("last_verified_at"), "last_verified_at", "broker")
    _check_date(record.get("next_review_at"), "next_review_at", "broker")
    for field in ("regions",):
        if field in record and record[field] is not None:
            value = record[field]
            if not isinstance(value, list) or not all(
                isinstance(item, str) for item in value
            ):
                raise RegistryError(f"broker record has invalid {field}: {value!r}")
    _validate_submission_channels(record.get("submission_channels"), slug)
    if "facts" in record:
        facts = record["facts"]
        if not isinstance(facts, list):
            raise RegistryError(f"broker {slug} facts must be a list")
        for fact in facts:
            _validate_fact(fact, slug)


def _validate_submission_channels(channels, slug):
    if channels is None:
        return
    if not isinstance(channels, list):
        raise RegistryError(
            f"broker {slug} record has invalid submission_channels: {channels!r}"
        )
    for entry in channels:
        if not isinstance(entry, dict):
            raise RegistryError(
                f"broker {slug} submission_channels entry must be an object: {entry!r}"
            )
        channel = entry.get("channel")
        if channel not in {"email", "web_form", "api", "manual"}:
            raise RegistryError(
                f"broker {slug} submission_channels has invalid channel: {channel!r}"
            )
        if channel in ("email", "web_form", "api"):
            value = entry.get("value") or ""
            if not str(value).strip():
                raise RegistryError(
                    f"broker {slug} submission_channels channel {channel} "
                    f"needs a non-empty value"
                )
        if entry.get("basis") not in _FACT_BASES:
            raise RegistryError(
                f"broker {slug} submission_channels entry has invalid basis: "
                f"{entry.get('basis')!r}"
            )


JURISDICTION_FIELDS = [
    "name",
    "law_name",
    "deadline_days",
    "extension_days",
    "deadline_unit",
    "citation_url",
    "notes",
    "verified_at",
    "next_review_at",
    "holiday_calendar",
]

BROKER_FIELDS = [
    "name",
    "category",
    "regions",
    "privacy_email",
    "opt_out_url",
    "submission_channels",
    "verification_notes",
    "requires_identity_document",
    "parent_company",
    "source_url",
    "source_license",
    "last_verified_at",
    "next_review_at",
    "status",
]


def import_jurisdictions(path):
    records = _load_records(path)
    _check_duplicates(records, "code", "jurisdiction")
    for record in records:
        _validate_jurisdiction(record)
    created = updated = 0
    with transaction.atomic():
        for record in records:
            defaults = {
                f: record[f] for f in JURISDICTION_FIELDS if f in record
            }
            if "verified_at" in defaults:
                defaults["verified_at"] = defaults["verified_at"] or None
            if "next_review_at" in defaults:
                defaults["next_review_at"] = defaults["next_review_at"] or None
            _, was_created = Jurisdiction.objects.update_or_create(
                code=record["code"], defaults=defaults
            )
            if was_created:
                created += 1
            else:
                updated += 1
    return created, updated


def import_brokers(path):
    records = _load_records(path)
    _check_duplicates(records, "slug", "broker")
    for record in records:
        _validate_broker(record)
    existing_slugs = set(
        Broker.objects.filter(slug__in=[r["slug"] for r in records]).values_list(
            "slug", flat=True
        )
    )
    for record in records:
        if record["slug"] not in existing_slugs and not (
            record.get("source_url") and record.get("source_license")
        ):
            raise RegistryError(
                "broker record missing provenance "
                f"(source_url/source_license required on create): {record['slug']}"
            )
    created = updated = 0
    with transaction.atomic():
        for record in records:
            defaults = {f: record[f] for f in BROKER_FIELDS if f in record}
            if "regions" in defaults:
                defaults["regions"] = defaults["regions"] or []
            if "submission_channels" in defaults:
                defaults["submission_channels"] = (
                    defaults["submission_channels"] or []
                )
            if "requires_identity_document" in defaults:
                val = defaults["requires_identity_document"]
                if val is not None and not isinstance(val, bool):
                    raise RegistryError(
                        f"broker {record['slug']} has invalid "
                        f"requires_identity_document: {val!r}"
                    )
            if "status" in defaults:
                defaults["status"] = defaults["status"] or "active"
            if "last_verified_at" in defaults:
                defaults["last_verified_at"] = defaults["last_verified_at"] or None
            if "next_review_at" in defaults:
                defaults["next_review_at"] = defaults["next_review_at"] or None
            broker_obj, was_created = Broker.objects.update_or_create(
                slug=record["slug"], defaults=defaults
            )
            if "facts" in record:
                # Facts present ⇒ replace wholesale (idempotent re-import);
                # facts absent ⇒ existing facts preserved (partial update).
                broker_obj.facts.all().delete()
                BrokerFact.objects.bulk_create(
                    BrokerFact(
                        broker=broker_obj,
                        field_name=fact.get("field_name") or fact.get("field"),
                        basis=fact["basis"],
                        summary=fact["summary"],
                        source_url=fact.get("source_url", ""),
                        source_license=fact.get("source_license", ""),
                        checked_at=fact.get("checked_at") or None,
                        notes=fact.get("notes", ""),
                    )
                    for fact in record["facts"]
                )
            if was_created:
                created += 1
            else:
                updated += 1
    return created, updated

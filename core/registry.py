"""JSON importers for the broker registry and jurisdiction seed data.

Hardened per final review: every record is validated before any write,
the whole import runs in one transaction (bad record ⇒ nothing lands),
updates preserve fields absent from the update file (provenance can
never be silently wiped), and creating a broker requires provenance
(source_url + source_license).
"""

import json
import re
from urllib.parse import urlparse

from django.core.validators import ValidationError, validate_email
from django.db import transaction

from .models import Broker, Jurisdiction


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
    _check_url(record.get("citation_url"), "citation_url", "jurisdiction")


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
    for field in ("regions", "removal_channels"):
        if field in record and record[field] is not None:
            value = record[field]
            if not isinstance(value, list) or not all(
                isinstance(item, str) for item in value
            ):
                raise RegistryError(f"broker record has invalid {field}: {value!r}")
    if "requires_identity_document" in record and not isinstance(
        record["requires_identity_document"], bool
    ):
        raise RegistryError("broker record has invalid requires_identity_document")


JURISDICTION_FIELDS = [
    "name",
    "law_name",
    "deadline_days",
    "extension_days",
    "citation_url",
    "notes",
    "verified_at",
]

BROKER_FIELDS = [
    "name",
    "category",
    "regions",
    "privacy_email",
    "opt_out_url",
    "removal_channels",
    "verification_notes",
    "requires_identity_document",
    "parent_company",
    "source_url",
    "source_license",
    "last_verified_at",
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
            if "removal_channels" in defaults:
                defaults["removal_channels"] = defaults["removal_channels"] or []
            if "requires_identity_document" in defaults:
                defaults["requires_identity_document"] = bool(
                    defaults["requires_identity_document"]
                )
            if "status" in defaults:
                defaults["status"] = defaults["status"] or "active"
            if "last_verified_at" in defaults:
                defaults["last_verified_at"] = defaults["last_verified_at"] or None
            _, was_created = Broker.objects.update_or_create(
                slug=record["slug"], defaults=defaults
            )
            if was_created:
                created += 1
            else:
                updated += 1
    return created, updated

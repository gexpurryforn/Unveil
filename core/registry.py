"""JSON importers for the broker registry and jurisdiction seed data.

Imports are idempotent (create-or-update by natural key) and fail loudly
on malformed records instead of silently dropping them.
"""

import json

from .models import Broker, Jurisdiction


class RegistryError(Exception):
    pass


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
        value = record.get(key)
        if value in seen:
            raise RegistryError(f"duplicate {key} in {label} file: {value}")
        seen.add(value)


def import_jurisdictions(path):
    records = _load_records(path)
    _check_duplicates(records, "code", "jurisdiction")
    created = updated = 0
    for record in records:
        code = _require(record, "code", "jurisdiction")
        _require(record, "name", "jurisdiction")
        _require(record, "law_name", "jurisdiction")
        _, was_created = Jurisdiction.objects.update_or_create(
            code=code,
            defaults={
                "name": record["name"],
                "law_name": record["law_name"],
                "deadline_days": record.get("deadline_days"),
                "extension_days": record.get("extension_days"),
                "citation_url": record.get("citation_url", ""),
                "notes": record.get("notes", ""),
                "verified_at": record.get("verified_at") or None,
            },
        )
        if was_created:
            created += 1
        else:
            updated += 1
    return created, updated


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


def import_brokers(path):
    records = _load_records(path)
    _check_duplicates(records, "slug", "broker")
    created = updated = 0
    for record in records:
        slug = _require(record, "slug", "broker")
        _require(record, "name", "broker")
        defaults = {f: record.get(f) for f in BROKER_FIELDS}
        defaults["category"] = defaults["category"] or "other"
        defaults["regions"] = defaults["regions"] or []
        defaults["removal_channels"] = defaults["removal_channels"] or []
        defaults["requires_identity_document"] = bool(
            defaults["requires_identity_document"]
        )
        defaults["privacy_email"] = defaults["privacy_email"] or ""
        defaults["opt_out_url"] = defaults["opt_out_url"] or ""
        defaults["verification_notes"] = defaults["verification_notes"] or ""
        defaults["parent_company"] = defaults["parent_company"] or ""
        defaults["source_url"] = defaults["source_url"] or ""
        defaults["source_license"] = defaults["source_license"] or ""
        defaults["last_verified_at"] = defaults["last_verified_at"] or None
        defaults["status"] = defaults["status"] or "active"
        _, was_created = Broker.objects.update_or_create(
            slug=slug, defaults=defaults
        )
        if was_created:
            created += 1
        else:
            updated += 1
    return created, updated

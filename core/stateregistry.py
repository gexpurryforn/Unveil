"""Operator-exported state registry CSV → Broker payloads (VT/TX/OR).

Research disposition (2026-12-26, see docs/research/m2-sources.md):
none of VT/TX/OR publishes a confirmed free bulk download that could
be verified from primary inspection — VT's search is CAPTCHA/login
gated for bulk data, TX's registry is an interactive Appian portal
(JS shell only server-side), OR's licensee search is a postback
system. Scraping those is out of scope. Instead, an operator exports
results through the official portal and imports the file here.

Contract: only fields each portal actually displays are mapped
(name, contact email, opt-out URL/narrative, website, registry ID,
filing status). Everything imported is basis ``sourced``; channels
and regions stay empty (unknown) — listing in a state registry never
implies a tested deletion procedure. Street addresses are ignored.
"""

import csv
import datetime
import re

from .cpparegistry import _valid_email, _valid_http_url, run_import, slugify_name

STATES = {
    "VT": (
        "Vermont",
        "https://sos.vermont.gov/corporations/other-services/data-brokers/",
        "https://bizfilings.vermont.gov/databrokersearch/Search",
    ),
    "TX": (
        "Texas",
        "https://www.sos.texas.gov/statdoc/data-brokers.shtml",
        "https://texas-sos.appianportalsgov.com/data-broker-registry",
    ),
    "OR": (
        "Oregon",
        "https://dfr.oregon.gov/business/licensing/data-broker-registry/pages/index.aspx",
        "https://ordcbs.mylicense.com/Verification/Search.aspx?facility=Y",
    ),
}

ALIASES = {
    "name": {
        "name", "brokername", "databrokername", "licenseename",
        "entityname", "businessname", "organizationname", "companyname",
        "registrantname", "databroker",
    },
    "email": {
        "email", "emailaddress", "contactemail", "contactemailaddress",
        "primarycontactemailaddress", "privacyemail",
        "databrokerprimarycontactemailaddress",
    },
    "opt_out": {
        "optouturl", "optoutlink", "optoutpage", "optoutinformation",
        "optoutinfo", "optoutmethods", "rightsurl",
        "consumerprivacyrightsurl", "dataprivacyrightsurl",
    },
    "website": {
        "website", "primarywebsite", "databrokerprimarywebsite",
        "webaddress", "url", "homepage",
    },
    "broker_id": {
        "brokerid", "recordnumber", "licensenumber", "licenseid",
        "registrationnumber", "entityid", "licenseno", "recordno",
    },
    "status": {
        "filingstatus", "licensestatus", "status", "registrationstatus",
    },
}


class StateTransformError(Exception):
    pass


def _norm_header(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _canonical(row):
    canon = {}
    normalized = {_norm_header(k): v for k, v in row.items() if k}
    for target, aliases in ALIASES.items():
        for alias in aliases:
            if alias in normalized and target not in canon:
                canon[target] = normalized[alias]
                break
    return canon


def _fact(field_name, summary, source_url, source_license, checked_at):
    return {
        "field_name": field_name,
        "basis": "sourced",
        "summary": summary,
        "source_url": source_url,
        "source_license": source_license,
        "checked_at": checked_at.isoformat(),
    }


def build_payloads(rows, state_code, checked_at):
    state_code = (state_code or "").upper()
    if state_code not in STATES:
        raise StateTransformError(
            f"unsupported state {state_code!r}; expected one of {sorted(STATES)}"
        )
    state_name, landing_url, search_url = STATES[state_code]
    source_license = (
        f"{state_name} official registry (operator-exported snapshot); "
        "republication terms per source site"
    )
    seen_slugs = set()
    payloads = []
    for row_number, row in enumerate(rows, start=2):
        canon = _canonical(row)
        name = (canon.get("name") or "").strip()
        if not name:
            raise StateTransformError(f"row {row_number}: missing broker name")
        broker_id = (canon.get("broker_id") or "").strip()
        base_slug = slugify_name(name) or f"broker-row{row_number}"
        slug = base_slug
        if slug in seen_slugs:
            slug = f"{base_slug}-{broker_id or row_number}"
        seen_slugs.add(slug)

        privacy_email = _valid_email(canon.get("email") or "")
        opt_out_raw = (canon.get("opt_out") or "").strip()
        opt_out_url = _valid_http_url(opt_out_raw)
        website = _valid_http_url((canon.get("website") or "").strip())
        status_text = (canon.get("status") or "").strip()

        facts = [
            _fact(
                f"{state_code.lower()}_registration",
                f"Listed in {state_name} official data broker registry "
                f"search (operator snapshot checked {checked_at.isoformat()}).",
                search_url,
                source_license,
                checked_at,
            )
        ]
        if broker_id:
            facts.append(
                _fact(
                    "license_id",
                    f"{state_name} registry/license identifier: {broker_id}",
                    search_url,
                    source_license,
                    checked_at,
                )
            )
        if opt_out_url:
            facts.append(
                _fact(
                    "opt_out_url",
                    f"Opt-out/privacy-rights URL from {state_name} registry "
                    "export (procedure untested — channel unknown).",
                    search_url,
                    source_license,
                    checked_at,
                )
            )
        elif opt_out_raw:
            facts.append(
                _fact(
                    "opt_out_narrative",
                    f"Opt-out methods narrative from {state_name} filing: "
                    f"{opt_out_raw[:600]}",
                    search_url,
                    source_license,
                    checked_at,
                )
            )
        if privacy_email:
            facts.append(
                _fact(
                    "privacy_email",
                    f"Contact email from {state_name} registry export.",
                    search_url,
                    source_license,
                    checked_at,
                )
            )
        if website:
            facts.append(
                _fact(
                    "website",
                    f"Primary website from {state_name} registry export.",
                    search_url,
                    source_license,
                    checked_at,
                )
            )
        if status_text:
            facts.append(
                _fact(
                    "registration_status",
                    f"Status per {state_name} registry export: {status_text}",
                    search_url,
                    source_license,
                    checked_at,
                )
            )

        payloads.append(
            {
                "slug": slug,
                "name": name,
                "category": "other",
                "regions": [],
                "privacy_email": privacy_email,
                "opt_out_url": opt_out_url,
                "removal_channels": [],
                "verification_notes": (
                    f"Imported from {state_name} official registry operator "
                    "export only; removal procedure untested."
                ),
                "requires_identity_document": False,
                "parent_company": "",
                "source_url": landing_url,
                "source_license": source_license,
                "last_verified_at": checked_at.isoformat(),
                "next_review_at": (
                    checked_at + datetime.timedelta(days=365)
                ).isoformat(),
                "status": "active",
                "facts": facts,
            }
        )
    return payloads


def parse_csv_file(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = {_norm_header(h) for h in (reader.fieldnames or [])}
        if not (headers & ALIASES["name"]):
            raise StateTransformError(
                "no recognized broker-name column; expected one of: "
                + ", ".join(sorted(ALIASES["name"]))
            )
        return list(reader)


__all__ = [
    "STATES",
    "StateTransformError",
    "build_payloads",
    "parse_csv_file",
    "run_import",
]

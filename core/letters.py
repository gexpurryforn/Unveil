"""Deletion-request letter builder (M3 building block — no sending).

Builds plain-text email subject/body from an identity payload with
explicit, minimal disclosure: only fields the caller lists are
included (Kanary/optout lesson: send each broker only what matching
requires). Legal periods are cited only when the jurisdiction row
actually sources a deadline. Representative claims require an
authority summary — never assumed. This module never sends anything;
submission stays behind the lifecycle APPROVED gate (M3 send loop).
"""

FIELD_LABELS = {
    "legal_name": "Full legal name",
    "aliases": "Other names/aliases used",
    "emails": "Email address(es)",
    "phones": "Phone number(s)",
    "addresses": "Address(es)",
    "date_of_birth": "Date of birth",
}


def _format_value(key, value):
    if isinstance(value, (list, tuple)):
        return "; ".join(str(item) for item in value)
    return str(value)


def build_deletion_email(
    *,
    profile_payload,
    broker_name,
    jurisdiction,
    disclose_fields,
    representative_name=None,
    representative_authority_summary=None,
):
    if not disclose_fields:
        raise ValueError("disclose_fields must list at least one field")
    if representative_name and not representative_authority_summary:
        raise ValueError(
            "representative_authority_summary is required when "
            "representative_name is given"
        )
    missing = [f for f in disclose_fields if f not in profile_payload]
    if missing:
        raise ValueError(
            "profile payload missing requested fields: " + ", ".join(missing)
        )

    subject = f"Personal data deletion request — {broker_name}"
    law_name = getattr(jurisdiction, "law_name", "") or ""
    deadline_days = getattr(jurisdiction, "deadline_days", None)
    deadline_unit = getattr(jurisdiction, "deadline_unit", "calendar") or "calendar"

    lines = [
        f"To {broker_name}:",
        "",
        "I request deletion/erasure of my personal data held by you, "
        "including sale/sharing of that data.",
    ]
    if law_name:
        lines.append(
            f"This request is made in connection with: {law_name}."
        )
    if deadline_days:
        unit_word = "working days" if deadline_unit == "working" else "days"
        lines.append(
            f"Please complete this request within the applicable period "
            f"of {deadline_days} {unit_word} and confirm completion."
        )
    if representative_name:
        lines.append(
            f"I submit this request as authorized representative of the "
            f"data subject. Authority: {representative_authority_summary}"
        )
    lines.append("")
    lines.append("Information to identify my records (only what is needed "
                 "to locate them):")
    for field in disclose_fields:
        label = FIELD_LABELS.get(field, field)
        lines.append(f"- {label}: {_format_value(field, profile_payload[field])}")
    lines.append("")
    lines.append(
        "Please use this information only to process this request, and "
        "confirm when deletion is complete or explain any exception relied on."
    )
    if "legal_name" in disclose_fields:
        lines.append("")
        lines.append(profile_payload["legal_name"])
    return subject, "\n".join(lines)

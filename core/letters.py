"""Deletion-request letter builder (M3 building block — no sending).

Builds plain-text email subject/body from an identity payload with
explicit, minimal disclosure: only fields the caller lists are
included (Kanary/optout lesson: send each broker only what matching
requires). Legal periods are cited only when the jurisdiction row
actually sources a deadline. Representative claims require an
authority summary — never assumed. This module never sends anything;
submission stays behind the lifecycle APPROVED gate (M3 send loop).

M6 additions (purely additive — default output is byte-identical):
``format_disclosure_block`` renders the disclosure lines standalone
(broker workflows reuse them with their own labels), and
``build_deletion_email(..., extra_lines=...)`` inserts broker-specific
framing lines (legal citations, sourced periods) between the legal/
deadline block and the disclosure intro.
"""

FIELD_LABELS = {
    "legal_name": "Full legal name",
    "aliases": "Other names/aliases used",
    "emails": "Email address(es)",
    "phones": "Phone number(s)",
    "addresses": "Address(es)",
    "date_of_birth": "Date of birth",
}

# Canonical default disclosure fields (M9 S-1) — the historical
# scheduler/CLI set; `aliases` is intentionally excluded (never sent
# via the job path). The plan actually used per send is derived at
# AUTHORIZATION time from populated payload fields and stamped into
# the job payload; this tuple is only the fallback for legacy jobs
# queued before that stamp existed.
DEFAULT_DISCLOSURE_FIELDS = (
    "legal_name",
    "emails",
    "phones",
    "addresses",
    "date_of_birth",
)


def _format_value(key, value):
    if isinstance(value, (list, tuple)):
        return "; ".join(str(item) for item in value)
    return str(value)


def format_disclosure_block(disclose_fields, profile_payload, labels=None):
    """Render the "- Label: value" disclosure lines for ``disclose_fields``.

    Only the listed fields are rendered; callers must pass the approved
    subset (minimization is enforced upstream, in the disclosure plan).
    ``labels`` overrides ``FIELD_LABELS`` per field (unknown keys fall
    back to the raw field name).
    """
    labels = FIELD_LABELS if labels is None else labels
    return [
        f"- {labels.get(field, field)}: "
        f"{_format_value(field, profile_payload[field])}"
        for field in disclose_fields
    ]


def build_deletion_email(
    *,
    profile_payload,
    broker_name,
    jurisdiction,
    disclose_fields,
    representative_name=None,
    representative_authority_summary=None,
    extra_lines=None,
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
    if extra_lines:
        lines.extend(extra_lines)
    lines.append("")
    lines.append("Information to identify my records (only what is needed "
                 "to locate them):")
    lines.extend(format_disclosure_block(disclose_fields, profile_payload))
    lines.append("")
    lines.append(
        "Please use this information only to process this request, and "
        "confirm when deletion is complete or explain any exception relied on."
    )
    if "legal_name" in disclose_fields:
        lines.append("")
        lines.append(profile_payload["legal_name"])
    return subject, "\n".join(lines)

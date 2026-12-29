"""Bangladesh Whitepages (BD) email workflow (M6).

Why an email workflow exists for this broker
--------------------------------------------
Bangladesh Whitepages' official privacy policy ("Your Rights") documents
access, correction, **deletion** ("subject to any legal obligations we may
have to retain it"), opt-out of communications and portability, and routes
exercise of those rights to the Contact section: "To exercise any of these
rights, please contact us using the details in the Contact section below" —
``privacy@bangladeshwhitepages.com``. The policy states rights requests are
answered within 30 days.

Evidence (docs/research/m6-broker-procedures.md §4; official pages
accessed 2026-12-29):
- Privacy policy: https://www.whitepagesbd.com/privacy
  ("Your Rights": access/correction/deletion/portability; "respond within
  30 days"; retention-obligation caveat).
- Contact page: https://www.whitepagesbd.com/contact
  (privacy@bangladeshwhitepages.com; general/admin addresses).

Honesty notes
-------------
- The service is community/volunteer-run: slower and less formal than a
  commercial broker, and deletion is subject to retention obligations.
  Both are recorded in ``limitations``, not worked around.
- The letter cites the broker's own rights policy and asks for written
  confirmation within the stated 30-day window (a sourced figure).
"""

from .base import BrokerEmailWorkflow, register_workflow


class BangladeshWhitepagesWorkflow(BrokerEmailWorkflow):
    """Deletion request to Bangladesh Whitepages under its own rights policy."""

    slug = "bangladesh-whitepages"
    language = "en"
    request_kind = "privacy_deletion"

    # Listing identification: name + the phone/email published about the
    # subject (the policy's rights requests are matched on these).
    required_fields = ("legal_name",)
    preferred_fields = ("phones", "emails", "addresses")

    # Generic subject is acceptable here — no override (per plan).
    subject_override = ""

    extra_lines = (
        "Your privacy policy ('Your Rights') states that I may request "
        "access to, correction of, and deletion of my personal data, "
        "subject to any legal obligations you may have to retain it. I "
        "request deletion of my personal data held by Bangladesh "
        "Whitepages.",
        "Please confirm in writing when the deletion is complete, or "
        "explain any retention obligation relied on. Your policy states "
        "that rights requests are addressed within 30 days.",
    )

    expected_period = (
        "≤30 days (official privacy policy); volunteer-run, may take "
        "several days"
    )

    limitations = (
        "Deletion is subject to any legal obligations Bangladesh "
        "Whitepages may have to retain data. The service is "
        "community/volunteer-run, so responses may be slower and less "
        "formal than a commercial broker's, and the policy cites no legal "
        "framework beyond its own terms."
    )

    evidence_sources = (
        ("https://www.whitepagesbd.com/privacy", "2026-12-29"),
        ("https://www.whitepagesbd.com/contact", "2026-12-29"),
    )


register_workflow(BangladeshWhitepagesWorkflow())
"""Whitepages (US) CCPA email workflow (M6).

Why an email workflow exists for this broker
--------------------------------------------
Whitepages' official Consumer Privacy Rights page documents an email
route for California residents: "you may exercise your right under the
CCPA to request deletion of your non-publicly available information by
submitting an email to privacyrequest@whitepages.com" (reply "up to two
business days"). The same page is the route for opting out of the sale /
sharing of personal information.

The listing itself is public information, so the documented levers are
the §1798.105 deletion right (non-public data) and the §1798.120
opt-out of sale/sharing — not a claim that a public record is "removed".

Evidence (docs/research/m6-broker-procedures.md §3; official pages
accessed 2026-12-29):
- Consumer Privacy Rights: https://www.whitepages.com/privacy/consumer-rights
  (privacyrequest@whitepages.com; CCPA §1798.105 deletion + exceptions;
  "up to two business days"; agent verification).
- Suppression tool: https://www.whitepages.com/suppression-requests
  (listing URL → phone verification via automated call with a four-digit
  code; "endeavors to make changes within 72 hours").

Honesty notes
-------------
- The automated suppression tool requires phone verification, so it is
  manual-only; Unveil does not automate it. The email route is what this
  workflow uses.
- The letter cites §1798.105 + §1798.120 and asks for written
  confirmation; it notes Whitepages may request the listing URL or
  additional identity information. No deadline is hard-coded in the
  letter; the sourced period lives in ``expected_period``.
- Limitation recorded: the listing is public information — the
  sale/sharing opt-out + non-public deletion are the levers; public
  records (property, street address, criminal) are statutory exceptions.
"""

from .base import BrokerEmailWorkflow, register_workflow


class WhitepagesWorkflow(BrokerEmailWorkflow):
    """CCPA deletion + opt-out-of-sale/sharing request by email."""

    slug = "whitepages"
    language = "en"
    request_kind = "ccpa_opt_out_deletion"

    # The email route needs identifying details; practically name + the
    # listing's location. Whitepages may ask for the listing URL to match.
    required_fields = ("legal_name",)
    preferred_fields = ("addresses",)

    subject_override = (
        "CCPA opt-out (sale/sharing) and deletion request — {broker_name}"
    )

    extra_lines = (
        "I am a California resident. Pursuant to Cal. Civ. Code "
        "§1798.105, I request deletion of the non-publicly available "
        "personal information Whitepages holds about me, and pursuant to "
        "Cal. Civ. Code §1798.120, I opt out of the sale/sharing of my "
        "personal information.",
        "Please confirm in writing when the deletion and the opt-out are "
        "complete. I understand Whitepages may ask for my listing URL or "
        "additional information to verify my identity and locate my "
        "record.",
    )

    expected_period = (
        "reply up to two business days (official consumer-rights page); "
        "tool route 72h"
    )

    limitations = (
        "The listing itself is public information; the documented levers "
        "are opt-out of sale/sharing and deletion of non-public data "
        "(public records such as property, street address and criminal "
        "records are statutory exceptions). The automated suppression "
        "tool requires phone verification (an automated call with a "
        "four-digit code), so it is manual-only; Unveil does not automate "
        "it."
    )

    evidence_sources = (
        ("https://www.whitepages.com/privacy/consumer-rights", "2026-12-29"),
        ("https://www.whitepages.com/suppression-requests", "2026-12-29"),
    )


register_workflow(WhitepagesWorkflow())
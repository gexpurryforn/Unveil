"""192.com (GB) UK GDPR email workflow (M6).

Why an email workflow exists for this broker
--------------------------------------------
192.com's Privacy Notice §5 documents email removal as first-class: "We
publish the data described in Section 3 on the basis of our Legitimate
Interests, so You have the right to object to it at any time. We treat an
objection as a request to remove Your record. Anyone can have their
details removed from 192.com free of charge, using our online removal
form **or by contacting us by email or post**." The published address is
``feedback@192.com`` (Privacy Notice §5, Terms §16, contact page).

Because the processing basis is Legitimate Interests, the documented lever
is the Article 21 UK GDPR objection (treated by 192.com as a removal
request), backed by the Article 17 erasure right.

Evidence (docs/research/m6-broker-procedures.md §2; official pages
accessed 2026-12-29):
- Privacy Notice §5: https://www.192.com/misc/privacy-policy
  (objection/removal, "email or post", suppression file, "within 2
  working days", retention of "removal requests made by email").
- Removal form: https://www.192.com/c01/new-request
  (name + postcode + controlled email; confirmation link; up to five
  further inhabitants; one form per name+address; immediate family only;
  suppression file; "usually effected within 24 hours").

Honesty notes
-------------
- The letter cites Article 21 (objection) + Article 17 (erasure) and asks
  for suppression-file addition + written confirmation. It does NOT
  hard-code a deadline; the sourced period ("usually ≤2 working days",
  "24h for confirmed web-form requests") lives in ``expected_period``.
- Limitations recorded, not worked around: immediate-family-only rule;
  electoral roll + Companies House are upstream sources needing separate
  opt-outs; 192.com may ask for reasonable proof of identity.
"""

from .base import BrokerEmailWorkflow, register_workflow


class OneNineTwoComWorkflow(BrokerEmailWorkflow):
    """UK GDPR objection + erasure request to 192.com by email."""

    slug = "192-com"
    language = "en"
    request_kind = "uk_gdpr_objection_removal"

    # 192.com matches on name + full postcode (the removal form's fields);
    # the email route needs identifying details. Address carries the
    # postcode, so name + address is the matching set.
    required_fields = ("legal_name",)
    preferred_fields = ("addresses",)

    subject_override = "UK GDPR objection and removal request — {broker_name}"

    extra_lines = (
        "192.com publishes personal data on the basis of its Legitimate "
        "Interests. I therefore object, under Article 21 UK GDPR, to the "
        "processing of my personal data by 192.com, which your Privacy "
        "Notice treats as a request to remove my record, and I request "
        "erasure of my records under Article 17 UK GDPR.",
        "Please add my name and postcode to your suppression file so my "
        "record is not republished from refreshed supplier data, and "
        "confirm in writing when the removal is complete.",
        "My record is identified by my name and full postcode. I "
        "understand that one request covers one name-and-address "
        "combination, and that you may ask for reasonable proof of my "
        "identity before acting on this request.",
    )

    expected_period = (
        "usually ≤2 working days (official Privacy Notice §5; 24h for "
        "confirmed web-form requests)"
    )

    limitations = (
        "Requests are accepted only for the subject or immediate family. "
        "The electoral roll and Companies House are upstream sources that "
        "may require separate opt-outs. 192.com may ask for reasonable "
        "proof of identity before dealing with a request."
    )

    evidence_sources = (
        ("https://www.192.com/misc/privacy-policy", "2026-12-29"),
        ("https://www.192.com/c01/new-request", "2026-12-29"),
    )


register_workflow(OneNineTwoComWorkflow())
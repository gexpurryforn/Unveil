"""Amar Porichoy (BD) email workflow (M6).

Why an email workflow exists for this broker
--------------------------------------------
Amar Porichoy's official contact page documents a privacy contact:
"Questions, help with verification or a privacy concern: reach us the way
you like" — ``amarporichoyinfo@gmail.com`` — with "We reply within 24
hours". The website also documents a self-service account/profile deletion
route at ``amarporicoy.com/delete-account`` ("Delete your account. Remove
your profiles and data at any time."), which requires account login.

Evidence (docs/research/m6-broker-procedures.md §5; official pages
accessed 2026-12-29):
- Contact page: https://amarporicoy.com/contact
  (amarporichoyinfo@gmail.com; "We reply within 24 hours"; "Privacy or my
  number" enquiry type).
- Delete-account page: https://amarporicoy.com/delete-account
  (self-service deletion after login; "Remove your profiles and data at
  any time").

Honesty notes
-------------
- No explicit data-subject-rights wording is published: the email is a
  documented *privacy contact*, not a codified erasure procedure. The
  letter is therefore framed as a privacy/deletion request that references
  the broker's own delete-account page, and that nuance is recorded in
  ``limitations`` — not overstated as a statutory right.
- The self-service route requires account login, so it is manual-assist;
  Unveil does not automate it.
"""

from .base import BrokerEmailWorkflow, register_workflow


class AmarPorichoyWorkflow(BrokerEmailWorkflow):
    """Privacy/deletion request to Amar Porichoy's documented contact."""

    slug = "amar-porichoy"
    language = "en"
    request_kind = "privacy_deletion"

    # Account identification: registered phone/email + name as listed.
    required_fields = ("legal_name",)
    preferred_fields = ("phones", "emails")

    subject_override = (
        "Account and personal data deletion request — {broker_name}"
    )

    extra_lines = (
        "I request deletion of my profile and personal data from Amar "
        "Porichoy. Your website documents account and profile deletion at "
        "amarporicoy.com/delete-account ('Remove your profiles and data "
        "at any time') and lists a privacy contact "
        "(amarporichoyinfo@gmail.com). I submit this request to that "
        "privacy contact.",
        "Please remove my profile and any personal data you hold about "
        "me, and confirm in writing when the deletion is complete.",
    )

    expected_period = "email reply within 24 hours (official contact page)"

    limitations = (
        "No explicit data-subject-rights wording is published; the email "
        "is a documented privacy contact, not a codified erasure "
        "procedure, so this request is framed as a privacy/deletion "
        "request referencing the broker's own delete-account page. The "
        "self-service deletion route requires account login "
        "(manual-assist); Unveil does not automate it."
    )

    evidence_sources = (
        ("https://amarporicoy.com/contact", "2026-12-29"),
        ("https://amarporicoy.com/delete-account", "2026-12-29"),
    )


register_workflow(AmarPorichoyWorkflow())
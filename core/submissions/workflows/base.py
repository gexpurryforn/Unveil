"""Broker email-workflow foundation (M6).

A broker email workflow is a small, isolated per-broker module declaring:

- which identity fields the broker's documented matching plausibly needs
  (``required_fields`` / ``preferred_fields``) — letters disclose only
  these ∩ the user's approved disclosure plan (minimization),
- the letter framing: legal citations and sourced response period
  (``extra_lines``, ``expected_period``),
- known limitations (``limitations``) and the research evidence behind
  the whole record (``evidence_sources``).

Workflows never send anything and never talk to brokers; they are data +
letter-building consulted by the email adapter (M5). A workflow exists
for a broker only when the broker's own documentation documents an email
submission channel (docs/research/m6-broker-procedures.md) — a generic
support address is never promoted to a removal channel.
"""

from core.letters import build_deletion_email


class BrokerEmailWorkflow:
    """Base class for per-broker email workflows."""

    # ---- broker identity -------------------------------------------------

    slug: str = ""
    #: BCP-47 language of the generated letter (``"en"`` default).
    language: str = "en"
    #: Short label for what this request is (e.g. ``"lgpd_erasure"``).
    request_kind: str = ""

    # ---- disclosure minimization ------------------------------------------

    #: Fields the letter must not omit; the email adapter's ``validate``
    #: refuses to send when any is missing from the approved plan or the
    #: profile payload.
    required_fields: tuple = ()
    #: Fields disclosed when available and approved; never required.
    preferred_fields: tuple = ()

    # ---- letter framing ------------------------------------------------------

    #: Formatted with ``{broker_name}``; empty ⇒ the generic subject from
    #: ``core.letters.build_deletion_email``.
    subject_override: str = ""
    #: Extra framing lines inserted between the legal/deadline block and
    #: the disclosure intro (legal citations, broker-specific asks).
    extra_lines: tuple = ()

    # ---- provenance / honesty ----------------------------------------------

    #: Sourced response period, with its source framing (never invented).
    expected_period: str = ""
    #: Known limitations of this channel (recorded, never worked around).
    limitations: str = ""
    #: ``(url, accessed)`` pairs backing the research behind this workflow.
    evidence_sources: tuple = ()

    # ---- behavior ----------------------------------------------------------

    def match_fields(self, disclose_fields) -> list:
        """Order-stable match set: required first, then preferred.

        Only fields present in ``disclose_fields`` (the approved plan ∩
        payload, as computed by the adapter) are returned; fields outside
        this workflow's required/preferred sets are never disclosed.
        """
        disclosed = set(disclose_fields)
        ordered = list(self.required_fields) + list(self.preferred_fields)
        return [f for f in ordered if f in disclosed]

    def build_request(self, *, profile_payload, broker, jurisdiction,
                      disclose_fields) -> tuple:
        """Build ``(subject, body)`` for this broker's request letter.

        Default framing: the generic M3 letter, with this workflow's
        ``extra_lines`` inserted and ``subject_override`` applied when
        set. Disclosure is narrowed to ``match_fields(disclose_fields)``;
        an empty match raises ``ValueError`` from the letter builder
        (the adapter's ``validate`` prevents this upstream).
        """
        match = self.match_fields(disclose_fields)
        subject, body = build_deletion_email(
            profile_payload=profile_payload,
            broker_name=broker.name,
            jurisdiction=jurisdiction,
            disclose_fields=match,
            extra_lines=list(self.extra_lines) if self.extra_lines else None,
        )
        if self.subject_override:
            subject = self.subject_override.format(broker_name=broker.name)
        return subject, body

    def __str__(self) -> str:
        return f"BrokerEmailWorkflow[{self.slug}]"


# ---- registry ------------------------------------------------------------

#: slug → workflow instance. Concrete workflows self-register on import
#: (see ``core/submissions/workflows/__init__.py``).
WORKFLOWS: dict = {}


def register_workflow(workflow: BrokerEmailWorkflow) -> None:
    """Register a workflow instance by its slug (last registration wins)."""
    if not workflow.slug:
        raise ValueError("workflow must define a slug")
    WORKFLOWS[workflow.slug] = workflow


def get_workflow(slug: str):
    """Return the workflow registered for ``slug``, or None."""
    return WORKFLOWS.get(slug)
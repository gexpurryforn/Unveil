"""Submission adapter abstraction (M5).

Defines the interface every broker submission channel must implement, plus
the result/error types handlers use. Adapters are deliberately small and
channel-scoped: an integration must never claim capabilities it does not
implement, and no request may disclose identity information without explicit
user approval (enforced at execution time by the caller).
"""

from dataclasses import dataclass
from enum import Enum


class ErrorClass(str, Enum):
    TRANSIENT = "transient"          # network / 5xx — safe to retry with backoff
    PERMANENT = "permanent"          # rejected address / endpoint — do not retry
    NEEDS_USER = "needs_user"        # identity verification / missing info required
    AMBIGUOUS = "ambiguous"          # outcome unknown — never auto-retried
    NOT_IMPLEMENTED = "not_implemented"  # channel documented but no adapter exists


@dataclass(frozen=True)
class DisclosurePlan:
    """Identity fields approved for this send, plus the pre-rendered letter.

    ``fields`` is the subset of the profile payload the user explicitly
    approved for disclosure to this broker. Adapters must not disclose
    anything outside it.
    """

    fields: list[str]
    letter: str


@dataclass(frozen=True)
class SubmissionResult:
    """Outcome of one ``submit()`` call.

    ``ok`` means the adapter believes the request left its boundary; it is
    NOT independent confirmation that the broker received or acted on it.
    ``delivery_ref`` is the adapter's own receipt (SMTP Message-ID, API
    receipt id, etc.) or None. ``evidence`` is redacted and audit-safe.
    ``prepared`` is True when the adapter prepared a package for a manual
    channel but did not send anything (user confirmation still required).
    """

    ok: bool
    error_class: ErrorClass | None
    delivery_ref: str | None
    evidence: dict
    retryable: bool
    prepared: bool = False


class SubmissionAdapter:
    """Base class for broker submission channels.

    Subclasses set ``channel`` to one of ``email``/``web_form``/``api``/
    ``manual`` and ``implemented`` to whether the channel is actually
    exercised by this adapter.
    """

    channel: str = ""
    implemented: bool = False

    def validate(self, req, plan: DisclosurePlan) -> list[str]:
        """Pre-flight checks. Returned errors block the send.

        Base implementation checks that the request is APPROVED with
        approval stamps and that disclosure is non-empty. Subclasses add
        channel-specific checks (e.g. broker has an email channel).
        """

        errors: list[str] = []
        if req.state != "APPROVED":
            errors.append(f"request {req.pk} is not APPROVED (state={req.state})")
        if not getattr(req, "approved_at", None) or not getattr(req, "approved_by_id", None):
            errors.append(f"request {req.pk} lacks approval stamps")
        if not plan.fields:
            errors.append("no disclosure fields approved")
        return errors

    def submit(self, req, plan: DisclosurePlan, *, approval) -> SubmissionResult:
        """Send the request through this channel.

        ``approval`` is the user/actor who approved the request. The real
        authorization gate is re-checked inside the adapter's own
        transaction via ``validate()``: the APPROVED state and approval
        stamps are re-read from the database, never trusted from the job
        payload (M9 S-13 clarification — the scheduler passes
        ``approval=None`` because actor binding is enforced at enqueue
        time (authorize view + ``lifecycle.transition``) and re-verified
        at execution time by the database state check; the parameter is
        informational for adapters that want the actor identity).
        Returns a SubmissionResult; never raises for expected delivery
        outcomes — those are classified into ``error_class`` instead.
        """

        raise NotImplementedError()

    def __str__(self) -> str:
        return f"{self.__class__.__name__}[{self.channel}]"

"""Web form submission adapter dispatcher (M6).

Routes web_form channel removal requests to broker-specific adapters.
Brokers without a specific adapter degrade to the generic manual workflow.

This adapter is registered for channel "web_form" and delegates to
broker-specific adapters (Truecaller, 192.com, Spokeo) based on the
removal request's broker slug. If no adapter exists for a broker, the
request is handled as a manual submission (prepared for user confirmation).
"""

from .broker import BrokerSubmissionAdapter
from ..base import DisclosurePlan, ErrorClass, SubmissionResult
from ..registry import register

from .truecaller import TruecallerAdapter
from .nineteen_twenty_com import OneNineTwoComAdapter
from .spokeo import SpokeoAdapter


class WebFormSubmissionAdapter(BrokerSubmissionAdapter):
    """Dispatches web_form submissions to broker-specific adapters.

    Brokers with a dedicated adapter are handled by that adapter.
    Brokers without a dedicated adapter degrade to the manual workflow
    (prepared for user confirmation, not auto-sent).
    """

    channel = "web_form"
    implemented = True

    # Map of broker_slug -> adapter instance
    _adapters: dict = None

    def __init__(self):
        self._adapters = {
            "truecaller": TruecallerAdapter(),
            "192-com": OneNineTwoComAdapter(),
            "spokeo": SpokeoAdapter(),
        }

    # ---- BrokerSubmissionAdapter metadata ----

    broker_slug = "web_form"
    name = "Web Form (Multi-Broker)"
    supported_jurisdictions = []
    supported_request_types = ["deletion", "opt_out"]

    required_information = []
    optional_information = []

    requires_identity_document = None

    submission_method = (
        "Web form: routes to broker-specific submission adapters where "
        "available; otherwise prepares a manual disclosure package for "
        "user confirmation."
    )

    evidence_sources = []

    verification_capabilities = (
        "No independent verification capability. Broker's removal claim "
        "maps to BROKER_CLAIMS_REMOVED only."
    )

    retry_policy = (
        "Depends on the underlying broker adapter. Ambiguous responses "
        "are recorded and not retried."
    )

    known_limitations = (
        "Only brokers with dedicated adapters (truecaller, 192-com, "
        "spokeo) are automated. Other web_form brokers route to manual "
        "workflow."
    )

    submission_url = ""

    # ---- BrokerSubmissionAdapter metadata ----

    def get_broker_slug(self) -> str:
        return self.broker_slug

    def get_name(self) -> str:
        return self.name

    def get_supported_jurisdictions(self) -> list[str]:
        return list(self.supported_jurisdictions)

    def get_supported_request_types(self) -> list[str]:
        return list(self.supported_request_types)

    def get_required_information(self) -> list[str]:
        return list(self.required_information)

    def get_optional_information(self) -> list[str]:
        return list(self.optional_information)

    def get_requires_identity_document(self) -> bool | None:
        return self.requires_identity_document

    def get_submission_method(self) -> str:
        return self.submission_method

    def get_evidence_sources(self) -> list[str]:
        return list(self.evidence_sources)

    def get_verification_capabilities(self) -> str:
        return self.verification_capabilities

    def get_retry_policy(self) -> str:
        return self.retry_policy

    def get_known_limitations(self) -> str:
        return self.known_limitations

    def get_submission_url(self) -> str:
        return self.submission_url

    # ---- validate ----

    def validate(self, req, plan: DisclosurePlan) -> list[str]:
        """Validate the request for web_form submission.

        Re-validates APPROVED state and approval stamps, and checks that
        the broker has a web_form channel. Does NOT check broker slug
        against this adapter's slug, since we delegate to broker-specific
        adapters which do their own broker slug check.
        """

        errors: list[str] = []
        if req.state != "APPROVED":
            errors.append(f"request {req.pk} is not APPROVED (state={req.state})")
        if not getattr(req, "approved_at", None) or not getattr(
            req, "approved_by_id", None
        ):
            errors.append(f"request {req.pk} lacks approval stamps")
        if not plan.fields:
            errors.append("no disclosure fields approved")

        # Broker must expose a web_form channel
        if not any(
            c.get("channel") == "web_form" and c.get("value")
            for c in (req.broker.submission_channels or [])
        ):
            errors.append(
                f"broker {req.broker.slug} has no web_form channel"
            )

        return errors

    # ---- submit ----

    def submit(self, req, plan: DisclosurePlan, *, approval) -> SubmissionResult:
        """Route the submission to the appropriate broker adapter.

        If the broker has a dedicated adapter, delegate to it.
        Otherwise, prepare a manual submission package (no auto-send).
        """

        from core.models import RemovalRequest

        req = RemovalRequest.objects.select_related("broker").get(pk=req.pk)

        errors = self.validate(req, plan)
        if errors:
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={"errors": errors},
                retryable=False,
            )

        broker_slug = req.broker.slug
        adapter = self._adapters.get(broker_slug)

        if adapter is None:
            # No dedicated adapter - degrade to manual workflow
            return SubmissionResult(
                ok=True,
                error_class=None,
                delivery_ref=None,
                evidence={
                    "broker_slug": broker_slug,
                    "reason": "no dedicated adapter; manual workflow",
                    "channel": "web_form",
                },
                prepared=True,
                retryable=False,
            )

        return adapter.submit(req, plan, approval=approval)


# Instantiate and register the web_form adapter
web_form_adapter = WebFormSubmissionAdapter()
register(web_form_adapter)

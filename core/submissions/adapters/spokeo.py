"""Spokeo submission adapter (M6).

Submits removal requests to Spokeo's official opt-out page:
https://www.spokeo.com/optout

Procedure (from official opt-out page, fetched 2026-12-26):
1. Find the listing on Spokeo; copy the listing URL.
2. Paste the URL into the opt-out form with an email address.
3. Click the confirmation link sent by email.
4. Processing: 24-48 hours (broker-reported, untested).

No identity document is required; email confirmation is required.
Each listing (unique URL) must be opted out individually.

This adapter is documented, NOT tested by Unveil against the live broker.
All tests use a synthetic mock HTTP server.
"""

from .broker import BrokerSubmissionAdapter
from ..base import DisclosurePlan, ErrorClass, SubmissionResult


class SpokeoAdapter(BrokerSubmissionAdapter):
    """Spokeo people-search removal adapter.

    Submits a listing URL and email address to Spokeo's opt-out form. The
    broker sends a confirmation email; the request takes 24-48 hours to
    process.
    """

    broker_slug = "spokeo"
    name = "Spokeo"
    supported_jurisdictions = ["US"]
    supported_request_types = ["deletion", "opt_out"]
    channel = "web_form"

    required_information = ["emails"]
    optional_information = []

    requires_identity_document = False

    submission_method = (
        "Web form: paste each Spokeo listing profile URL and an email "
        "address into the opt-out form, then click the confirmation link "
        "sent by email. Processing takes 24-48 hours."
    )

    evidence_sources = [
        "https://www.spokeo.com/optout",
    ]

    verification_capabilities = (
        "No independent verification capability. Broker's removal claim "
        "maps to BROKER_CLAIMS_REMOVED only."
    )

    retry_policy = (
        "No automatic retry. Transient network errors are retried once by "
        "the scheduler with exponential backoff; ambiguous responses are "
        "recorded and not retried."
    )

    known_limitations = (
        "Each listing (unique URL) must be opted out individually. "
        "Listings may reappear from refreshed sources. Broker-reported "
        "24-48 hour processing is unverified by Unveil."
    )

    submission_url = "https://www.spokeo.com/optout"

    # ---- build_submission_data ----

    def build_submission_data(self, disclosure: dict) -> dict:
        """Build the opt-out form data for Spokeo.

        The form expects a listing profile URL and an email address.
        """

        profile_url = disclosure.get("profile_url")
        email_address = disclosure.get("emails")

        if not profile_url:
            raise ValueError("profile_url is required for Spokeo opt-out")
        if not email_address:
            raise ValueError("email_address is required for Spokeo opt-out")

        # Handle both string and list types
        if isinstance(profile_url, list):
            profile_url = profile_url[0] if profile_url else None
        if isinstance(email_address, list):
            email_address = email_address[0] if email_address else None

        if not profile_url or not email_address:
            raise ValueError("missing required fields for Spokeo opt-out")

        return {
            "listing_url": profile_url.strip(),
            "email": email_address.strip(),
        }

    # ---- parse_submission_response ----

    def parse_submission_response(
        self,
        status_code: int,
        body: bytes,
        headers: dict,
        submission_data: dict,
    ):
        """Parse Spokeo's opt-out response.

        Spokeo's opt-out page returns a confirmation page after form
        submission. We look for confirmation language.
        """

        body_text = body.decode("utf-8", errors="replace").lower()

        # Success indicators
        success_indicators = [
            "opt-out",
            "optout",
            "submitted",
            "confirmation",
            "email",
            "confirm",
        ]
        if any(indicator in body_text for indicator in success_indicators):
            if status_code == 200:
                return SubmissionResult(
                    ok=True,
                    error_class=None,
                    delivery_ref=None,
                    evidence={
                        "broker_slug": self.broker_slug,
                        "submitted_url": submission_data.get("listing_url"),
                        "response_status": status_code,
                    },
                    retryable=False,
                )

        # Rejection indicators
        rejection_indicators = [
            "error",
            "invalid",
            "not found",
            "cannot process",
            "refused",
        ]
        if any(indicator in body_text for indicator in rejection_indicators):
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={
                    "broker_slug": self.broker_slug,
                    "response_status": status_code,
                    "reason": "broker rejected opt-out request",
                },
                retryable=False,
            )

        # Default: ambiguous outcome
        return SubmissionResult(
            ok=False,
            error_class=ErrorClass.AMBIGUOUS,
            delivery_ref=None,
            evidence={
                "broker_slug": self.broker_slug,
                "response_status": status_code,
                "reason": "unable to determine opt-out outcome",
            },
            retryable=False,
        )


# NOTE: This adapter is NOT registered via register(). It is instantiated
# and managed by WebFormSubmissionAdapter, which dispatches to broker-
# specific adapters based on the removal request's broker slug.

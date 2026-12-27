"""192.com submission adapter (M6).

Submits removal requests to 192.com's official removal form:
https://www.192.com/c01/new-request

Procedure (from official removal page, fetched 2026-12-27):
1. Enter name(s), full UK postcode, and email address.
2. Submit the form.
3. Click the confirmation link in the email 192.com sends.
4. Removal usually effective within 24 hours (per 192.com privacy notice).

No identity document is required. Requests accepted only for the subject
or immediate family members; up to five further inhabitants at the same
address per form.

This adapter is documented, NOT tested by Unveil against the live broker.
All tests use a synthetic mock HTTP server.
"""

from .broker import BrokerSubmissionAdapter
from ..base import DisclosurePlan, ErrorClass, SubmissionResult


class OneNineTwoComAdapter(BrokerSubmissionAdapter):
    """192.com UK people-search removal adapter.

    Submits name, postcode, and email to 192.com's removal form. The
    broker sends a confirmation email; the request is not processed until
    the confirmation link is clicked.
    """

    broker_slug = "192-com"
    name = "192.com"
    supported_jurisdictions = ["GB"]
    supported_request_types = ["deletion", "opt_out"]
    channel = "web_form"

    required_information = ["legal_name", "emails"]
    optional_information = []

    requires_identity_document = False

    submission_method = (
        "Web form: enter name(s), full UK postcode, and email address on "
        "192.com's removal form, then click the confirmation link sent by "
        "email. Removal usually effective within 24 hours."
    )

    evidence_sources = [
        "https://www.192.com/c01/new-request",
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
        "One form per name+address combination; up to five further "
        "inhabitants at the same address per form. Requests accepted only "
        "for the subject or immediate family. Removal covers the listing; "
        "192.com keeps a suppression file to prevent re-listing."
    )

    submission_url = "https://www.192.com/c01/new-request"

    # ---- build_submission_data ----

    def build_submission_data(self, disclosure: dict) -> dict:
        """Build the removal form data for 192.com.

        The form expects name(s), postcode, and email address.
        """

        full_name = disclosure.get("legal_name")
        postcode = disclosure.get("postcode")
        email_address = disclosure.get("emails")

        if not full_name:
            raise ValueError("full_name is required for 192.com removal")
        if not postcode:
            raise ValueError("postcode is required for 192.com removal")
        if not email_address:
            raise ValueError("email_address is required for 192.com removal")

        # Handle both string and list types
        if isinstance(full_name, list):
            full_name = full_name[0] if full_name else None
        if isinstance(postcode, list):
            postcode = postcode[0] if postcode else None
        if isinstance(email_address, list):
            email_address = email_address[0] if email_address else None

        if not full_name or not postcode or not email_address:
            raise ValueError("missing required fields for 192.com removal")

        # Normalize UK postcode: uppercase, remove spaces
        normalized_postcode = "".join(postcode.split()).upper()

        name_parts = full_name.split() if isinstance(full_name, str) else [str(full_name)]
        firstname = name_parts[0] if name_parts else full_name
        surname = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""

        return {
            "firstname": firstname,
            "surname": surname,
            "postcode": normalized_postcode,
            "email": email_address,
        }

    # ---- parse_submission_response ----

    def parse_submission_response(
        self,
        status_code: int,
        body: bytes,
        headers: dict,
        submission_data: dict,
    ):
        """Parse 192.com's removal form response.

        192.com returns a confirmation page after form submission. We look
        for confirmation language.
        """

        body_text = body.decode("utf-8", errors="replace").lower()

        # Success indicators
        success_indicators = [
            "thank you",
            "confirmation",
            "confirmation link",
            "email has been sent",
            "check your email",
        ]
        if any(indicator in body_text for indicator in success_indicators):
            if status_code == 200:
                return SubmissionResult(
                    ok=True,
                    error_class=None,
                    delivery_ref=None,
                    evidence={
                        "broker_slug": self.broker_slug,
                        "submitted_name": submission_data.get("firstname"),
                        "submitted_postcode": submission_data.get("postcode"),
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
                    "reason": "broker rejected removal request",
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
                "reason": "unable to determine removal request outcome",
            },
            retryable=False,
        )


# NOTE: This adapter is NOT registered via register(). It is instantiated
# and managed by WebFormSubmissionAdapter, which dispatches to broker-
# specific adapters based on the removal request's broker slug.

"""Truecaller submission adapter (M6).

Submits unlisting requests to Truecaller's official opt-out page:
https://www.truecaller.com/unlisting

Procedure (from official unlisting page, fetched 2026-12-27):
1. Enter the phone number on the unlisting form.
2. Confirm the submission.
3. Unlisting takes up to 24 hours; cannot be reversed.

No identity document is required. Verification is possession of the
phone number itself.

This adapter is documented, NOT tested by Unveil against the live
broker. All tests use a synthetic mock HTTP server.
"""

import urllib.parse

from .broker import BrokerSubmissionAdapter
from ..base import DisclosurePlan, ErrorClass, SubmissionResult


class TruecallerAdapter(BrokerSubmissionAdapter):
    """Truecaller phone number unlisting adapter.

    Submits a phone number to Truecaller's unlisting form. The broker
    responds with a confirmation page; the request takes up to 24 hours
    to process and cannot be reversed.
    """

    broker_slug = "truecaller"
    name = "Truecaller"
    supported_jurisdictions = ["IN"]
    supported_request_types = ["unlisting", "deletion"]
    channel = "web_form"

    required_information = ["phones"]
    optional_information = []

    requires_identity_document = False

    submission_method = (
        "Web form: enter phone number on Truecaller's unlisting page and "
        "confirm. Unlisting takes up to 24 hours and cannot be reversed."
    )

    evidence_sources = [
        "https://www.truecaller.com/unlisting",
        "https://www.truecaller.com/privacy-summary-india",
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
        "Unlisting removes the number from Truecaller's search database "
        "only; numbers may still appear in cached phone history. "
        "Unlisting cannot be reversed. Numbers marked as spam cannot be "
        "unlisted."
    )

    submission_url = "https://www.truecaller.com/unlisting"

    # ---- build_submission_data ----

    def build_submission_data(self, disclosure: dict) -> dict:
        """Build the unlisting form data for Truecaller.

        The unlisting page accepts a phone number and confirmation.
        Returns form fields as a dict suitable for urlencode.
        """

        phone_numbers = disclosure.get("phones", [])
        if not phone_numbers:
            raise ValueError("phone_number is required for Truecaller unlisting")

        # Normalize: strip non-digit characters except leading +
        normalized = "".join(ch for ch in phone_numbers[0] if ch.isdigit() or ch == "+")

        return {
            "phone_number": normalized,
            "confirm": "true",
        }

    # ---- parse_submission_response ----

    def parse_submission_response(
        self,
        status_code: int,
        body: bytes,
        headers: dict,
        submission_data: dict,
    ):
        """Parse Truecaller's unlisting response.

        Truecaller's unlisting page returns a confirmation page on
        success. We look for confirmation language in the response body.
        """

        body_text = body.decode("utf-8", errors="replace").lower()

        # Check for 5xx status codes (transient errors)
        if 500 <= status_code < 600:
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.TRANSIENT,
                delivery_ref=None,
                evidence={
                    "broker_slug": self.broker_slug,
                    "response_status": status_code,
                    "reason": "broker server error (5xx)",
                },
                retryable=True,
            )

        # Check for 4xx status codes (permanent errors)
        if 400 <= status_code < 500:
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={
                    "broker_slug": self.broker_slug,
                    "response_status": status_code,
                    "reason": "broker client error (4xx)",
                },
                retryable=False,
            )

        # Check for rejection indicators FIRST (before success)
        rejection_indicators = [
            "cannot be unlisted",
            "rejected",
            "denied",
            "invalid",
            "not found",
            "spam",
        ]
        if any(indicator in body_text for indicator in rejection_indicators):
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={
                    "broker_slug": self.broker_slug,
                    "response_status": status_code,
                    "reason": "broker rejected unlisting request",
                },
                retryable=False,
            )

        # Success indicators from Truecaller's unlisting page
        success_indicators = [
            "unlisted",
            "removed",
            "success",
            "24 hours",
        ]
        if any(indicator in body_text for indicator in success_indicators):
            return SubmissionResult(
                ok=True,
                error_class=None,
                delivery_ref=None,
                evidence={
                    "broker_slug": self.broker_slug,
                    "submitted_phone": submission_data.get("phone_number"),
                    "response_status": status_code,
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
                "reason": "unable to determine unlisting outcome",
            },
            retryable=False,
        )


# NOTE: This adapter is NOT registered via register(). It is instantiated
# and managed by WebFormSubmissionAdapter, which dispatches to broker-
# specific adapters based on the removal request's broker slug.

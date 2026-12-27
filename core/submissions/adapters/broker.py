"""Broker-specific submission adapters (M6).

Abstract base class for broker-specific submission channel adapters. Each
concrete adapter implements the submission flow for one specific broker,
including the broker's opt-out URL, required form fields, response parsing,
and error classification.

Adapters NEVER claim capabilities they do not implement. A broker may list
a channel in ``Broker.submission_channels`` without having a corresponding
adapter; such channels degrade to the manual workflow.

Privacy: no identity document is transmitted unless the broker explicitly
requires one AND the user has explicitly approved disclosure. No real
broker submissions occur during development; all adapters are tested
against synthetic test servers.
"""

import urllib.error
import urllib.request
from abc import ABC
from typing import Any

from ..base import (
    DisclosurePlan,
    ErrorClass,
    SubmissionAdapter,
    SubmissionResult,
)


class BrokerSubmissionAdapter(SubmissionAdapter, ABC):
    """Base class for broker-specific submission channel adapters.

    Concrete adapters implement ``submit()`` for a specific broker's
    opt-out endpoint (web form, email, or documented API). Each adapter
    declares broker metadata so the website can display what methods are
    supported, what information is required, and what the limitations are.
    """

    # ---- Broker metadata (subclasses must define) ----

    broker_slug: str = ""
    name: str = ""
    supported_jurisdictions: list[str] = []
    supported_request_types: list[str] = ["deletion"]

    required_information: list[str] = []
    optional_information: list[str] = []

    requires_identity_document: bool | None = None

    submission_method: str = ""

    evidence_sources: list[str] = []
    verification_capabilities: str = ""
    retry_policy: str = ""
    known_limitations: str = ""

    # Submission endpoint URL. Concrete adapters set this to the broker's
    # official opt-out/submission page URL.
    submission_url: str = ""

    # Injectable HTTP client for testing. Defaults to stdlib urllib.
    _http_client = None

    # ---- Metadata properties ----

    def get_broker_slug(self) -> str:
        return self.broker_slug

    def get_name(self) -> str:
        return self.name or self.broker_slug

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

    # ---- HTTP client (injectable for testing) ----

    def set_http_client(self, client) -> None:
        """Set a custom HTTP client callable for testing.

        The callable signature is ``client(method, url, data=None,
        headers=None) -> (status_code, body_bytes, headers_dict)``.
        """
        self._http_client = client

    def _http_post(self, url: str, data: dict | bytes | str, headers: dict | None = None):
        """POST ``data`` bytes to ``url`` and return the response.

        Returns a tuple of ``(status_code, body_bytes, headers_dict)``.
        Subclasses may override; tests inject a mock client.
        """
        if isinstance(data, dict):
            data = urllib.parse.urlencode(data).encode("utf-8")
        elif isinstance(data, str):
            data = data.encode("utf-8")

        if self._http_client is not None:
            return self._http_client("POST", url, data, headers)

        req = urllib.request.Request(
            url,
            data=data,
            headers=headers or {},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
            return resp.status, body, dict(resp.headers)

    def _http_get(self, url: str, headers: dict | None = None):
        """GET ``url`` and return ``(status_code, body_bytes, headers_dict)``."""

        if self._http_client is not None:
            return self._http_client("GET", url, None, headers)

        req = urllib.request.Request(
            url,
            headers=headers or {},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
            return resp.status, body, dict(resp.headers)

    # ---- SubmissionAdapter interface ----

    def validate(self, req, plan: DisclosurePlan) -> list[str]:
        errors = super().validate(req, plan)

        # Broker must expose this adapter's channel
        channel = self.channel
        if not any(
            c.get("channel") == channel and c.get("value")
            for c in (req.broker.submission_channels or [])
        ):
            errors.append(
                f"broker {req.broker.slug} has no {channel} channel"
            )

        # Broker must match this adapter's slug
        if req.broker.slug != self.broker_slug:
            errors.append(
                f"adapter {self.broker_slug} does not match broker "
                f"{req.broker.slug}"
            )

        # Required disclosure fields must be present
        missing = [f for f in self.required_information if f not in plan.fields]
        if missing:
            errors.append(
                f"missing required disclosure fields: {', '.join(missing)}"
            )

        # Identity document requirement check
        if self.requires_identity_document is True:
            errors.append(
                f"broker {req.broker.slug} requires an identity document; "
                f"use the manual workflow instead"
            )

        return errors

    def submit(self, req, plan: DisclosurePlan, *, approval) -> SubmissionResult:
        """Submit the removal request through this broker's channel.

        The full flow: validate, build request data, submit via HTTP,
        parse the response, classify the outcome, return a
        SubmissionResult. Network I/O happens after the idempotency row
        is created by the caller (submission_send handler).
        """

        from core.models import RemovalRequest

        req = RemovalRequest.objects.select_related(
            "profile", "broker", "jurisdiction"
        ).get(pk=req.pk)

        errors = self.validate(req, plan)
        if errors:
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={"errors": errors, "broker_slug": self.broker_slug},
                retryable=False,
            )

        payload = req.profile.get_payload()
        disclosure = {f: payload.get(f) for f in plan.fields if f in payload}
        if not disclosure:
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={
                    "reason": "no disclosable fields in payload",
                    "broker_slug": self.broker_slug,
                },
                retryable=False,
            )

        try:
            submission_data = self.build_submission_data(disclosure)
        except Exception as exc:  # data-building errors are permanent
            return SubmissionResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                delivery_ref=None,
                evidence={
                    "reason": "submission preparation failed",
                    "error": str(exc)[:200],
                    "broker_slug": self.broker_slug,
                },
                retryable=False,
            )

        try:
            status_code, body_bytes, headers = self._submit_http(
                self.submission_url, submission_data
            )
        except Exception as exc:
            error_class, retryable = self._classify_error(exc)
            return SubmissionResult(
                ok=False,
                error_class=error_class,
                delivery_ref=None,
                evidence={
                    "error": error_class.value,
                    "error_message": str(exc)[:200],
                    "broker_slug": self.broker_slug,
                },
                retryable=retryable,
            )

        return self.parse_submission_response(
            status_code, body_bytes, headers, submission_data
        )

    def _submit_http(self, url: str, data: dict):
        """Submit via HTTP POST to the broker's endpoint."""
        return self._http_post(url, data)

    # ---- Subclass overrides ----

    def build_submission_data(self, disclosure: dict) -> dict:
        """Build the HTTP request body/params for this broker.

        Subclasses return a dict suitable for ``urllib.parse.urlencode``
        or a pre-encoded bytes body, along with any custom headers.
        Returns a dict with keys:
          - "body": bytes or str to send as the request body
          - "headers": optional dict of extra HTTP headers
          - "method": optional HTTP method override ("POST" default)
        """
        raise NotImplementedError()

    def parse_submission_response(
        self,
        status_code: int,
        body: bytes,
        headers: dict,
        submission_data: dict,
    ) -> SubmissionResult:
        """Parse the broker's HTTP response into a SubmissionResult.

        Subclasses inspect status code, body content, and headers to
        classify the outcome as ok/transient/permanent/ambiguous.
        """
        raise NotImplementedError()

    # ---- Error classification ----

    def _classify_error(self, exc: Exception) -> tuple[ErrorClass, bool]:
        """Classify a submission exception."""

        if isinstance(exc, urllib.error.HTTPError):
            if exc.code in (400, 403, 404, 405, 409, 410, 422, 429):
                return ErrorClass.PERMANENT, False
            if exc.code in (500, 502, 503, 504):
                return ErrorClass.TRANSIENT, True
            return ErrorClass.AMBIGUOUS, False
        if isinstance(exc, urllib.error.URLError):
            return ErrorClass.TRANSIENT, True
        if isinstance(exc, TimeoutError):
            return ErrorClass.TRANSIENT, True
        return ErrorClass.AMBIGUOUS, False

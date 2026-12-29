"""Web-form submission channel (M6): honest prepared-manual degradation.

Research (``docs/research/m6-broker-procedures.md``, 2026-12-29;
``docs/research/m6-prior-art.md``, 2026-12-27) found that none of the
brokers whose listings Unveil tracks documents a machine-submittable
interface for removal requests: every documented flow is a human-facing
page behind CAPTCHA, phone verification, account login, or identity-document
upload. There is therefore deliberately NO network submission machinery in
this channel.

Instead, ``web_form`` degrades to a real prepared-manual package: a
``SubmissionAttempt`` in the ``prepared`` state carrying the broker's
documented opt-out URL and procedure (provenance-governed broker-record
text only — never identity data), which the user completes at the broker
and then confirms in Unveil. ``confirm()`` (inherited from
``ManualAdapter``) marks the attempt confirmed and records the audit
event; the request's APPROVED → SENT transition happens at confirmation,
via the same path as the manual channel.

If a broker ever documents a genuine programmatic interface, a new
adapter implementation must be added behind evidence of that interface —
never by POSTing guessed fields to a human-facing page.
"""

from core.models import SubmissionAttempt

from ..base import DisclosurePlan, ErrorClass, SubmissionResult, SubmissionAdapter
from ..registry import register
from .manual import ManualAdapter


class WebFormSubmissionAdapter(ManualAdapter):
    """Prepares the broker's documented manual procedure as a package."""

    channel = "web_form"
    implemented = True

    # ---- validate ---------------------------------------------------------

    def validate(self, req, plan: DisclosurePlan) -> list[str]:
        errors = SubmissionAdapter.validate(self, req, plan)
        if errors:
            return errors
        # A prepared package must carry a documented procedure to be honest
        # about: the broker record must state an opt-out URL or notes.
        if not getattr(req.broker, "opt_out_url", "") and not getattr(
            req.broker, "verification_notes", ""
        ):
            errors.append(
                f"broker {req.broker.slug} has no documented web-form "
                "procedure; refusing to prepare a package for an "
                "undocumented flow"
            )
        return errors

    # ---- submit -------------------------------------------------------------

    def submit(self, req, plan: DisclosurePlan, *, approval) -> SubmissionResult:
        """Prepare the package; send nothing. Idempotent per request.

        Unlike the M5 count-based attempt sequence (which allows a fresh
        attempt per retry), this channel uses a stable per-request
        idempotency key: a retry or replay short-circuits to the existing
        prepared attempt instead of preparing a second package.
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

        idempotency_key = f"{req.pk}:{self.channel}:prepared"
        attempt, created = SubmissionAttempt.objects.get_or_create(
            idempotency_key=idempotency_key,
            defaults={
                "removal_request": req,
                "channel": req.channel,
                "state": "prepared",
                "evidence": {
                    "broker_slug": req.broker.slug,
                    "opt_out_url": req.broker.opt_out_url,
                    "procedure": req.broker.verification_notes,
                },
            },
        )
        if not created:
            # Already prepared (or confirmed) — never prepare a second
            # package for the same request.
            return SubmissionResult(
                ok=True,
                error_class=None,
                delivery_ref=None,
                evidence={
                    "idempotency_replay": True,
                    "state": attempt.state,
                    "attempt_id": attempt.pk,
                },
                prepared=attempt.state == "prepared",
                retryable=False,
            )

        return SubmissionResult(
            ok=True,
            error_class=None,
            delivery_ref=None,
            evidence={
                "broker_slug": req.broker.slug,
                "opt_out_url": req.broker.opt_out_url,
                "attempt_id": attempt.pk,
            },
            prepared=True,
            retryable=False,
        )


register(WebFormSubmissionAdapter())
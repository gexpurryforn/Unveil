"""Manual submission adapter (M5).

Human-in-loop channel: the adapter prepares a disclosure package and
instructions, records a ``SubmissionAttempt`` in the ``prepared`` state, and
waits for the user to submit through the broker's external site and then
explicitly confirm in Unveil. A prepared package never counts as a
submission — only ``confirm()`` transitions the attempt to ``confirmed``
and (via the handler) ``APPROVED -> SENT``.
"""

from django.utils import timezone

from core.audit import record_event
from core.models import SubmissionAttempt

from ..base import DisclosurePlan, ErrorClass, SubmissionResult, SubmissionAdapter
from ..registry import register


class ManualAdapter(SubmissionAdapter):
    channel = "manual"
    implemented = True

    # ---- validate -------------------------------------------------------

    def validate(self, req, plan: DisclosurePlan) -> list[str]:
        errors = super().validate(req, plan)
        if errors:
            return errors
        # manual channel needs a documented procedure (opt_out_url or notes)
        if not getattr(req.broker, "opt_out_url", "") and not getattr(
            req.broker, "verification_notes", ""
        ):
            errors.append(
                f"broker {req.broker.slug} has no documented manual procedure"
            )
        return errors

    # ---- submit ---------------------------------------------------------

    def submit(self, req, plan: DisclosurePlan, *, approval) -> SubmissionResult:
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

        # idempotency row before any side effects
        seq = (
            SubmissionAttempt.objects.filter(removal_request=req).count() + 1
        )
        idempotency_key = f"{req.pk}:{seq}"
        attempt, created = SubmissionAttempt.objects.get_or_create(
            removal_request=req,
            idempotency_key=idempotency_key,
            defaults={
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
            return SubmissionResult(
                ok=attempt.state == "confirmed",
                error_class=None,
                delivery_ref=None,
                evidence={"idempotency_replay": True, "state": attempt.state},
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
            },
            prepared=True,
            retryable=False,
        )

    # ---- confirm --------------------------------------------------------

    def confirm(self, attempt_id: int, user) -> SubmissionAttempt:
        """Mark a prepared attempt as user-confirmed.

        Only the user who owns the request's profile may confirm; the
        handler/views enforce this before calling. Records a confirmed_at
        timestamp and an audit event.
        """

        attempt = SubmissionAttempt.objects.select_related(
            "removal_request__profile"
        ).get(pk=attempt_id)
        if attempt.state != "prepared":
            raise ValueError(f"attempt {attempt_id} is not prepared (state={attempt.state})")
        attempt.state = "confirmed"
        attempt.confirmed_at = timezone.now()
        attempt.save()
        record_event(
            user,
            "submission.confirmed",
            "RemovalRequest",
            str(attempt.removal_request_id),
            {
                "request_id": str(attempt.removal_request_id),
                "attempt_id": str(attempt_id),
                "channel": attempt.channel,
            },
        )
        return attempt


register(ManualAdapter())

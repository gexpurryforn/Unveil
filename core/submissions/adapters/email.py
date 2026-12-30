"""Email submission adapter (M5).

Reuses the existing ``core.letters.build_deletion_email`` path so the CLI
``send_removal`` command and the scheduler share one sending code path.
Nothing is sent without an APPROVED request and explicit approval stamps,
enforced again at execution time inside ``submit()``.
"""

import socket
import smtplib
import secrets

from django.core.mail import EmailMessage
from django.db import transaction

from core.letters import build_deletion_email
from core.lifecycle import transition
from core.models import SubmissionAttempt
from core.rate_limit import BUDGET_DEGRADED, BUDGET_OK, email_budget_state

from ..base import DisclosurePlan, ErrorClass, SubmissionResult, SubmissionAdapter
from ..registry import register
from ..workflows import get_workflow


class EmailSubmissionAdapter(SubmissionAdapter):
    channel = "email"
    implemented = True

    # ---- validate -------------------------------------------------------

    def validate(self, req, plan: DisclosurePlan) -> list[str]:
        errors = super().validate(req, plan)
        # broker must expose an email channel
        if not self._recipient(req.broker):
            errors.append(f"broker {req.broker.slug} has no email channel")
        # M6: broker workflow required-field gate. When a workflow exists
        # for this broker, every field it requires must be in the approved
        # plan AND non-empty in the payload — otherwise the letter cannot
        # identify the data subject and must not be sent.
        workflow = get_workflow(req.broker.slug)
        if workflow is not None:
            payload = req.profile.get_payload()
            unavailable = [
                field
                for field in workflow.required_fields
                if field not in plan.fields or not payload.get(field)
            ]
            if unavailable:
                errors.append(
                    f"broker {req.broker.slug} workflow requires unavailable "
                    f"fields: {', '.join(unavailable)}"
                )
        return errors

    @staticmethod
    def _recipient(broker) -> str:
        # M6: an email removal request requires a DOCUMENTED email
        # submission channel. ``privacy_email`` is a broker contact that may
        # be a support/general address — docs/research/m6-broker-procedures.md
        # forbids promoting one to a removal channel — so it is display-only
        # and is never used as a recipient.
        for channel in broker.submission_channels or []:
            if channel.get("channel") == "email" and channel.get("value"):
                return channel["value"]
        return ""

    # ---- submit ---------------------------------------------------------

    def submit(self, req, plan: DisclosurePlan, *, approval) -> SubmissionResult:
        from core.models import RemovalRequest

        req = RemovalRequest.objects.select_related(
            "profile", "broker", "jurisdiction"
        ).get(pk=req.pk)

        # M6 replay short-circuit (owner §3/§5 "never silently resend"): if
        # this request was already delivered *under its current approval*,
        # return the prior outcome without sending again. Scoped to the
        # current approval epoch (created_at >= approved_at): the lifecycle
        # explicitly supports re-submission (DENIED→APPROVED,
        # REAPPEARED→APPROVED) and transition() re-stamps approved_at on
        # re-approval, so a prior-epoch SENT attempt no longer matches and a
        # re-approved request sends a fresh letter instead of being silently
        # dropped. Failed/prepared attempts never short-circuit (a transient
        # retry must still send), so "at most one delivered message per
        # approval epoch" holds.
        prior_sent = None
        if req.approved_at is not None:
            prior_sent = (
                SubmissionAttempt.objects.filter(
                    removal_request=req,
                    state="sent",
                    created_at__gte=req.approved_at,
                )
                .order_by("id")
                .first()
            )
        if prior_sent is not None:
            return SubmissionResult(
                ok=True,
                error_class=None,
                delivery_ref=prior_sent.delivery_ref or None,
                evidence={"idempotency_replay": True},
                retryable=False,
            )

        with transaction.atomic():
            errors = self.validate(req, plan)
            if errors:
                return SubmissionResult(
                    ok=False,
                    error_class=ErrorClass.PERMANENT,
                    delivery_ref=None,
                    evidence={"errors": errors},
                    retryable=False,
                )
            recipient = self._recipient(req.broker)
            if not recipient:
                return SubmissionResult(
                    ok=False,
                    error_class=ErrorClass.PERMANENT,
                    delivery_ref=None,
                    evidence={"reason": "no recipient"},
                    retryable=False,
                )

            # Stamp a reply token for inbound response linking.
            if not req.reply_token:
                req.reply_token = secrets.token_urlsafe(8)[:12]
                req.save(update_fields=["reply_token"])

            payload = req.profile.get_payload()
            disclose = [f for f in plan.fields if f in payload and payload[f]]
            if not disclose:
                return SubmissionResult(
                    ok=False,
                    error_class=ErrorClass.PERMANENT,
                    delivery_ref=None,
                    evidence={"reason": "no disclosable fields in payload"},
                    retryable=False,
                )

            # M7 outbound email budget: checked before the idempotency row
            # and any SMTP I/O, so a blocked window leaves NO state — no
            # attempt row, no send, no lifecycle transition. Exhaustion is
            # terminal for this window (PERMANENT, never a retry storm)
            # and the request stays APPROVED for a later window (spec
            # §5/§7). A DEGRADED limiter (fail-closed enforcement error)
            # is different: TRANSIENT/retryable so a transient database
            # blip never permanently drops an authorized send (M7 review
            # F3).
            budget = email_budget_state(req.profile.owner_id)
            if budget == BUDGET_DEGRADED:
                return SubmissionResult(
                    ok=False,
                    error_class=ErrorClass.TRANSIENT,
                    delivery_ref=None,
                    evidence={"reason": "rate limiter unavailable"},
                    retryable=True,
                )
            if budget != BUDGET_OK:
                return SubmissionResult(
                    ok=False,
                    error_class=ErrorClass.PERMANENT,
                    delivery_ref=None,
                    evidence={"reason": "email budget exhausted"},
                    retryable=False,
                )

            # idempotency row before any network I/O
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
                    "evidence": {"broker_slug": req.broker.slug},
                },
            )
            if not created:
                # already attempted — short-circuit to avoid duplicate sends
                return SubmissionResult(
                    ok=attempt.state == "sent",
                    error_class=None,
                    delivery_ref=attempt.delivery_ref or None,
                    evidence={"idempotency_replay": True},
                    retryable=False,
                )

            try:
                # M6: consult the broker workflow when one exists (it builds
                # a minimized, broker-specific letter); otherwise the generic
                # M3/M5 letter. Evidence/attempt/transition logic is
                # unchanged below.
                workflow = get_workflow(req.broker.slug)
                if workflow is not None:
                    subject, body = workflow.build_request(
                        profile_payload=payload,
                        broker=req.broker,
                        jurisdiction=req.jurisdiction,
                        disclose_fields=disclose,
                    )
                else:
                    subject, body = build_deletion_email(
                        profile_payload=payload,
                        broker_name=req.broker.name,
                        jurisdiction=req.jurisdiction,
                        disclose_fields=disclose,
                    )
                subject = f"[UVR-{req.reply_token}] {subject}"
                email = EmailMessage(
                    subject=subject,
                    body=body,
                    from_email=None,
                    to=[recipient],
                )
                email.send(fail_silently=False)
                message_id = email.message().get("Message-ID")
            except Exception as exc:  # delivery outcomes are classified, not raised
                error_class, retryable = self._classify_error(exc)
                attempt.state = "failed"
                attempt.error_class = error_class.value
                attempt.attempts += 1
                attempt.retryable = retryable
                attempt.evidence = {"error": error_class.value}
                attempt.save()
                return SubmissionResult(
                    ok=False,
                    error_class=error_class,
                    delivery_ref=None,
                    evidence={"error": error_class.value},
                    retryable=retryable,
                )

            attempt.state = "sent"
            attempt.delivery_ref = message_id or ""
            attempt.evidence = {
                "broker_slug": req.broker.slug,
                "message_id": message_id or "",
            }
            attempt.save()

            transition(req, "SENT", actor=None, now=None)
            return SubmissionResult(
                ok=True,
                error_class=None,
                delivery_ref=message_id,
                evidence={"broker_slug": req.broker.slug, "sent": True},
                retryable=False,
            )

    # ---- error classification ------------------------------------------

    @staticmethod
    def _classify_error(exc: Exception) -> tuple[ErrorClass, bool]:
        """Classify a delivery exception. Never retry ambiguous outcomes."""

        if isinstance(exc, smtplib.SMTPRecipientsRefused):
            return ErrorClass.PERMANENT, False
        # A connection failure means the message was never delivered, so it
        # is safe to retry.
        if isinstance(exc, smtplib.SMTPConnectError):
            return ErrorClass.TRANSIENT, True
        # M6 bug fix: this method previously referenced
        # ``smtplib.SMTPServerBusy``, which does not exist in the smtplib
        # module. Evaluating it raised AttributeError, so ANY send exception
        # that was not SMTPRecipientsRefused crashed classification instead
        # of being classified (no test exercised the error path before, so
        # the bug stayed latent).
        #
        # socket.timeout is deliberately NOT transient: it can fire while
        # awaiting the server's response to DATA, after the message was
        # already queued — delivery is uncertain. Owner §3/§5 forbid auto-
        # retrying ambiguous outcomes, and the scheduler would otherwise
        # resend up to max_attempts times (duplicate deliveries). Timeouts
        # are therefore AMBIGUOUS (never auto-retried); a genuine retry
        # requires fresh user approval. An unexpected server disconnect
        # (SMTPServerDisconnected) is likewise uncertain → AMBIGUOUS.
        #
        # Any other delivery outcome (auth failure, data error, timeout,
        # server disconnect, unknown): do not blindly retry — surface as
        # ambiguous.
        return ErrorClass.AMBIGUOUS, False


register(EmailSubmissionAdapter())

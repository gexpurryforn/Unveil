"""Send due removal requests over the email channel.

Nothing is sent without --confirm; use --preview to inspect what would
be sent. Approval (DRAFT -> APPROVED) and sending are gated by the
lifecycle state machine in core.lifecycle, so a request is never sent
without an explicit approval step and "sent" never means "removed".
"""

from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.letters import DEFAULT_DISCLOSURE_FIELDS, build_deletion_email
from core.lifecycle import transition
from core.models import RemovalRequest
from core.rate_limit import BUDGET_DEGRADED, BUDGET_OK, email_budget_state


class Command(BaseCommand):
    help = (
        "Send due removal requests over the email channel. "
        "Nothing is sent without --confirm; use --preview to inspect."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--approve-request",
            type=int,
            help="Approve (DRAFT -> APPROVED) and send this request id.",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            required=False,
            help="Required to actually send any mail.",
        )
        parser.add_argument(
            "--preview",
            action="store_true",
            help="List due requests without sending any mail.",
        )

    def handle(self, *args, **options):
        if options["preview"]:
            self.preview()
            return
        if not options["confirm"]:
            raise CommandError("Use --preview or pass --confirm to send.")
        if options["approve_request"] is not None:
            self.approve_and_send(options["approve_request"])
        else:
            self.send_due()

    def preview(self):
        due = list(self.due_queryset())
        if not due:
            self.stdout.write("No due removal requests.")
            return
        self.stdout.write("Due removal requests (no mail sent):")
        for req in due:
            self.stdout.write(
                f"  #{req.pk} {req.profile.label} -> {req.broker.name} "
                f"({req.broker.slug}) state={req.state} "
                f"next_action={req.next_action_at.isoformat()} "
                f"jurisdiction={req.jurisdiction.code}"
            )

    def due_queryset(self):
        now = timezone.now()
        return RemovalRequest.objects.filter(
            state__in=["APPROVED", "SENT", "ACKNOWLEDGED", "PROCESSING"],
            next_action_at__lte=now,
        ).select_related("profile", "broker", "jurisdiction")

    def _email_recipient(self, broker):
        # M9 S-2: mirrors the adapter policy (adapters/email.py
        # _recipient): a DOCUMENTED email channel value is required.
        # ``privacy_email`` is display-only (M6 ruling — it may be a
        # support/general address) and is never used as a recipient.
        for channel in broker.submission_channels or []:
            if channel.get("channel") == "email" and channel.get("value"):
                return channel["value"]
        return ""

    def approve_and_send(self, request_id):
        try:
            req = RemovalRequest.objects.select_related(
                "profile", "broker", "jurisdiction"
            ).get(pk=request_id)
        except RemovalRequest.DoesNotExist:
            raise CommandError(f"No removal request with id {request_id}")
        # M9 S-3: record the request owner as the transition actor —
        # approved_by is stamped and the audit trail is not actor-less.
        # The CLI has no per-operator authentication (documented
        # limitation), so the output states whose behalf this runs.
        owner = req.profile.owner
        transition(req, "APPROVED", actor=owner, now=timezone.now())
        self.stdout.write(
            f"Approved request {request_id} on behalf of {owner.username} "
            f"(operator CLI; per-operator CLI auth is a documented limitation)"
        )
        self.send_one(req)

    def send_due(self):
        sent = 0
        for req in self.due_queryset():
            if self.send_one(req):
                sent += 1
        self.stdout.write(f"Sent {sent} removal request(s).")

    def send_one(self, req):
        channels = req.broker.submission_channels or []
        if not any(channel.get("channel") == "email" for channel in channels):
            self.stdout.write(
                f"  #{req.pk} {req.broker.name}: no email channel, skipping"
            )
            return False
        recipient = self._email_recipient(req.broker)
        if not recipient:
            # M9 S-2: no documented email recipient — skip honestly
            # (privacy_email is display-only, M6 ruling). Mirrors the
            # adapter's PERMANENT "no recipient" result.
            self.stdout.write(
                f"  #{req.pk} {req.broker.name}: no documented email "
                f"recipient, skipping"
            )
            return False
        payload = req.profile.get_payload()
        disclose = [
            field
            for field in DEFAULT_DISCLOSURE_FIELDS
            if field in payload and payload[field]
        ]
        if not disclose:
            self.stdout.write(
                f"  #{req.pk} {req.broker.name}: "
                f"no disclosable identity fields, skipping"
            )
            return False
        # M7 outbound email budget: the CLI path bypasses the adapter, so
        # it must consume the SAME per-user + global budget before any
        # SMTP I/O. Exhausted OR limiter-unavailable: skip with no send
        # and no SENT transition — the request stays APPROVED (fail
        # closed; degraded is reported honestly, M7 review F3).
        budget = email_budget_state(req.profile.owner_id)
        if budget != BUDGET_OK:
            reason = (
                "rate limiter unavailable"
                if budget == BUDGET_DEGRADED
                else "email budget exhausted"
            )
            self.stdout.write(
                f"  #{req.pk} {req.broker.name}: {reason}, skipping"
            )
            return False
        subject, body = build_deletion_email(
            profile_payload=payload,
            broker_name=req.broker.name,
            jurisdiction=req.jurisdiction,
            disclose_fields=disclose,
        )
        email = EmailMessage(
            subject=subject,
            body=body,
            from_email=None,
            to=[recipient],
        )
        email.send(fail_silently=False)
        transition(req, "SENT", actor=None, now=timezone.now())
        self.stdout.write(
            f"  #{req.pk} {req.broker.name}: sent to {recipient or '<none>'}"
        )
        return True

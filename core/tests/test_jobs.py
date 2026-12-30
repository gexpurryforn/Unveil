"""Tests for job handlers (M5)."""

from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.contrib.auth.models import User
from django.utils import timezone

from core.models import (
    AuditEvent,
    Broker,
    DiscoveryScan,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
    ScheduledJob,
)
from core.jobs import (
    discovery_recheck_handler,
    discovery_run_handler,
    deadline_followup_handler,
    submission_send_handler,
    HANDLERS,
    dispatch,
)
from core.rate_limit import DatabaseRateLimiter, RateLimitResult


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
)
class JobHandlerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("job-user", password="x")
        self.user.email = "job-user@example.invalid"
        self.user.save()
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload(
            {"legal_name": "Synthetic Person", "emails": ["synthetic@example.invalid"]}
        )
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="spokeo",
            name="Spokeo",
            privacy_email="privacy@spokeo.invalid",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "privacy@spokeo.invalid",
                    "basis": "sourced",
                }
            ],
        )
        self.eu = Jurisdiction.objects.create(
            code="EU", name="European Union", law_name="GDPR Art. 17",
            deadline_days=30, deadline_unit="calendar",
        )

    def make_scan(self):
        scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="x" * 64,
            status="pending",
        )
        scan.set_identifier_value("synthetic@example.invalid")
        scan.save()
        return scan

    def make_request(self, state="APPROVED", channel="email"):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel=channel,
            state=state,
        )
        if state == "APPROVED":
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
        return req

    def test_discovery_run_handler_completes_scan_and_job(self):
        scan = self.make_scan()
        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={"scan_id": scan.pk},
            dedupe_key="job:discovery:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        discovery_run_handler(job)
        job.refresh_from_db()
        scan.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(scan.status, "completed")
        adapters = {r["adapter"] for r in scan.adapter_results}
        self.assertEqual(adapters, {"haveibeenpwned", "broker-registry"})
        # Every adapter produced a result (ok or classified failure) — none
        # silently swallowed. SQLite dev may lock the broker table in a
        # worker thread; that's a captured transient failure, not a crash.
        self.assertEqual(len(scan.adapter_results), 2)
        self.assertTrue(all("ok" in r and "error_class" in r for r in scan.adapter_results))

    def test_discovery_run_handler_missing_scan_cancels_job(self):
        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={"scan_id": 99999},
            dedupe_key="job:discovery:missing",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        discovery_run_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.CANCELLED)

    def test_submission_send_email_sends_and_transitions(self):
        req = self.make_request("APPROVED", "email")
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="job:submit:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        job.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(req.state, "SENT")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Spokeo", mail.outbox[0].subject)

    def test_submission_send_manual_prepares_without_sending(self):
        req = self.make_request("APPROVED", "manual")
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="job:submit:manual",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        job.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(req.state, "APPROVED")  # not transitioned
        self.assertEqual(len(mail.outbox), 0)

    def test_manual_confirmation_transitions_to_sent_with_deadline(self):
        """Manual confirmation marks the attempt confirmed and transitions
        APPROVED -> SENT, starting the response deadline from confirmation."""
        from core.submissions.adapters.manual import ManualAdapter
        from core.lifecycle import compute_deadline

        self.broker.opt_out_url = "https://broker.example.invalid/opt-out"
        self.broker.save()

        req = self.make_request("APPROVED", "manual")
        # Prepare the submission (as the scheduler handler would).
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="job:submit:manual-confirm",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        req.refresh_from_db()
        self.assertEqual(req.state, "APPROVED")
        self.assertIsNone(req.sent_at)
        self.assertIsNone(req.deadline_at)

        attempt = req.submission_attempts.get(state="prepared")
        ManualAdapter().confirm(attempt.pk, self.user)
        attempt.refresh_from_db()
        self.assertEqual(attempt.state, "confirmed")
        self.assertIsNotNone(attempt.confirmed_at)

        # Now transition to SENT (as the confirmation view does).
        from core.lifecycle import transition, compute_deadline

        transition(req, "SENT", actor=self.user, now=timezone.now())
        req.refresh_from_db()
        self.assertEqual(req.state, "SENT")
        self.assertIsNotNone(req.sent_at)
        self.assertEqual(
            req.deadline_at,
            compute_deadline(req.sent_at, req.jurisdiction),
        )
        # Audit event for the confirmation.
        self.assertTrue(
            AuditEvent.objects.filter(
                action="submission.confirmed",
                target_type="RemovalRequest",
                target_id=str(req.pk),
            ).exists()
        )

    def test_submission_send_missing_request_cancels_job(self):
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": 99999},
            dedupe_key="job:submit:missing",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.CANCELLED)

    def test_submission_send_degraded_budget_retries_not_completes(self):
        # F3 (fresh review): when the rate limiter itself is unavailable
        # (fail-closed), the send job must RETRY with backoff — never
        # complete terminally, which would silently drop an authorized
        # send. Exhaustion (a different state) stays terminal; see
        # test_submissions_email.
        from unittest import mock

        req = self.make_request("APPROVED", "email")
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="job:submit:degraded",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        degraded = RateLimitResult(
            allowed=False, remaining=0, reset_at=0.0, limit=1, degraded=True
        )
        with mock.patch.object(
            DatabaseRateLimiter, "is_limited", return_value=degraded
        ):
            submission_send_handler(job)
        job.refresh_from_db()
        req.refresh_from_db()
        # Transient failure: job re-queued with backoff, not DONE.
        self.assertNotEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        # No send, no attempt, no transition.
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(req.submission_attempts.count(), 0)
        self.assertEqual(req.state, "APPROVED")

    def test_discovery_run_handler_last_error_redacted(self):
        # M9 V-3: handler exception text can carry server data; stored
        # last_error keeps only the exception class name (the project's
        # own _redacted_error contract, applied consistently).
        from unittest import mock

        from core.discovery.engine import DiscoveryEngine

        scan = self.make_scan()
        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={"scan_id": scan.pk},
            dedupe_key="job:discovery:redact",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        with mock.patch.object(
            DiscoveryEngine,
            "_execute_into",
            side_effect=RuntimeError("marker-secret smtp text"),
        ):
            discovery_run_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        self.assertNotIn("marker-secret", job.last_error)
        self.assertTrue(job.last_error.endswith("RuntimeError"))

    def test_submission_send_handler_last_error_redacted(self):
        from unittest import mock

        req = self.make_request("APPROVED", "email")
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="job:submit:redact",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        boom = mock.Mock()
        boom.submit.side_effect = RuntimeError("marker-secret adapter text")
        with mock.patch("core.jobs.adapter_for", return_value=boom):
            submission_send_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.PENDING)
        self.assertNotIn("marker-secret", job.last_error)
        self.assertTrue(job.last_error.endswith("RuntimeError"))

    def test_discovery_recheck_handler_last_error_redacted(self):
        from unittest import mock

        from core.discovery.engine import DiscoveryEngine

        scan = self.make_scan()
        job = ScheduledJob.objects.create(
            job_type="discovery_recheck",
            payload={"scan_id": scan.pk},
            dedupe_key="job:recheck:redact",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        with mock.patch.object(
            DiscoveryEngine,
            "_execute_into",
            side_effect=RuntimeError("marker-secret rescan text"),
        ):
            discovery_recheck_handler(job)
        job.refresh_from_db()
        self.assertNotIn("marker-secret", job.last_error)
        self.assertTrue(job.last_error.endswith("RuntimeError"))

    def test_handler_uses_stamped_disclosure_plan(self):
        # M9 S-1: the handler consumes the plan stamped at authorization
        # time; a field absent from the stamp is not disclosed even when
        # populated (letter content is otherwise unchanged — the adapter
        # already filtered to populated fields).
        req = self.make_request("APPROVED", "email")
        self.profile.set_payload(
            {
                "legal_name": "Stampy Person",
                "emails": ["stamp@example.invalid"],
                "date_of_birth": "1900-02-02",
            }
        )
        self.profile.save()
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={
                "request_id": req.pk,
                "disclosure_fields": ["legal_name", "emails"],
            },
            dedupe_key="job:submit:stamp",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("Stampy Person", body)
        self.assertNotIn("1900-02-02", body)
        req.refresh_from_db()
        self.assertEqual(req.state, "SENT")

    def test_handler_falls_back_without_stamp(self):
        # M9 S-1: legacy queued jobs (no stamp) keep the historical
        # all-populated-fields behavior.
        req = self.make_request("APPROVED", "email")
        self.profile.set_payload(
            {"legal_name": "Legacy Person", "date_of_birth": "1888-08-08"}
        )
        self.profile.save()
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="job:submit:legacy",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("Legacy Person", body)
        self.assertIn("1888-08-08", body)

    def test_unknown_job_type_fails_permanent(self):
        job = ScheduledJob.objects.create(
            job_type="no_such_type",
            payload={},
            dedupe_key="job:unknown:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        dispatch(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.FAILED)
        self.assertIn("no handler", job.last_error)

    def test_registry_contains_expected_handlers(self):
        self.assertIn("discovery_run", HANDLERS)
        self.assertIn("submission_send", HANDLERS)
        self.assertIn("email_poll", HANDLERS)
        self.assertIn("deadline_followup", HANDLERS)
        self.assertIn("verification_check", HANDLERS)
        self.assertIn("discovery_recheck", HANDLERS)

    def test_discovery_recheck_hash_only_scan_records_unsupported(self):
        scan = DiscoveryScan.objects.create(
            user=self.user,
            identifier_type="email",
            identifier_value_hash="x" * 64,
            status="completed",
        )
        # no encrypted value -> hash-only
        job = ScheduledJob.objects.create(
            job_type="discovery_recheck",
            payload={"scan_id": scan.pk},
            dedupe_key="job:recheck:hashonly",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        discovery_recheck_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        rescan = DiscoveryScan.objects.get(recheck_of=scan)
        self.assertEqual(rescan.status, "completed")
        self.assertEqual(rescan.finding_count, 0)
        self.assertTrue(
            any(r["error_class"] == "not_implemented" for r in rescan.adapter_results)
        )

    def test_discovery_recheck_missing_scan_cancels_job(self):
        job = ScheduledJob.objects.create(
            job_type="discovery_recheck",
            payload={"scan_id": 99999},
            dedupe_key="job:recheck:missing",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        discovery_recheck_handler(job)
        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.CANCELLED)

    def test_deadline_followup_sends_overdue_reminder_once_per_day(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state="SENT",
        )
        req.approved_at = timezone.now()
        req.approved_by = self.user
        req.deadline_at = timezone.now() - timedelta(days=1)  # overdue
        req.next_action_at = timezone.now()
        req.save()

        job = ScheduledJob.objects.create(
            job_type="deadline_followup",
            payload={},
            dedupe_key="job:deadline:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
            owner=self.user,
        )

        with self.settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
        ):
            deadline_followup_handler(job)

        job.refresh_from_db()
        self.assertEqual(job.status, ScheduledJob.Status.DONE)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("overdue", mail.outbox[0].subject.lower())
        self.assertNotIn("Synthetic Person", mail.outbox[0].body)  # no identity data

        # Second run same day: no duplicate reminder
        mail.outbox.clear()
        job2 = ScheduledJob.objects.create(
            job_type="deadline_followup",
            payload={},
            dedupe_key="job:deadline:2",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
            owner=self.user,
        )
        deadline_followup_handler(job2)
        self.assertEqual(len(mail.outbox), 0)
        overdue_events = AuditEvent.objects.filter(
            action="request.overdue", target_type="RemovalRequest", target_id=str(req.pk)
        )
        self.assertEqual(overdue_events.count(), 1)

    def test_deadline_followup_not_overdue_no_reminder(self):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state="SENT",
        )
        req.approved_at = timezone.now()
        req.approved_by = self.user
        req.deadline_at = timezone.now() + timedelta(days=10)
        req.next_action_at = timezone.now()
        req.save()

        job = ScheduledJob.objects.create(
            job_type="deadline_followup",
            payload={},
            dedupe_key="job:deadline:3",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
            owner=self.user,
        )

        with self.settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
        ):
            deadline_followup_handler(job)

        self.assertEqual(len(mail.outbox), 0)


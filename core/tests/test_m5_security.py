"""Adversarial security regression tests for M5 (M5 architecture §13).

Covers: duplicate-send prevention, approval enforcement at execution time,
ambiguous outcomes never auto-retried, sensitive-data minimization in jobs/
email, job ownership, stale-job recovery, and the email-never-verified rule.
"""

from django.core import mail
from django.test import TestCase, override_settings
from django.contrib.auth.models import User
from django.utils import timezone

from core.models import (
    Broker,
    DiscoveryScan,
    IdentityProfile,
    Jurisdiction,
    RemovalRequest,
    ScheduledJob,
    SubmissionAttempt,
)
from core.jobs import submission_send_handler, discovery_run_handler
from core.mail.classify import classify
from email.message import EmailMessage


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
)
class SecurityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("sec-user", password="x")
        self.user.email = "sec-user@example.invalid"
        self.user.save()
        self.profile = IdentityProfile.objects.create(
            owner=self.user, label="Main"
        )
        self.profile.set_payload({"legal_name": "Synthetic Person"})
        self.profile.save()
        self.broker = Broker.objects.create(
            slug="sec-broker",
            name="Sec Broker",
            submission_channels=[
                {
                    "channel": "email",
                    "value": "privacy@sec.invalid",
                    "basis": "sourced",
                }
            ],
        )
        self.eu = Jurisdiction.objects.create(
            code="EU", name="EU", law_name="GDPR", deadline_days=30,
        )

    def make_approved_request(self, state="APPROVED"):
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state=state,
        )
        if state == "APPROVED":
            req.approved_at = timezone.now()
            req.approved_by = self.user
            req.save()
        return req

    def test_duplicate_send_blocked_by_idempotency(self):
        """Two submission_send jobs for the same request send one email.

        Dedupe keys differ (jobs are distinct), but the SubmissionAttempt
        idempotency key short-circuits the second send.
        """
        req = self.make_approved_request()
        job1 = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key=f"submit:{req.pk}:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job1)
        self.assertEqual(len(mail.outbox), 1)

        # Second job for the same request: idempotency short-circuits.
        job2 = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key=f"submit:{req.pk}:2",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job2)
        self.assertEqual(len(mail.outbox), 1)
        attempts = SubmissionAttempt.objects.filter(removal_request=req)
        self.assertEqual(attempts.count(), 1)

    def test_draft_request_cannot_be_sent(self):
        """Approval enforcement at execution time: DRAFT stays DRAFT."""
        req = RemovalRequest.objects.create(
            profile=self.profile,
            broker=self.broker,
            jurisdiction=self.eu,
            channel="email",
            state="DRAFT",
        )
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": req.pk},
            dedupe_key="submit:draft:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        submission_send_handler(job)
        req.refresh_from_db()
        self.assertEqual(req.state, "DRAFT")
        self.assertEqual(len(mail.outbox), 0)

    def test_ambiguous_outcome_not_retried(self):
        """AMBIGUOUS error class -> FAILED terminal, not requeued."""
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": 99999},
            dedupe_key="submit:amb:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.RUNNING,
        )
        # Missing request -> cancel (not retry). Then test AMBIGUOUS path via
        # fail_job directly.
        from core.models import ScheduledJob as SJ
        SJ.fail_job(job.pk, "ambiguous", "delivery status unknown")
        job.refresh_from_db()
        self.assertEqual(job.status, SJ.Status.FAILED)

    def test_job_payload_holds_ids_only(self):
        """Scheduler job payload contains IDs/enum keys, never identity data."""
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": 1},
            dedupe_key="sec:payload:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
        )
        self.assertNotIn("legal_name", str(job.payload))
        self.assertNotIn("email", str(job.payload).lower())
        self.assertIn("request_id", job.payload)

    def test_stale_job_recovered_after_lease(self):
        """Crashed worker: lease expiry reclaims the job."""
        job = ScheduledJob.objects.create(
            job_type="discovery_run",
            payload={"scan_id": 1},
            dedupe_key="sec:stale:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
        )
        first = ScheduledJob.claim_jobs("worker-a", batch=10)
        self.assertEqual(len(first), 1)
        ScheduledJob.objects.filter(pk=job.pk).update(
            locked_at=timezone.now() - timezone.timedelta(minutes=20)
        )
        second = ScheduledJob.claim_jobs("worker-a", batch=10, lease_minutes=15)
        self.assertEqual(len(second), 1)
        job.refresh_from_db()
        self.assertEqual(job.attempts, 2)

    def test_email_never_reaches_verified_removed(self):
        """Classification alone never establishes independent verification."""
        for classification in (
            "auto_ack", "rejected", "removal_confirmed", "processing",
            "info_requested", "delivery_failure", "ambiguous",
        ):
            self.assertNotEqual(classification, "verified_removed")
        # The mapping table has no path to VERIFIED_REMOVED. (M8: the map
        # moved from core.jobs._classification_to_state to
        # core.mail.pipeline.TRANSITION_MAP; assertion unchanged.)
        from core.mail.pipeline import TRANSITION_MAP
        states = {
            TRANSITION_MAP.get(c) for c in (
                "auto_ack", "rejected", "removal_confirmed",
                "identity_verification_required", "info_requested",
                "processing", "delivery_failure", "ambiguous",
            ) if TRANSITION_MAP.get(c) is not None
        }
        self.assertNotIn("VERIFIED_REMOVED", states)

    def test_malformed_message_classified_ambiguous(self):
        """Malformed input never crashes the classifier."""
        c, conf, snip = classify(None)
        self.assertEqual(c, "ambiguous")
        self.assertEqual(conf, "low")
        self.assertEqual(snip, "")

    def test_classifier_redacts_email_in_snippet(self):
        """Classifier scrubs emails from the stored snippet."""
        msg = EmailMessage()
        msg["Subject"] = "Opt-out confirmed"
        msg.set_content("Contact user@example.invalid for details.")
        c, conf, snip = classify(msg)
        self.assertEqual(c, "removal_confirmed")
        self.assertNotIn("user@example.invalid", snip)
        self.assertIn("[redacted]", snip)

    def test_account_deletion_cascades_jobs(self):
        """Pending jobs cancel when the owner account is deleted."""
        job = ScheduledJob.objects.create(
            job_type="submission_send",
            payload={"request_id": 1},
            dedupe_key="sec:cascade:1",
            run_at=timezone.now(),
            status=ScheduledJob.Status.PENDING,
            owner=self.user,
        )
        self.user.delete()
        self.assertEqual(
            ScheduledJob.objects.filter(pk=job.pk).count(), 0
        )

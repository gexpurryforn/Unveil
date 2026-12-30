import json

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .crypto import VaultError, decrypt_text, encrypt_text


class Jurisdiction(models.Model):
    """Privacy-law jurisdiction. Deadlines are data, never assumptions:
    ``deadline_days`` stays null until sourced from an official text."""

    code = models.CharField(max_length=16, unique=True)
    name = models.CharField(max_length=120)
    law_name = models.CharField(max_length=200)
    deadline_days = models.PositiveIntegerField(null=True, blank=True)
    extension_days = models.PositiveIntegerField(null=True, blank=True)
    deadline_unit = models.CharField(
        max_length=16,
        choices=[("calendar", "Calendar days"), ("working", "Working days")],
        default="calendar",
    )
    citation_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)
    verified_at = models.DateField(null=True, blank=True)
    next_review_at = models.DateField(null=True, blank=True)
    holiday_calendar = models.CharField(
        max_length=16,
        blank=True,
        default="",
        choices=[("", "None"), ("NZ", "New Zealand (national)")],
    )

    def __str__(self):
        return f"{self.code} — {self.law_name}"


class Broker(models.Model):
    """One data broker / people-search site in the community registry.

    Every record carries provenance (source_url/source_license) so the
    directory can be audited; fabricated records are never shipped.
    """

    CATEGORY_CHOICES = [
        ("people_search", "People search"),
        ("marketing", "Marketing data"),
        ("background_check", "Background check"),
        ("other", "Other"),
    ]

    slug = models.SlugField(max_length=120, unique=True)
    name = models.CharField(max_length=200)
    category = models.CharField(
        max_length=32, choices=CATEGORY_CHOICES, default="other"
    )
    regions = models.JSONField(default=list)
    privacy_email = models.EmailField(blank=True)
    opt_out_url = models.URLField(blank=True)
    submission_channels = models.JSONField(
        default=list,
        help_text="List of {channel, value, basis} dicts; basis in "
        "verified/sourced/tested/inferred/unknown.",
    )
    verification_notes = models.TextField(blank=True)
    requires_identity_document = models.BooleanField(
        null=True,
        default=None,
        help_text="Whether an identity document is required for removal. "
        "null = unknown/not established (never assume false).",
    )
    parent_company = models.CharField(max_length=200, blank=True)
    source_url = models.URLField(blank=True)
    source_license = models.CharField(max_length=120, blank=True)
    last_verified_at = models.DateField(null=True, blank=True)
    next_review_at = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=32, default="active")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class BrokerFact(models.Model):
    """One provenance-tiered claim about a broker (M2 registry design).

    Basis tiers keep epistemic status explicit per claim:
    ``verified`` (checked against a primary source), ``sourced``
    (taken from the cited source), ``tested`` (exercised end-to-end
    by Unveil with an authorized identity and auditable outcome),
    ``inferred`` (reasoned, not stated), ``unknown`` (not established
    — never silently upgraded).
    """

    BASIS_CHOICES = [
        ("verified", "Verified"),
        ("sourced", "Sourced"),
        ("tested", "Tested"),
        ("inferred", "Inferred"),
        ("unknown", "Unknown"),
    ]

    broker = models.ForeignKey(
        Broker, on_delete=models.CASCADE, related_name="facts"
    )
    field_name = models.CharField(max_length=64)
    basis = models.CharField(max_length=16, choices=BASIS_CHOICES)
    summary = models.TextField()
    source_url = models.URLField(blank=True)
    source_license = models.CharField(max_length=120, blank=True)
    checked_at = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["field_name", "basis"]

    @property
    def safe_source_url(self):
        from urllib.parse import urlparse

        parsed = urlparse(self.source_url or "")
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return self.source_url
        return ""

    def __str__(self):
        return f"{self.field_name} [{self.basis}]"


class IdentityProfile(models.Model):
    """A user's identity record for matching/removal.

    The payload (legal names/aliases, emails, phones, addresses, DOB)
    is stored only as AES-GCM ciphertext. Free-form strings inside the
    payload keep name order/scripts/address formats non-US by design.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="identity_profiles",
    )
    label = models.CharField(max_length=120)
    payload_encrypted = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def _aad(self) -> bytes:
        # Bind ciphertext to the owning user: a payload transplanted into
        # another user's profile (DB-write attacker) will not decrypt.
        return f"unveil-profile-owner:{self.owner_id}".encode("utf-8")

    def set_payload(self, payload: dict) -> None:
        if not self.owner_id:
            raise VaultError("profile owner is required before encryption")
        self.payload_encrypted = encrypt_text(json.dumps(payload), aad=self._aad())

    def get_payload(self) -> dict:
        if not self.payload_encrypted:
            return {}
        return json.loads(decrypt_text(self.payload_encrypted, aad=self._aad()))

    def __str__(self):
        return self.label


def profiles_for(user):
    """Owner-scoped profile queryset — the only sanctioned entry point."""
    return IdentityProfile.objects.filter(owner=user).order_by("label")


def exposures_for(user):
    """Owner-scoped exposure queryset (via the owning profile)."""
    return Exposure.objects.filter(profile__owner=user)


def requests_for(user):
    """Owner-scoped removal-request queryset (via the owning profile)."""
    return RemovalRequest.objects.filter(profile__owner=user)


class Exposure(models.Model):
    """A possible/confirmed listing of a profile at a broker."""

    CONFIDENCE_CHOICES = [
        ("possible", "Possible match"),
        ("confirmed", "Confirmed match"),
    ]

    profile = models.ForeignKey(
        IdentityProfile, on_delete=models.CASCADE, related_name="exposures"
    )
    broker = models.ForeignKey(
        Broker, on_delete=models.CASCADE, related_name="exposures"
    )
    confidence = models.CharField(
        max_length=16, choices=CONFIDENCE_CHOICES, default="possible"
    )
    source_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)
    found_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.broker.slug} ({self.confidence})"


class AuditEvent(models.Model):
    """Metadata-only audit trail. Payloads/emails/passwords are stripped
    by ``core.audit.redact`` before anything reaches this table."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    action = models.CharField(max_length=120)
    target_type = models.CharField(max_length=120, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.action


class DiscoveryScan(models.Model):
    """One discovery scan run: identifier-led candidate discovery.

    The identifier value is stored only as an encrypted value (owner-AAD)
    and a keyed HMAC hash for dedup (M9 V-2: the pre-M9 unsalted SHA-256
    was dictionary-recoverable); plaintext identifiers are never
    persisted (see core/discovery/engine.py).
    """

    IDENTIFIER_TYPE_CHOICES = [
        ("email", "Email"),
        ("phone", "Phone"),
        ("username", "Username"),
        ("name", "Name"),
    ]

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("running", "Running"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discovery_scans",
    )
    identifier_type = models.CharField(max_length=16, choices=IDENTIFIER_TYPE_CHOICES)
    identifier_value_hash = models.CharField(max_length=128)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="pending")
    source_count = models.PositiveIntegerField(default=0)
    finding_count = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    identifier_value_encrypted = models.TextField(
        blank=True,
        default="",
        help_text="AES-GCM ciphertext of the identifier value, AAD-bound to "
        "the owning user. Null/empty for pre-M5 hash-only scans.",
    )
    adapter_results = models.JSONField(
        default=list,
        blank=True,
        help_text="Per-adapter execution results: [{adapter, ok, error_class, message, duration_ms}]. Redacted.",
    )
    recheck_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rechecks",
        help_text="If this scan is a re-check of an earlier scan, links to it.",
    )

    class Meta:
        ordering = ["-started_at"]

    def save(self, *args, **kwargs):
        if self.status in ("completed", "failed") and not self.finished_at:
            self.finished_at = timezone.now()
        super().save(*args, **kwargs)

    def set_identifier_value(self, value: str) -> None:
        """Encrypt the identifier value, bound to the owning user via AAD."""

        if not self.user_id:
            raise ValueError("scan user is required before encryption")
        from .crypto import encrypt_text

        self.identifier_value_encrypted = encrypt_text(
            value, aad=f"unveil-scan-owner:{self.user_id}".encode("utf-8")
        )

    def get_identifier_value(self) -> str:
        """Decrypt the identifier value. Raises if AAD/key mismatch."""

        if not self.identifier_value_encrypted:
            raise ValueError("scan has no encrypted identifier value")
        from .crypto import decrypt_text

        return decrypt_text(
            self.identifier_value_encrypted,
            aad=f"unveil-scan-owner:{self.user_id}".encode("utf-8"),
        )

    def __str__(self):
        return f"{self.identifier_type} scan ({self.status})"


class DiscoveryFinding(models.Model):
    """One candidate discovery finding.

    Confidence tiers keep epistemic status explicit:
    ``verified`` (independently confirmed), ``corroborated`` (multiple
    sources agree), ``unverified`` (single source, candidate only — never
    presented as confirmed). ``sourced`` is retained for broker-registry
    links (registration facts only, never tested outcomes).
    """

    CONFIDENCE_CHOICES = [
        ("verified", "Verified"),
        ("corroborated", "Corroborated"),
        ("unverified", "Unverified"),
        ("sourced", "Sourced"),
    ]

    scan = models.ForeignKey(
        DiscoveryScan, on_delete=models.CASCADE, related_name="findings"
    )
    source = models.CharField(max_length=128)
    source_type = models.CharField(max_length=64)
    # M9 V-1: the former `identifier_matched` column (plaintext scan
    # identifier, duplicated on every finding) was removed — readers use
    # scan.get_identifier_value() (encrypted, owner-AAD).
    match_value = models.CharField(max_length=255)
    confidence = models.CharField(max_length=16, choices=CONFIDENCE_CHOICES)
    evidence = models.TextField(blank=True)
    source_url = models.URLField(blank=True)
    found_at = models.DateTimeField(auto_now_add=True)
    first_seen_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When this (source, match_value) was first seen across "
        "all scans for this identifier. Null = not yet cross-scan deduplicated.",
    )
    dismissed = models.BooleanField(default=False)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    dismissed_reason = models.TextField(blank=True)
    removal_request = models.ForeignKey(
        "RemovalRequest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="discovery_findings",
    )

    class Meta:
        ordering = ["-found_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["scan", "source", "match_value"],
                name="one_finding_per_scan_source_match",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.dismissed and not self.dismissed_at:
            self.dismissed_at = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.source} — {self.match_value} [{self.confidence}]"


class RemovalRequest(models.Model):
    """One removal/opt-out effort for one profile at one broker.

    State values mirror ``core.lifecycle.STATES`` (guarded by tests);
    transitions must go through ``core.lifecycle.transition``.
    """

    CHANNEL_CHOICES = [
        ("email", "Email"),
        ("web_form", "Web form"),
        ("api", "API"),
        ("manual", "Manual"),
    ]

    STATE_CHOICES = [
        ("DRAFT", "Draft"),
        ("APPROVED", "Approved"),
        ("SENT", "Sent"),
        ("ACKNOWLEDGED", "Acknowledged"),
        ("PROCESSING", "Processing"),
        ("NEEDS_USER", "Needs user"),
        ("DENIED", "Denied"),
        ("BROKER_CLAIMS_REMOVED", "Broker claims removed"),
        ("VERIFIED_REMOVED", "Verified removed"),
        ("REAPPEARED", "Reappeared"),
        ("CLOSED_NO_MATCH", "Closed — no match"),
        ("WITHDRAWN", "Withdrawn"),
    ]

    profile = models.ForeignKey(
        IdentityProfile, on_delete=models.CASCADE, related_name="removal_requests"
    )
    broker = models.ForeignKey(
        Broker, on_delete=models.CASCADE, related_name="removal_requests"
    )
    exposure = models.ForeignKey(
        Exposure,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="removal_requests",
    )
    jurisdiction = models.ForeignKey(
        Jurisdiction, on_delete=models.PROTECT, related_name="removal_requests"
    )
    channel = models.CharField(
        max_length=16, choices=CHANNEL_CHOICES, default="email"
    )
    reply_token = models.CharField(
        max_length=16,
        unique=True,
        null=True,
        blank=True,
        help_text="Random token stamped on outbound mail to link replies.",
    )
    state = models.CharField(max_length=32, choices=STATE_CHOICES, default="DRAFT")
    sent_at = models.DateTimeField(null=True, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True)
    next_action_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    evidence = models.JSONField(
        default=dict,
        blank=True,
        help_text="Redacted metadata only — ids/slugs/states/counts, never profile payloads or raw identity data.",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_removal_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # One live removal effort per (profile, broker). Terminal states
        # (withdrawn / closed-no-match / verified-removed) do not block
        # a future effort for the same pair.
        constraints = [
            models.UniqueConstraint(
                fields=["profile", "broker"],
                condition=Q(
                    state__in=[
                        "APPROVED",
                        "SENT",
                        "ACKNOWLEDGED",
                        "PROCESSING",
                        "NEEDS_USER",
                        "BROKER_CLAIMS_REMOVED",
                    ]
                ),
                name="one_active_removal_request_per_profile_and_broker",
            ),
        ]

    def clean(self):
        super().clean()
        if self.exposure_id:
            from django.core.exceptions import ValidationError

            exposure = self.exposure
            if exposure.profile_id != self.profile_id:
                raise ValidationError(
                    {"exposure": "Exposure belongs to a different profile."}
                )
            if exposure.broker_id != self.broker_id:
                raise ValidationError(
                    {"exposure": "Exposure is for a different broker."}
                )

    def __str__(self):
        return f"{self.broker.slug} [{self.state}]"


class SubmissionAttempt(models.Model):
    """One execution of a submission adapter for a removal request.

    An attempt is created *before* any network I/O so a crashed worker can
    be reconciled against a known row; ``idempotency_key`` makes replay
    safe. ``evidence`` is redacted and audit-safe — never profile payloads
    or raw identity data.
    """

    STATE_CHOICES = [
        ("prepared", "Prepared"),          # manual package rendered, not yet confirmed
        ("confirmed", "Confirmed"),        # user confirmed a manual submission
        ("sent", "Sent"),                  # adapter reports delivery
        ("failed", "Failed"),              # exhausted retries
        ("skipped", "Skipped"),            # channel not implemented / no disclosable fields
    ]

    removal_request = models.ForeignKey(
        "RemovalRequest",
        on_delete=models.CASCADE,
        related_name="submission_attempts",
    )
    channel = models.CharField(max_length=16, choices=RemovalRequest.CHANNEL_CHOICES)
    idempotency_key = models.CharField(max_length=200, unique=True)
    state = models.CharField(max_length=16, choices=STATE_CHOICES, default="prepared")
    delivery_ref = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_index=True,  # threaded-link lookups hit this per token (M8)
    )
    error_class = models.CharField(max_length=32, blank=True, default="")
    attempts = models.PositiveIntegerField(default=0)
    retryable = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    evidence = models.JSONField(
        default=dict,
        blank=True,
        help_text="Redacted metadata only — ids/slugs/states/counts, never profile payloads.",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["removal_request", "idempotency_key"],
                name="one_submission_attempt_per_request_and_idempotency_key",
            ),
        ]

    def __str__(self):
        return f"attempt #{self.pk} {self.channel} [{self.state}]"


class ScheduledJob(models.Model):
    """One persistent, idempotent job for the tick-loop scheduler.

    Jobs are claimed with a single atomic conditional UPDATE so multiple
    tick processes never execute the same job twice. Payload holds IDs and
    enum keys only — never identity data or free text.
    """

    JOB_TYPE_CHOICES = [
        ("discovery_run", "Discovery run"),
        ("discovery_recheck", "Discovery re-check"),
        ("submission_send", "Submission send"),
        ("email_poll", "Email poll"),
        ("deadline_followup", "Deadline follow-up"),
        ("verification_check", "Verification check"),
    ]

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("running", "Running"),
        ("done", "Done"),
        ("failed", "Failed"),
        ("expired", "Expired"),
        ("cancelled", "Cancelled"),
    ]

    class Status:
        PENDING = "pending"
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"
        EXPIRED = "expired"
        CANCELLED = "cancelled"

    job_type = models.CharField(max_length=32, choices=JOB_TYPE_CHOICES)
    payload = models.JSONField(default=dict)
    dedupe_key = models.CharField(max_length=200, unique=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="scheduled_jobs",
        help_text="NULL for system jobs; cascades on account deletion.",
    )
    run_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=Status.PENDING
    )
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.CharField(max_length=64, blank=True, default="")
    last_error = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    objects = models.Manager()  # replaced below by ScheduledJobManager

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "run_at"], name="sched_status_run_idx"),
            models.Index(fields=["job_type", "status"], name="sched_type_status_idx"),
        ]

    def __str__(self):
        return f"job #{self.pk} {self.job_type} [{self.status}]"

    @classmethod
    def claim_jobs(cls, worker_id, batch=25, lease_minutes=15, job_type=None):
        return cls.objects.claim_jobs(worker_id, batch, lease_minutes, job_type)

    @classmethod
    def complete_job(cls, job_id, outcome=None):
        cls.objects.complete_job(job_id, outcome)

    @classmethod
    def fail_job(cls, job_id, error_class, message_redacted):
        cls.objects.fail_job(job_id, error_class, message_redacted)

    @classmethod
    def release_job(cls, job_id):
        cls.objects.release_job(job_id)

    @classmethod
    def cancel_job(cls, job_id):
        cls.objects.cancel_job(job_id)

    def complete(self, outcome=None):
        type(self).objects.complete_job(self.pk, outcome)

    def fail(self, error_class, message_redacted):
        type(self).objects.fail_job(self.pk, error_class, message_redacted)

    def cancel(self):
        type(self).objects.cancel_job(self.pk)


class ScheduledJobManager(models.Manager):
    def create_dedupe(
        self,
        job_type,
        payload,
        dedupe_key,
        run_at,
        expires_at=None,
        owner=None,
        max_attempts=5,
    ):
        """Idempotent enqueue: returns True if a new job was created."""
        obj, created = self.get_or_create(
            dedupe_key=dedupe_key,
            defaults={
                "job_type": job_type,
                "payload": payload,
                "run_at": run_at,
                "expires_at": expires_at,
                "owner": owner,
                "max_attempts": max_attempts,
                "status": ScheduledJob.Status.PENDING,
            },
        )
        return created

    def claim_jobs(self, worker_id, batch=25, lease_minutes=15, job_type=None):
        """Atomically claim due pending jobs. Returns the claimed job rows.

        Exactly one worker can claim a given job: the conditional UPDATE
        only touches rows still PENDING with no recent lease. Portable
        across SQLite (single-writer lock) and PostgreSQL (row locks).
        """
        from django.db.models import F, Q

        now = timezone.now()
        lease_cutoff = now - timezone.timedelta(minutes=lease_minutes)
        qs = self.filter(
            run_at__lte=now,
        ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now)).filter(
            Q(status=ScheduledJob.Status.PENDING)
            | Q(
                status=ScheduledJob.Status.RUNNING,
                locked_at__lt=lease_cutoff,
            )
        )
        if job_type:
            qs = qs.filter(job_type=job_type)
        qs = qs.order_by("run_at")[:batch]
        ids = list(qs.values_list("id", flat=True))
        if not ids:
            return []
        updated = self.filter(
            id__in=ids
        ).filter(
            Q(status=ScheduledJob.Status.PENDING)
            | Q(
                status=ScheduledJob.Status.RUNNING,
                locked_at__lt=lease_cutoff,
            )
        ).update(
            status=ScheduledJob.Status.RUNNING,
            locked_at=now,
            locked_by=worker_id,
            attempts=F("attempts") + 1,
        )
        if updated == 0:
            return []
        return list(
            self.filter(
                id__in=ids,
                status=ScheduledJob.Status.RUNNING,
                locked_by=worker_id,
            )
        )

    def complete_job(self, job_id, outcome=None):
        self.filter(pk=job_id).update(
            status=ScheduledJob.Status.DONE, finished_at=timezone.now()
        )

    def fail_job(self, job_id, error_class, message_redacted):
        # M9 S-8: the attempt counter is incremented atomically via
        # F() in a SINGLE statement — the old read-modify-write
        # (first() -> job.attempts += 1 -> save()) lost increments when
        # a concurrent fail or lease steal raced this update (16
        # concurrent failures on the old code collapsed to attempts=1),
        # which could keep a job retrying past its cap. The terminal /
        # backoff decision uses attempts_after = pre-read + 1; under a
        # true race the derived schedule fields are last-writer-wins —
        # the counter itself stays exact. A row that vanished between
        # the read and the update simply isn't updated (no resurrection:
        # queryset .update() never inserts).
        from django.db.models import F

        job = self.filter(pk=job_id).first()
        if not job:
            return
        attempts_after = job.attempts + 1
        last_error = f"{error_class}: {message_redacted}"[:500]
        updates = {"attempts": F("attempts") + 1, "last_error": last_error}
        if (
            error_class in ("permanent", "ambiguous")
            or attempts_after >= job.max_attempts
        ):
            updates["status"] = ScheduledJob.Status.FAILED
            updates["finished_at"] = timezone.now()
        else:
            backoff_seconds = min(2 ** attempts_after * 10, 3600)
            updates.update(
                {
                    "status": ScheduledJob.Status.PENDING,
                    "locked_at": None,
                    "locked_by": "",
                    "run_at": timezone.now()
                    + timezone.timedelta(seconds=backoff_seconds),
                }
            )
        self.filter(pk=job_id).update(**updates)

    def release_job(self, job_id):
        self.filter(pk=job_id).update(
            status=ScheduledJob.Status.PENDING,
            locked_at=None,
            locked_by="",
        )

    def cancel_job(self, job_id):
        self.filter(pk=job_id).update(
            status=ScheduledJob.Status.CANCELLED,
            locked_at=None,
            locked_by="",
            finished_at=timezone.now(),
        )


ScheduledJob.objects = ScheduledJobManager()
ScheduledJob.objects.model = ScheduledJob


class InboundMessage(models.Model):
    """One inbound email classified by the mail pipeline (M5).

    Raw bodies are never stored: the redacted snippet (<=500 chars) and
    classification are recorded instead. All incoming mail is treated as
    untrusted; classification alone never establishes independent removal
    verification.
    """

    CLASSIFICATION_CHOICES = [
        ("delivery_failure", "Delivery failure"),
        ("auto_ack", "Automated acknowledgement"),
        ("identity_verification_required", "Identity verification required"),
        ("info_requested", "Additional information requested"),
        ("processing", "Processing"),
        ("rejected", "Rejected"),
        ("removal_confirmed", "Removal confirmed (broker's claim)"),
        ("ambiguous", "Ambiguous"),
    ]

    CONFIDENCE_CHOICES = [
        ("high", "High"),
        ("medium", "Medium"),
        ("low", "Low"),
    ]

    removal_request = models.ForeignKey(
        "RemovalRequest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inbound_messages",
    )
    mailbox_connection = models.ForeignKey(
        "MailboxConnection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inbound_messages",
        help_text="Connection the message was polled through (M8); NULL for legacy operator-path mail or after disconnect.",
    )
    classification = models.CharField(max_length=32, choices=CLASSIFICATION_CHOICES)
    confidence = models.CharField(max_length=16, choices=CONFIDENCE_CHOICES)
    snippet = models.TextField(help_text="Redacted snippet, <=500 chars.")
    message_id = models.CharField(max_length=255, blank=True, default="")
    source_uid = models.CharField(
        max_length=32, blank=True, default="", help_text="IMAP UID within the stored validity epoch (provenance only)."
    )
    uid_validity = models.CharField(
        max_length=64, blank=True, default="", help_text="UIDVALIDITY epoch the source_uid belongs to."
    )
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return f"inbound #{self.pk} {self.classification} [{self.confidence}]"


class MailboxConnection(models.Model):
    """A user-connected mailbox polled for removal-request replies (M8).

    The ``secret`` field stores AES-256-GCM ciphertext (``v1:`` format) of
    either an app password or a JSON OAuth token bundle, AAD-bound to the
    owning user AND this row, so a transplanted ciphertext fails closed.
    Rows are created first (``secret=""``), then ``set_secret`` writes the
    ciphertext once the pk exists. Key rotation is not implemented
    project-wide; rotating UNVEIL_MASTER_KEY orphans secrets exactly as it
    orphans profile ciphertext (spec §7.3).
    """

    class Provider:
        GMAIL = "gmail"
        OUTLOOK = "outlook"
        GENERIC = "generic"

    PROVIDER_CHOICES = [
        (Provider.GMAIL, "Gmail"),
        (Provider.OUTLOOK, "Outlook"),
        (Provider.GENERIC, "Generic IMAP"),
    ]

    class AuthMethod:
        APP_PASSWORD = "app_password"
        OAUTH2 = "oauth2"

    AUTH_METHOD_CHOICES = [
        (AuthMethod.APP_PASSWORD, "App password"),
        (AuthMethod.OAUTH2, "OAuth2"),
    ]

    class Status:
        ACTIVE = "active"
        UNVERIFIED = "unverified"
        ERROR = "error"

    STATUS_CHOICES = [
        (Status.ACTIVE, "Active"),
        (Status.UNVERIFIED, "Unverified"),
        (Status.ERROR, "Error"),
    ]

    class SyncStatus:
        NEVER = "never"
        OK = "ok"
        ERROR = "error"

    SYNC_STATUS_CHOICES = [
        (SyncStatus.NEVER, "Never"),
        (SyncStatus.OK, "OK"),
        (SyncStatus.ERROR, "Error"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mailbox_connections",
        help_text="NULL never; cascades on account deletion (ciphertext gone).",
    )
    provider = models.CharField(max_length=16, choices=PROVIDER_CHOICES)
    email_address = models.EmailField()
    auth_method = models.CharField(max_length=16, choices=AUTH_METHOD_CHOICES)
    secret = models.TextField(
        default="",
        blank=True,
        help_text="AES-256-GCM ciphertext (v1:) of the app password or OAuth token bundle; AAD-bound to user+connection.",
    )
    imap_host = models.CharField(
        max_length=255, blank=True, null=True, help_text="Generic-provider override; else from the provider adapter."
    )
    imap_port = models.IntegerField(blank=True, null=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=Status.ACTIVE
    )
    consecutive_auth_failures = models.PositiveSmallIntegerField(default=0)
    uid_validity = models.CharField(
        max_length=64, blank=True, default="", help_text="UIDVALIDITY epoch of the current cursor."
    )
    last_uid = models.BigIntegerField(
        default=0,
        help_text="Next UID eligible for processing: server UIDNEXT at bootstrap, max-processed+1 after sync; searches are inclusive from this value (forward-only, never a sweep).",
    )
    last_sync_at = models.DateTimeField(blank=True, null=True)
    last_sync_status = models.CharField(
        max_length=16, choices=SYNC_STATUS_CHOICES, default=SyncStatus.NEVER
    )
    last_error = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="Redacted message only; never credentials, tokens, or raw server data.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = [("user", "email_address")]

    def __str__(self):
        return f"mailbox {self.email_address} ({self.provider}/{self.status})"

    def secret_aad(self) -> bytes:
        return f"mailbox:{self.user_id}:{self.pk}".encode("utf-8")

    def set_secret(self, plaintext: str) -> None:
        if not self.user_id or not self.pk:
            raise VaultError("connection owner and pk are required before encryption")
        self.secret = encrypt_text(plaintext, aad=self.secret_aad())

    def get_secret(self) -> str:
        return decrypt_text(self.secret, aad=self.secret_aad())

    def is_oauth2(self) -> bool:
        return self.auth_method == self.AuthMethod.OAUTH2


class RateLimitEntry(models.Model):
    """One row of shared, database-backed rate-limit state.

    ``count`` requests have been recorded in the window that started at
    ``window_start``. Rows are updated atomically: the limiter reads
    under ``select_for_update()`` — a row lock on PostgreSQL, silently
    omitted on SQLite where write serialization and the retry loop
    provide the same guarantee (M7 review F1) — so concurrent
    application processes and threads cannot double-count or lose
    increments; the first use after a window expiry resets the row. Old
    rows are removed by ``cleanup()``, which ``tick`` runs on every
    scheduler pass (bounded table growth under IP-rotation floods, M7
    review F2).
    """

    key = models.CharField(max_length=200, unique=True)
    count = models.PositiveIntegerField(default=0)
    # Indexed for the tick pruning pass (cleanup deletes on window_start).
    window_start = models.DateTimeField(db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]

    def __str__(self) -> str:
        return f"rate limit {self.key}: count={self.count}"

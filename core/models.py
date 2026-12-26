import json

from django.conf import settings
from django.db import models

from .crypto import decrypt_text, encrypt_text


class Jurisdiction(models.Model):
    """Privacy-law jurisdiction. Deadlines are data, never assumptions:
    ``deadline_days`` stays null until sourced from an official text."""

    code = models.CharField(max_length=16, unique=True)
    name = models.CharField(max_length=120)
    law_name = models.CharField(max_length=200)
    deadline_days = models.PositiveIntegerField(null=True, blank=True)
    extension_days = models.PositiveIntegerField(null=True, blank=True)
    citation_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)
    verified_at = models.DateField(null=True, blank=True)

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
    removal_channels = models.JSONField(default=list)
    verification_notes = models.TextField(blank=True)
    requires_identity_document = models.BooleanField(default=False)
    parent_company = models.CharField(max_length=200, blank=True)
    source_url = models.URLField(blank=True)
    source_license = models.CharField(max_length=120, blank=True)
    last_verified_at = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=32, default="active")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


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

    def set_payload(self, payload: dict) -> None:
        self.payload_encrypted = encrypt_text(json.dumps(payload))

    def get_payload(self) -> dict:
        if not self.payload_encrypted:
            return {}
        return json.loads(decrypt_text(self.payload_encrypted))

    def __str__(self):
        return self.label


def profiles_for(user):
    """Owner-scoped profile queryset — the only sanctioned entry point."""
    return IdentityProfile.objects.filter(owner=user).order_by("label")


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
    state = models.CharField(max_length=32, choices=STATE_CHOICES, default="DRAFT")
    sent_at = models.DateTimeField(null=True, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True)
    next_action_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.broker.slug} [{self.state}]"

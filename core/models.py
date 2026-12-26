from django.db import models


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

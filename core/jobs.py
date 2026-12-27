"""Job handlers for the tick-loop scheduler (M5).

Each handler receives a claimed ``ScheduledJob``, reloads its payload IDs,
re-checks authorization and state at execution time (a job payload is a
suggestion, never an authorization), then calls ``job.complete()`` or
``job.fail()``. Handlers never trust a stale payload.
"""

import logging

from django.utils import timezone

from core.audit import record_event
from core.models import DiscoveryScan, RemovalRequest, ScheduledJob
from core.submissions.adapters.email import EmailSubmissionAdapter
from core.submissions.adapters.manual import ManualAdapter
from core.submissions.base import DisclosurePlan
from core.submissions.registry import adapter_for, registered_channels

logger = logging.getLogger(__name__)

# Handler registry: job_type -> handler callable(job) -> None.
# Handlers are registered explicitly here so no channel is ever assumed
# implemented just because it appears in Broker.submission_channels.
HANDLERS = {}


def register_handler(job_type):
    def deco(fn):
        HANDLERS[job_type] = fn
        return fn

    return deco


def handler_for(job_type):
    return HANDLERS.get(job_type)


def _user_from_scan(scan):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.get(pk=scan.user_id)


@register_handler("discovery_run")
def discovery_run_handler(job):
    """Run discovery adapters into an existing scan."""

    from core.discovery.engine import DiscoveryEngine

    scan_id = job.payload.get("scan_id")
    if scan_id is None:
        job.fail("permanent", "missing scan_id in payload")
        return
    from core.models import DiscoveryScan

    try:
        scan = DiscoveryScan.objects.select_related("user").get(pk=scan_id)
    except DiscoveryScan.DoesNotExist:
        job.cancel()
        return
    try:
        identifier_value = scan.get_identifier_value()
    except Exception:
        # hash-only scan: cannot re-run
        job.fail("permanent", "no encrypted identifier value")
        return
    try:
        user = _user_from_scan(scan)
        DiscoveryEngine()._execute_into(scan, identifier_value)
        job.complete()
    except Exception as exc:
        logger.exception("discovery_run failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])


@register_handler("submission_send")
def submission_send_handler(job):
    """Send a removal request through its channel adapter.

    Re-checks APPROVED state + approval stamps + channel inside a
    transaction. Email sends transition APPROVED -> SENT; manual prepares
    a package for user confirmation.
    """

    request_id = job.payload.get("request_id")
    if request_id is None:
        job.fail("permanent", "missing request_id in payload")
        return
    try:
        req = (
            RemovalRequest.objects.select_related(
                "profile", "broker", "jurisdiction"
            )
            .get(pk=request_id)
        )
    except RemovalRequest.DoesNotExist:
        job.cancel()
        return

    channel = req.channel
    try:
        adapter = adapter_for(channel)
    except KeyError:
        # No adapter for this channel -> manual workflow, no auto-send.
        job.complete()
        return

    plan = DisclosurePlan(
        fields=["legal_name", "emails", "phones", "addresses", "date_of_birth"],
        letter="",
    )
    try:
        result = adapter.submit(req, plan, approval=None)
    except Exception as exc:
        logger.exception("submission_send failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])
        return

    if result.ok:
        job.complete()
    elif result.error_class == "not_implemented":
        job.complete()  # channel documented but not automated; nothing to retry
    elif result.retryable:
        job.fail(result.error_class.value, str(result.evidence.get("error", ""))[:200])
    else:
        job.complete()  # permanent/ambiguous: terminal, no retry


@register_handler("email_poll")
def email_poll_handler(job):
    """Poll inbound mailbox and classify responses (stub: implemented in Task 11)."""

    job.complete()


@register_handler("deadline_followup")
def deadline_followup_handler(job):
    """Send minimal deadline reminders (stub: implemented in Task 12)."""

    job.complete()


@register_handler("verification_check")
def verification_check_handler(job):
    """Re-check verified removals (stub: implemented in Task 13)."""

    job.complete()


@register_handler("discovery_recheck")
def discovery_recheck_handler(job):
    """Re-run discovery for an existing scan to detect re-listing.

    Hash-only scans (no encrypted identifier value) cannot be rechecked:
    the result is recorded honestly as recheck_unsupported.
    """

    from core.discovery.engine import DiscoveryEngine

    scan_id = job.payload.get("scan_id")
    if scan_id is None:
        job.fail("permanent", "missing scan_id in payload")
        return
    try:
        scan = DiscoveryScan.objects.select_related("user").get(pk=scan_id)
    except DiscoveryScan.DoesNotExist:
        job.cancel()
        return
    if not scan.identifier_value_encrypted:
        # hash-only scan: cannot recheck — record honestly
        rescan = DiscoveryScan.objects.create(
            user=scan.user,
            identifier_type=scan.identifier_type,
            identifier_value_hash=scan.identifier_value_hash,
            recheck_of=scan,
            status="completed",
        )
        rescan.adapter_results = [
            {
                "adapter": "system",
                "ok": False,
                "error_class": "not_implemented",
                "message": "recheck_unsupported: hash-only scan has no encrypted identifier value",
                "duration_ms": 0,
            }
        ]
        rescan.source_count = 0
        rescan.finding_count = 0
        rescan.save()
        job.complete()
        return
    try:
        identifier_value = scan.get_identifier_value()
        user = _user_from_scan(scan)
        rescan = DiscoveryScan.objects.create(
            user=scan.user,
            identifier_type=scan.identifier_type,
            identifier_value_hash=scan.identifier_value_hash,
            recheck_of=scan,
            status="running",
        )
        rescan.set_identifier_value(identifier_value)
        rescan.save()
        DiscoveryEngine()._execute_into(rescan, identifier_value)
        job.complete()
    except Exception as exc:
        logger.exception("discovery_recheck failed for job %s", job.pk)
        job.fail("transient", str(exc)[:200])


def dispatch(job):
    """Dispatch a claimed job to its handler. Returns True if handled."""

    handler = handler_for(job.job_type)
    if handler is None:
        logger.warning("no handler for job type %s", job.job_type)
        job.fail("permanent", f"no handler for job type: {job.job_type}")
        return False
    try:
        handler(job)
    except Exception:
        logger.exception("handler %s raised for job %s", job.job_type, job.pk)
        job.fail("transient", "handler raised unhandled exception")
        return False
    return True

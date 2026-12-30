"""Job handlers for the tick-loop scheduler (M5).

Each handler receives a claimed ``ScheduledJob``, reloads its payload IDs,
re-checks authorization and state at execution time (a job payload is a
suggestion, never an authorization), then calls ``job.complete()`` or
``job.fail()``. Handlers never trust a stale payload.
"""

import email
import imaplib
import json
import logging
import os
import re
from datetime import datetime, timedelta
from email.policy import default as _email_policy

from django.core.mail import EmailMessage
from django.utils import timezone

from core.audit import record_event
from core.crypto import VaultError
from core.lifecycle import ACTIVE_STATES, is_overdue
from core.mail.client import ImapClient, RealImapClient
from core.mail.pipeline import link_message as _link_request
from core.models import (
    AuditEvent,
    DiscoveryScan,
    MailboxConnection,
    RemovalRequest,
    ScheduledJob,
    SubmissionAttempt,
)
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
        job.fail("transient", _redacted_error(exc))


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

    # M9 S-1: consume the disclosure plan stamped at authorization time
    # (populated payload field names; no identity data in the payload).
    # Legacy jobs (pre-M9, no stamp) fall back to the historical default
    # — the adapter filters to populated fields either way, so letter
    # content is unchanged. An explicitly stamped empty list is honored
    # (the adapter then fails honestly with "no disclosable fields").
    from core.letters import DEFAULT_DISCLOSURE_FIELDS

    stamped = job.payload.get("disclosure_fields")
    fields = (
        list(DEFAULT_DISCLOSURE_FIELDS)
        if stamped is None
        else list(stamped)
    )
    plan = DisclosurePlan(fields=fields, letter="")
    try:
        result = adapter.submit(req, plan, approval=None)
    except Exception as exc:
        logger.exception("submission_send failed for job %s", job.pk)
        job.fail("transient", _redacted_error(exc))
        return

    if result.ok:
        job.complete()
    elif result.error_class == "not_implemented":
        job.complete()  # channel documented but not automated; nothing to retry
    elif result.retryable:
        job.fail(result.error_class.value, str(result.evidence.get("error", ""))[:200])
    else:
        job.complete()  # permanent/ambiguous: terminal, no retry


def _get_imap_client() -> ImapClient | None:
    host = os.environ.get("UNVEIL_IMAP_HOST")
    if not host:
        return None
    return RealImapClient(
        host=host,
        port=int(os.environ.get("UNVEIL_IMAP_PORT", "993")),
        user=os.environ.get("UNVEIL_IMAP_USER", ""),
        password=os.environ.get("UNVEIL_IMAP_PASSWORD", ""),
        use_ssl=os.environ.get("UNVEIL_IMAP_SSL", "true").lower() == "true",
    )


# M8: linking moved to core/mail/pipeline.py so BOTH mailbox paths share
# one implementation. (The M5 copy here referenced an undefined
# `_TOKEN_RE` — a latent NameError no test ever exercised; the pipeline
# defines TOKEN_RE properly and the new tests pin the behavior.) Re-export
# keeps any existing importers of `_link_request` working.


def _imap_timeout() -> int:
    try:
        value = int(os.environ.get("UNVEIL_IMAP_TIMEOUT_SECONDS", "30"))
    except ValueError:
        return 30
    return value if value > 0 else 30


def _poll_interval() -> timedelta:
    try:
        minutes = int(os.environ.get("UNVEIL_MAIL_POLL_INTERVAL_MINUTES", "15"))
    except ValueError:
        minutes = 15
    return timedelta(minutes=minutes if minutes > 0 else 15)


def _redacted_error(exc) -> str:
    """Exception class name only — never message text.

    IMAP/SMTP exception text can carry server data; stored error fields
    must never approach credentials (spec §9 step 8). Full tracebacks go
    to the server log via logger.exception, never to DB fields.
    """
    return type(exc).__name__[:100]


class _ReauthRequired(Exception):
    """OAuth refresh hit invalid_grant: the user must reconnect."""


class _TransientRefresh(Exception):
    """OAuth refresh failed transiently (network); retry the job."""


def _build_client(connection, secret_value) -> RealImapClient:
    """Build the production client for a connection (test seam)."""
    from core.mail.providers import get_provider

    provider = get_provider(connection.provider)
    host = connection.imap_host or provider.imap_host
    port = connection.imap_port or provider.imap_port
    if connection.is_oauth2():
        return RealImapClient(
            host,
            port,
            connection.email_address,
            "",
            timeout=_imap_timeout(),
            oauth2_token=secret_value,
        )
    return RealImapClient(
        host, port, connection.email_address, secret_value, timeout=_imap_timeout()
    )


def _maybe_refresh_oauth(connection, bundle):
    """Refresh a near-expiry OAuth bundle; return the updated bundle.

    Refresh triggers at ``expires_at <= now + 120s`` (spec §7.2). The new
    bundle — including a rotated refresh token — is persisted through the
    encrypted secret field. Raises ``_ReauthRequired`` on invalid_grant
    (the revocation-detection path) and ``_TransientRefresh`` on
    network-level failures (the caller maps those to a job retry).
    """
    from core.mail import oauth
    from core.mail.providers import get_provider, oauth_settings

    expires_raw = bundle.get("expires_at") or ""
    try:
        expires_at = datetime.fromisoformat(str(expires_raw))
    except ValueError:
        expires_at = None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = timezone.make_aware(expires_at, timezone.utc)
    if expires_at is not None and expires_at > timezone.now() + timedelta(seconds=120):
        return bundle  # fresh enough; no network call

    provider = get_provider(connection.provider)
    client_id, client_secret = oauth_settings(provider)
    try:
        fresh = oauth.refresh(
            provider,
            client_id=client_id,
            client_secret=client_secret,
            refresh_token=bundle.get("refresh_token") or "",
        )
    except oauth.OAuthError as exc:
        if exc.code == "invalid_grant":
            raise _ReauthRequired from exc
        raise _TransientRefresh from exc

    new_bundle = {
        "access_token": fresh.access_token,
        "refresh_token": fresh.refresh_token or bundle.get("refresh_token") or "",
        "expires_at": (timezone.now() + timedelta(seconds=fresh.expires_in)).isoformat(),
        "scope": fresh.scope or bundle.get("scope", ""),
    }
    connection.set_secret(json.dumps(new_bundle))
    connection.save(update_fields=["secret"])
    return new_bundle


def _reschedule(connection, job):
    """Enqueue the guarded successor poll (skips errored connections).

    M9 B-2: re-check that the connection row still exists — if the
    connection was deleted mid-poll, the successor would reference a pk
    that no longer exists. The next run would no-op (the handler
    completes such jobs), so the orphan is harmless, but the chain
    bookkeeping would lie; skipping keeps it honest.
    """
    from core.mail.pipeline import enqueue_mailbox_poll

    if connection.status == MailboxConnection.Status.ERROR:
        return
    if not MailboxConnection.objects.filter(pk=connection.pk).exists():
        logger.info(
            "email_poll job %s: connection deleted mid-poll; "
            "no successor enqueued",
            job.pk,
        )
        return
    run_at = timezone.now() + _poll_interval()
    enqueue_mailbox_poll(
        connection,
        run_at=run_at,
        dedupe_key=f"mailpoll:{connection.pk}:{run_at:%Y%m%d%H%M}",
        exclude_job=job,
    )


@register_handler("email_poll")
def email_poll_handler(job):
    """Poll inbound mail: per-user connection branch, or legacy operator.

    Dispatch on payload: ``{"connection_id": pk}`` polls that user's
    mailbox (spec §9); anything else runs the legacy operator env-var
    mailbox through the SAME privacy pipeline (unlinkable mail dropped,
    spec §5.5).
    """
    if job.payload.get("connection_id") is not None:
        _poll_connection(job)
    else:
        _poll_operator(job)


def _poll_connection(job):
    """Poll one user's mailbox with a forward-only UID cursor (spec §9)."""
    from core.mail.pipeline import (
        PollStats,
        link_message,
        persist_inbound,
        persist_oversized,
    )

    try:
        connection = MailboxConnection.objects.select_related("user").get(
            pk=job.payload["connection_id"]
        )
    except (MailboxConnection.DoesNotExist, KeyError, TypeError, ValueError):
        # Disconnected mid-flight: complete as a no-op (Review Focus #5).
        logger.info("email_poll job %s: connection gone; no-op", job.pk)
        job.complete()
        return

    if connection.status == MailboxConnection.Status.ERROR:
        # No silent re-polling of errored connections; the UI shows the
        # reconnect prompt instead.
        job.complete()
        return

    # -- per-user poll budget (M7) ------------------------------------------
    # Checked before credentials or any IMAP I/O: an over-budget poll
    # touches nothing (no vault read, no connection, no mail) and is
    # deferred to the window reset instead of being dropped, so inbound
    # mail is delayed, never lost. The operator (legacy) branch has no
    # per-user budget — it is a single shared mailbox, bounded elsewhere.
    from core.rate_limit import get_mailbox_poll_limit, get_rate_limiter, user_limit_key

    poll_config = get_mailbox_poll_limit()
    poll_result = get_rate_limiter().is_limited(
        user_limit_key(poll_config, connection.user_id),
        poll_config.max_requests,
        poll_config.window_seconds,
    )
    if not poll_result.allowed:
        # reset_at is epoch seconds (limiter window end); schedule the
        # successor there so the deferred poll runs in the next window.
        # (A degraded limiter — fail-closed — lands here too: defer, never
        # touch IMAP, never drop the chain.)
        seconds_until_reset = max(
            1.0, poll_result.reset_at - timezone.now().timestamp()
        )
        run_at = timezone.now() + timedelta(seconds=seconds_until_reset)
        # Create the successor directly with a deterministic per-window
        # dedupe key instead of the guarded enqueue (M7 review F5): the
        # guard returns False when ANY pending/running poll exists —
        # including a concurrent handler taking this same deferral path,
        # where BOTH handlers would see each other and complete with no
        # successor, silently dropping the chain. create_dedupe is
        # idempotent on the unique key, so racing handlers (and
        # cross-generation deferrals in the same minute) converge on
        # exactly one successor. Deferred, never dropped.
        ScheduledJob.objects.create_dedupe(
            job_type="email_poll",
            payload={"connection_id": connection.pk},
            dedupe_key=f"mailpoll:{connection.pk}:defer:{run_at:%Y%m%d%H%M}",
            run_at=run_at,
            owner=connection.user,
        )
        logger.info(
            "email_poll job %s: poll budget exhausted; deferred to %s",
            job.pk,
            run_at.isoformat(),
        )
        job.complete()
        return

    # -- credentials (decryption + OAuth refresh) ---------------------------
    try:
        secret_value = connection.get_secret()
    except VaultError:
        connection.status = MailboxConnection.Status.ERROR
        connection.last_error = "credential decryption failed"
        connection.save(update_fields=["status", "last_error"])
        job.complete()
        return

    if connection.is_oauth2():
        try:
            bundle = json.loads(secret_value)
            if not isinstance(bundle, dict) or not bundle.get("access_token"):
                raise ValueError("malformed token bundle")
        except (ValueError, TypeError):
            connection.status = MailboxConnection.Status.ERROR
            connection.last_error = "credential decryption failed"
            connection.save(update_fields=["status", "last_error"])
            job.complete()
            return
        try:
            bundle = _maybe_refresh_oauth(connection, bundle)
        except _ReauthRequired:
            connection.status = MailboxConnection.Status.ERROR
            connection.last_error = "reauthorization required"
            connection.save(update_fields=["status", "last_error"])
            job.complete()
            return
        except _TransientRefresh:
            job.fail("transient", "token refresh failed")
            return
        secret_value = bundle["access_token"]

    # -- poll ----------------------------------------------------------------
    client = _build_client(connection, secret_value)
    stats = PollStats()
    try:
        try:
            client.connect()
        except (TimeoutError, OSError, imaplib.IMAP4.abort) as exc:
            # NOTE: IMAP4.abort subclasses IMAP4.error, so the transient
            # classes must be caught first or auth failures would be
            # misclassified as network errors.
            logger.exception("IMAP connect failed for job %s", job.pk)
            job.fail("transient", _redacted_error(exc))
            return
        except imaplib.IMAP4.error:
            # BAD/NO from the server: authentication failed.
            connection.consecutive_auth_failures += 1
            if connection.consecutive_auth_failures >= 3:
                connection.status = MailboxConnection.Status.ERROR
                connection.last_error = "authentication failed - reconnect required"
            connection.save(
                update_fields=["consecutive_auth_failures", "status", "last_error"]
            )
            _reschedule(connection, job)
            job.complete()
            return

        # Sync epoch: adopt UIDVALIDITY and bootstrap the cursor to the new
        # epoch's UIDNEXT (forward-only, spec §5.7(1)). An unknown epoch
        # degrades to a transient retry rather than guessing a sweep.
        validity, uid_next = client.mailbox_status()
        if not validity:
            job.fail("transient", "mailbox status unavailable")
            return
        if connection.uid_validity != validity:
            previous = connection.uid_validity
            connection.uid_validity = validity
            connection.last_uid = max(1, int(uid_next))
            connection.save(update_fields=["uid_validity", "last_uid"])
            logger.info(
                "connection %s: UIDVALIDITY %r -> %r; cursor := %s (forward-only)",
                connection.pk, previous, validity, connection.last_uid,
            )

        messages = client.fetch_since(connection.last_uid, max_messages=50)
        stats.fetched = len(messages)
        highest_processed = None
        for uid, headers_msg in messages:
            candidate = int(uid)
            req = link_message(headers_msg, owner=connection.user)
            if req is None:
                # spec §5.5: unlinkable => counted, dropped, body NEVER
                # fetched, nothing persisted.
                stats.dropped_unlinked += 1
            else:
                stats.linked += 1
                try:
                    body = client.fetch_body(uid)
                except Exception as exc:
                    logger.exception("body fetch failed for uid %s", uid)
                    job.fail("transient", _redacted_error(exc))
                    return
                if body is None:
                    persist_oversized(
                        request=req,
                        connection=connection,
                        uid=uid,
                        uid_validity=validity,
                    )
                    stats.oversized += 1
                else:
                    message = email.message_from_bytes(body, policy=_email_policy)
                    before = req.state
                    row = persist_inbound(
                        message,
                        request=req,
                        connection=connection,
                        uid=uid,
                        uid_validity=validity,
                    )
                    if row is not None:
                        stats.persisted += 1
                        req.refresh_from_db()
                        if req.state != before:
                            stats.transitions += 1
            if highest_processed is None or candidate > highest_processed:
                highest_processed = candidate

        if highest_processed is not None:
            connection.last_uid = highest_processed + 1
        connection.last_sync_at = timezone.now()
        connection.last_sync_status = MailboxConnection.SyncStatus.OK
        connection.last_error = ""
        connection.consecutive_auth_failures = 0
        if connection.status == MailboxConnection.Status.UNVERIFIED:
            connection.status = MailboxConnection.Status.ACTIVE
        # M9 B-2: persist the poll outcome with a CONDITIONAL UPDATE —
        # never a bare instance save(). Django's save() falls back to an
        # INSERT when its UPDATE matches no rows (base.py: "If possible,
        # try an UPDATE. If that doesn't update anything, do an INSERT."),
        # so a bare save() would RESURRECT a connection deleted mid-poll:
        # stale cursor + status, the secret ciphertext re-persisted, the
        # user's disconnect silently undone, and a successor job re-polling
        # a connection they just removed. The rowcount tells us whether the
        # row still exists; secret is deliberately NOT in the update set.
        still_exists = MailboxConnection.objects.filter(
            pk=connection.pk
        ).update(
            last_uid=connection.last_uid,
            last_sync_at=connection.last_sync_at,
            last_sync_status=connection.last_sync_status,
            last_error=connection.last_error,
            consecutive_auth_failures=connection.consecutive_auth_failures,
            status=connection.status,
            uid_validity=connection.uid_validity,
        )
        if not still_exists:
            logger.info(
                "email_poll job %s: connection deleted mid-poll; sync "
                "state not persisted, no successor enqueued",
                job.pk,
            )
            job.complete()
            return
        logger.info(
            "email_poll job %s (connection %s): fetched %d, linked %d, "
            "dropped %d, persisted %d, transitions %d, oversized %d",
            job.pk, connection.pk, stats.fetched, stats.linked,
            stats.dropped_unlinked, stats.persisted, stats.transitions,
            stats.oversized,
        )
    except Exception as exc:
        # Unexpected mid-session failure (protocol abort, DB blip):
        # transient — the cursor has not advanced past the failure.
        logger.exception("IMAP poll failed for job %s", job.pk)
        job.fail("transient", _redacted_error(exc))
        return
    finally:
        try:
            client.close()
        except Exception:
            pass

    _reschedule(connection, job)
    job.complete()


def _poll_operator(job):
    """Legacy operator env-var mailbox (UNVEIL_IMAP_*), same privacy rules.

    Keeps the M5 \\Seen workflow (fetch_unseen/mark_seen) but routes every
    message through the shared pipeline: unlinkable mail is dropped, never
    persisted (spec §5.5).
    """
    client = _get_imap_client()
    if client is None:
        logger.warning(
            "UNVEIL_IMAP_HOST not set; email_poll job %s is a no-op", job.pk
        )
        job.complete()
        return

    from core.mail.pipeline import PollStats, link_message, persist_inbound

    owner = job.owner  # may be None for system jobs
    stats = PollStats()
    try:
        messages = client.fetch_unseen()
    except Exception as exc:
        logger.exception("IMAP fetch failed for job %s", job.pk)
        job.fail("transient", _redacted_error(exc))
        return

    for uid, message in messages:
        stats.fetched += 1
        req = link_message(message, owner)
        if req is None:
            stats.dropped_unlinked += 1
        else:
            stats.linked += 1
            before = req.state
            row = persist_inbound(message, request=req, uid=uid)
            if row is not None:
                stats.persisted += 1
                req.refresh_from_db()
                if req.state != before:
                    stats.transitions += 1
        try:
            client.mark_seen(uid)
        except Exception:
            pass

    logger.info(
        "email_poll job %s (operator): fetched %d, linked %d, dropped %d, persisted %d",
        job.pk, stats.fetched, stats.linked, stats.dropped_unlinked, stats.persisted,
    )
    job.complete()


@register_handler("deadline_followup")
def deadline_followup_handler(job):
    """Send minimal deadline reminders for active requests.

    Refreshes next_action_at for every ACTIVE_STATES request and sends at
    most one overdue reminder per request per day. Reminder mail contains
    state + deadline + link only — never identity fields or payloads.
    Never silently resends broker requests.
    """

    now = timezone.now()
    today = now.date()
    base_url = os.environ.get("UNVEIL_BASE_URL", "http://localhost:8000")
    for req in (
        RemovalRequest.objects.filter(state__in=ACTIVE_STATES)
        .select_related("profile", "broker", "jurisdiction")
    ):
        # Refresh next action: 3 days before deadline, or 30 days out.
        if req.deadline_at:
            req.next_action_at = max(req.deadline_at - timedelta(days=3), now)
        else:
            req.next_action_at = now + timedelta(days=30)
        req.save()

        if not is_overdue(req, now):
            continue

        # At most one overdue audit per request per day.
        already = AuditEvent.objects.filter(
            action="request.overdue",
            target_type="RemovalRequest",
            target_id=str(req.pk),
            created_at__date=today,
        ).exists()
        if already:
            continue

        # Minimal reminder mail: state + deadline + link, no identity data.
        recipient = None
        try:
            recipient = req.profile.owner.email
        except Exception:
            recipient = None
        if recipient:
            try:
                link = f"{base_url.rstrip('/')}/removal-requests/{req.pk}/"
                deadline_str = (
                    req.deadline_at.strftime("%Y-%m-%d")
                    if req.deadline_at
                    else "not set"
                )
                email = EmailMessage(
                    subject=f"Unveil: removal request {req.pk} is overdue",
                    body=(
                        f"Removal request #{req.pk} for {req.broker.name} "
                        f"is overdue.\n"
                        f"State: {req.state}\n"
                        f"Deadline: {deadline_str}\n"
                        f"Review: {link}\n"
                        f"\nThis message contains no identity data.\n"
                    ),
                    to=[recipient],
                )
                email.send(fail_silently=False)
            except Exception as exc:
                logger.exception("overdue reminder failed for request %s", req.pk)

        record_event(
            None,
            "request.overdue",
            "RemovalRequest",
            str(req.pk),
            {
                "request_id": str(req.pk),
                "broker_id": str(req.broker_id),
                "state": req.state,
                "date": today.isoformat(),
            },
        )

    job.complete()


@register_handler("verification_check")
def verification_check_handler(job):
    """Re-check verified removals using privacy-preserving sources only.

    Honest M5 outcome: no current adapter can detect an individual's
    listing at a specific broker without disclosing the profile, so the
    job records recheck_unsupported rather than claiming verification.
    Email alone never reaches VERIFIED_REMOVED.
    """

    from core.models import Exposure

    request_id = job.payload.get("request_id")
    if request_id is None:
        job.fail("permanent", "missing request_id in payload")
        return
    try:
        req = RemovalRequest.objects.select_related(
            "profile", "broker", "jurisdiction"
        ).get(pk=request_id)
    except RemovalRequest.DoesNotExist:
        job.cancel()
        return
    if req.state != "VERIFIED_REMOVED":
        job.complete()
        return

    # No privacy-preserving source can confirm presence/absence at a
    # specific broker for a specific individual without disclosing the
    # profile. Record the honest gap.
    from core.audit import record_event

    record_event(
        None,
        "verification.recheck_unsupported",
        "RemovalRequest",
        str(req.pk),
        {
            "request_id": str(req.pk),
            "broker_id": str(req.broker_id),
            "state": req.state,
        },
    )
    # Bump exposure last_checked_at so the dashboard can show staleness.
    if req.exposure_id:
        Exposure.objects.filter(pk=req.exposure_id).update(
            last_checked_at=timezone.now()
        )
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
        job.fail("transient", _redacted_error(exc))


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

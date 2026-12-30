"""Rate limiting and abuse prevention for Unveil.

Provides configurable rate limiting for anonymous and authenticated endpoints,
resource protection, outbound email budgets, and job scheduling limits. All
limits are configurable via environment variables with sensible defaults.

Privacy: Rate limit state contains no sensitive identity data. Keys use
hashed IPs or opaque ids — never raw IPs, usernames, or message contents —
and counters expire with their window.

Architecture: enforcement is DATABASE-BACKED by default (``DatabaseRateLimiter``
over the ``RateLimitEntry`` table, SQLite in development / PostgreSQL in
production), so every worker and process enforces the same counters — there is
no in-memory-only default that silently fails across workers. The in-memory
``RateLimiter`` remains available as an explicit opt-in for single-instance
operators via ``set_rate_limiter()``. Enforcement fails closed: if the
database is unavailable, requests are blocked rather than silently admitted.
"""

import datetime
import hashlib
import logging
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from functools import wraps
from typing import Optional

from django.conf import settings
from django.db import IntegrityError, OperationalError, transaction
from django.http import JsonResponse
from django.utils import timezone

from core.models import RateLimitEntry

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _env_int(name: str, default: int) -> int:
    """Read an integer from environment with a default fallback."""
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class RateLimitConfig:
    """Configuration for a rate limit tier."""

    max_requests: int
    window_seconds: int
    key_prefix: str
    block_message: str = "Rate limit exceeded. Please try again later."


@dataclass(frozen=True)
class RateLimitResult:
    """Result of a rate limit check.

    ``degraded`` marks a fail-closed enforcement error (the limiter's own
    database failed): the request must not proceed, but callers can tell
    this apart from genuine exhaustion and retry instead of dropping work
    (M7 review F3).
    """

    allowed: bool
    remaining: int
    reset_at: float
    limit: int
    degraded: bool = False


# ---------------------------------------------------------------------------
# Rate limiter core
# ---------------------------------------------------------------------------


class RateLimiter:
    """In-memory rate limiter with sliding window algorithm.

    Thread-safe for single-instance deployments. The clock is injectable
    for deterministic testing.

    For multi-instance deployments, replace get_rate_limiter() with a
    shared-backend implementation (Redis, etc.). The contract is:
    is_limited(key, max_requests, window_seconds) -> RateLimitResult.
    """

    # Maximum number of distinct keys to track before forcing cleanup.
    # Prevents unbounded memory growth from IP rotation attacks.
    MAX_TRACKED_KEYS = 10_000

    def __init__(self, clock=None):
        self._lock = threading.Lock()
        self._requests = defaultdict(list)  # key -> [timestamps]
        self._clock = clock or time.time

    def is_limited(
        self,
        key: str,
        max_requests: int,
        window_seconds: int,
    ) -> RateLimitResult:
        """Check if a key has exceeded its rate limit.

        Uses sliding window algorithm: tracks timestamps of recent requests
        and counts only those within the window. Records the request if
        allowed.
        """
        now = self._clock()
        window_start = now - window_seconds

        with self._lock:
            # Bound memory under an IP-rotation attack: if we're tracking too
            # many distinct keys, drop the least-recently-used half. Actively
            # used keys have recent timestamps and sort last, so they survive.
            if len(self._requests) >= self.MAX_TRACKED_KEYS:
                self._evict_lru()

            # Clean old entries and count recent ones
            timestamps = self._requests[key]
            timestamps[:] = [t for t in timestamps if t > window_start]

            current_count = len(timestamps)

            if current_count >= max_requests:
                # Rate limit exceeded
                oldest_in_window = timestamps[0] if timestamps else now
                reset_at = oldest_in_window + window_seconds
                return RateLimitResult(
                    allowed=False,
                    remaining=0,
                    reset_at=reset_at,
                    limit=max_requests,
                )

            # Allow and record this request
            timestamps.append(now)
            remaining = max_requests - current_count - 1
            reset_at = now + window_seconds

            return RateLimitResult(
                allowed=True,
                remaining=remaining,
                reset_at=reset_at,
                limit=max_requests,
            )

    def _evict_lru(self) -> None:
        """Drop the least-recently-used half of tracked keys.

        Must be called under lock. Binds memory when distinct-key count hits
        MAX_TRACKED_KEYS (e.g., an attacker rotating source IPs). Keys are
        ordered by their most recent activity; the oldest half is removed.
        Keys with no timestamps (already-empty windows) are removed first.
        """
        if not self._requests:
            return

        def last_activity(key):
            timestamps = self._requests[key]
            return timestamps[-1] if timestamps else 0.0

        keys_by_age = sorted(self._requests.keys(), key=last_activity)
        to_remove = max(1, len(keys_by_age) // 2)
        for key in keys_by_age[:to_remove]:
            del self._requests[key]

    def record(self, key: str, when: Optional[float] = None) -> None:
        """Record a single event against a key without checking the limit.

        Used for failure-based counting (e.g., failed login attempts):
        the event is recorded, and a later is_exceeded() check decides
        whether the key is blocked.
        """
        now = when if when is not None else self._clock()
        with self._lock:
            self._requests[key].append(now)

    def is_exceeded(self, key: str, max_requests: int, window_seconds: int) -> bool:
        """Return True if the key is at/over the limit. Does NOT record.

        Unlike is_limited(), this is a pure check: allowed callers stay
        allowed until failures are recorded through record().
        """
        now = self._clock()
        window_start = now - window_seconds
        with self._lock:
            timestamps = self._requests.get(key, [])
            recent = [t for t in timestamps if t > window_start]
            return len(recent) >= max_requests

    def reset(self, key: str) -> None:
        """Reset the rate limit for a key."""
        with self._lock:
            self._requests.pop(key, None)

    def cleanup(self, max_age_seconds: int = 3600) -> None:
        """Remove old entries to prevent memory leaks.

        Should be called periodically (e.g., via management command).
        """
        cutoff = self._clock() - max_age_seconds
        with self._lock:
            for key in list(self._requests.keys()):
                timestamps = self._requests[key]
                timestamps[:] = [t for t in timestamps if t > cutoff]
                if not timestamps:
                    del self._requests[key]

    def peek(self, key: str, window_seconds: int) -> Optional[int]:
        """Return current request count for a key without recording.

        Useful for testing and monitoring. Returns None if key not tracked.
        """
        now = self._clock()
        window_start = now - window_seconds
        with self._lock:
            timestamps = self._requests.get(key)
            if timestamps is None:
                return None
            return len([t for t in timestamps if t > window_start])


class DatabaseRateLimiter:
    """Shared, database-backed rate limiter.

    State lives in ``RateLimitEntry`` (one row per key), so any number of
    application processes and threads enforce the same counters -- no Redis,
    no in-memory state that silently diverges across workers.

    ``is_limited`` is atomic: the whole check runs inside
    ``transaction.atomic()``, the row is read under
    ``select_for_update()`` (compiled to ``SELECT ... FOR UPDATE`` on
    PostgreSQL, silently omitted on SQLite where write serialization plus
    the retry loop provide the same guarantee — M7 review F1), and the
    fixed-window row is created under the unique-key constraint
    (concurrent creates collide and retry against the winner) and
    updated in place — so concurrent checks on the same key never lose an
    increment on either backend. It is a fixed-window counter: the first
    request in a window resets the row, later requests increment it. Up
    to ``max_requests`` pass per window; at most ``2 * max_requests``
    can pass across a window boundary -- a documented, honest trade-off
    for a single row per key (a sliding window would need one row per
    request, an unbounded write load under flood).

    On any database error the limiter fails closed: the request is
    blocked, never silently admitted. A create-time row collision under
    PostgreSQL aborts the transaction; the retry loop re-tries against the
    fresh row, and after retries are exhausted the request is blocked.
    """

    # Create-time collisions are genuinely rare; three retries is plenty.
    MAX_RETRIES = 3
    # record() is advisory (failed-login counting): it assumes a one-hour
    # window, matching every current tier (all tiers key windows to an
    # hour). Callers that need another window use is_limited instead.
    DEFAULT_RECORD_WINDOW_SECONDS = 3600

    def __init__(self, clock=None):
        self._clock = clock or timezone.now

    # ---- enforcement ------------------------------------------------------

    def is_limited(
        self,
        key: str,
        max_requests: int,
        window_seconds: int,
    ) -> RateLimitResult:
        window = datetime.timedelta(seconds=window_seconds)
        now = self._clock()
        for attempt in range(self.MAX_RETRIES):
            try:
                entry, count_after = self._bump(key, now, window)
                break
            except (IntegrityError, OperationalError):
                # Concurrent row creation or lock contention: retry once the
                # other transaction has committed. A short sleep lets the
                # holder finish (sqlite busy timeouts alone would make
                # blocked requests wait seconds; this keeps failures fast).
                if attempt + 1 < self.MAX_RETRIES:
                    time.sleep(0.005)
                continue
            except Exception as exc:  # DB down, etc.: fail closed, block.
                logger.warning("rate-limit database error: %s", exc)
                return RateLimitResult(
                    allowed=False,
                    remaining=0,
                    reset_at=time.time() + window_seconds,
                    limit=max_requests,
                )
        else:
            # Retries exhausted: fail closed.
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_at=time.time() + window_seconds,
                limit=max_requests,
            )

        allowed = count_after <= max_requests
        remaining = max(0, max_requests - count_after)
        reset_at = (entry.window_start + window).timestamp()
        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            reset_at=reset_at,
            limit=max_requests,
        )

    def _bump(self, key: str, now, window: datetime.timedelta):
        """Atomically count one request in the current window.

        Returns ``(entry, count_after)``. Called only from ``is_limited``
        (which supplies the window), so the row's window length is known.

        The row is read under ``select_for_update()``: on PostgreSQL
        (READ COMMITTED) an unlocked read-modify-write loses increments
        and over-admits at window rollover (M7 review F1, Critical).
        Django compiles this to ``SELECT ... FOR UPDATE`` on backends
        with row locks and silently omits it on SQLite, where write
        serialization plus the caller's retry loop provide the same
        guarantee — so the fix changes nothing on SQLite and closes the
        race on PostgreSQL.
        """
        window_start = now - window
        with transaction.atomic():
            entry = (
                RateLimitEntry.objects.select_for_update()
                .filter(key=key)
                .first()
            )
            if entry is None:
                try:
                    entry = RateLimitEntry.objects.create(
                        key=key, count=1, window_start=now,
                    )
                except IntegrityError:
                    # Another transaction created the row first: retry.
                    raise
                return entry, 1
            if entry.window_start <= window_start:
                # Window expired: start a fresh window at this request.
                entry.count = 1
                entry.window_start = now
            else:
                entry.count += 1
            entry.save(
                update_fields=["count", "window_start", "updated_at"]
            )
            return entry, entry.count

    # ---- advisory counters (failed-login counting, probes) ----------------

    def record(self, key: str, when=None, window_seconds: int = 3600) -> None:
        """Record one event (e.g. a failed login) in the current window.

        Advisory only: never blocks, and never raises (M7 review F8) —
        it feeds the ``user_login_failed`` signal, where an exception
        would turn a failed login into a 500. Any database error type is
        swallowed after the retry budget. The default one-hour window
        matches every current tier (all tier windows are an hour);
        callers that need another window should use ``is_limited``.
        """
        now = when if when is not None else self._clock()
        window = datetime.timedelta(seconds=window_seconds)
        for attempt in range(self.MAX_RETRIES):
            try:
                self._bump(key, now, window)
                return
            except (IntegrityError, OperationalError):
                if attempt + 1 < self.MAX_RETRIES:
                    time.sleep(0.005)
                continue
            except Exception as exc:  # noqa: BLE001 - advisory contract
                logger.warning(
                    "rate-limit record failed (advisory, not counted): %s",
                    type(exc).__name__,
                )
                return
        # Retries exhausted: the count is advisory, so give up silently.

    def is_exceeded(
        self, key: str, max_requests: int, window_seconds: int
    ) -> bool:
        """Pure probe: True if the key is at/over the limit. Does not record."""
        now = self._clock()
        window_start = now - datetime.timedelta(seconds=window_seconds)
        with transaction.atomic():
            entry = (
                RateLimitEntry.objects.select_for_update()
                .filter(key=key)
                .first()
            )
        if entry is None or entry.window_start <= window_start:
            return False
        return entry.count >= max_requests

    def reset(self, key: str) -> None:
        """Reset the rate limit for a key."""
        with transaction.atomic():
            RateLimitEntry.objects.filter(key=key).delete()

    def cleanup(self, max_age_seconds: int = 3600) -> None:
        """Remove rows whose window started long ago.

        Available for a periodic operator job; the table self-bounds
        because rows are reused within their window.
        """
        cutoff = self._clock() - datetime.timedelta(seconds=max_age_seconds)
        with transaction.atomic():
            RateLimitEntry.objects.filter(window_start__lt=cutoff).delete()

    def peek(self, key: str, window_seconds: int) -> Optional[int]:
        """Return current request count for a key without recording.

        Useful for testing and monitoring. Returns None if key not tracked
        or its window has expired.
        """
        now = self._clock()
        window_start = now - datetime.timedelta(seconds=window_seconds)
        entry = RateLimitEntry.objects.filter(key=key).first()
        if entry is None or entry.window_start <= window_start:
            return None
        return entry.count


# ---------------------------------------------------------------------------
# Global limiter (injectable for tests)
# ---------------------------------------------------------------------------

_rate_limiter = DatabaseRateLimiter()


def get_rate_limiter() -> RateLimiter:
    """Get the global rate limiter instance."""
    return _rate_limiter


def set_rate_limiter(limiter: RateLimiter) -> None:
    """Replace the global rate limiter (for testing or custom backends)."""
    global _rate_limiter
    _rate_limiter = limiter


# ---------------------------------------------------------------------------
# Client IP extraction
# ---------------------------------------------------------------------------


def get_client_ip(request) -> str:
    """Extract client IP from request, handling proxies safely.

    Respects X-Forwarded-For only when USE_X_FORWARDED_FOR is True in
    settings. This prevents IP spoofing via forged headers when running
    directly (no trusted proxy).

    When behind a trusted reverse proxy, set USE_X_FORWARDED_FOR = True
    and configure the proxy to strip/overwrite client-supplied XFF headers.
    """
    if getattr(settings, "USE_X_FORWARDED_FOR", False):
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if xff:
            # Take the first IP in the chain (original client).
            # The proxy should have validated/overwritten subsequent entries.
            ip = xff.split(",")[0].strip()
            if ip:
                return ip

    # Fall back to REMOTE_ADDR (the actual TCP connection peer)
    return request.META.get("REMOTE_ADDR", "unknown")


def _hash_ip(ip: str) -> str:
    """Hash an IP address for use as a rate limit key.

    Prevents raw IP addresses from persisting in rate limit state.
    Truncated to 16 hex chars (64 bits) — sufficient uniqueness for
    rate limiting without storing the full address.
    """
    return hashlib.sha256(ip.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Rate limit checking
# ---------------------------------------------------------------------------


def check_rate_limit(
    request,
    config: RateLimitConfig,
    user_id: Optional[int] = None,
) -> RateLimitResult:
    """Check rate limit for a request.

    Args:
        request: The HTTP request
        config: Rate limit configuration
        user_id: Optional user ID (for authenticated per-user limits).
                 When provided, the limit is per-user rather than per-IP,
                 so shared networks (NAT, corporate proxies, IPv6 /64s)
                 don't cause false positives.

    Returns:
        RateLimitResult indicating whether the request is allowed
    """
    if user_id:
        # Authenticated: per-user limit (not IP-based)
        key = user_limit_key(config, user_id)
    else:
        # Anonymous: per-IP limit (hashed)
        ip = get_client_ip(request)
        key = f"{config.key_prefix}:ip:{_hash_ip(ip)}"

    limiter = get_rate_limiter()
    return limiter.is_limited(key, config.max_requests, config.window_seconds)


def user_limit_key(config: RateLimitConfig, user_id: int) -> str:
    """Per-user key for a config: ``<prefix>:user:<id>``.

    Single source of truth for the key schema (check_rate_limit and the
    job/scheduler paths that have no request object share it).
    """
    return f"{config.key_prefix}:user:{user_id}"


# ---------------------------------------------------------------------------
# Predefined rate limit configurations
# ---------------------------------------------------------------------------
# All values are overridable via environment variables. See settings.py
# for the full list of UNVEIL_RATE_LIMIT_* variables.


def get_signup_limit() -> RateLimitConfig:
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_SIGNUP_PER_HOUR", 5),
        window_seconds=3600,
        key_prefix="rl:signup",
        block_message="Too many signup attempts. Please try again later.",
    )


def get_login_limit() -> RateLimitConfig:
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR", 20),
        window_seconds=3600,
        key_prefix="rl:login",
        block_message="Too many login attempts. Please try again later.",
    )


def get_login_account_limit() -> RateLimitConfig:
    """Per-account login attempt limit (prevents targeted brute force)."""
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR", 10),
        window_seconds=3600,
        key_prefix="rl:login_acct",
        block_message="Too many login attempts for this account.",
    )


def get_password_reset_limit() -> RateLimitConfig:
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_PASSWORD_RESET_PER_HOUR", 3),
        window_seconds=3600,
        key_prefix="rl:password_reset",
        block_message="Too many password reset requests. Please try again later.",
    )


def get_password_change_limit() -> RateLimitConfig:
    """Per-user limit for password-change POSTs.

    A session-holding attacker (stolen session) could otherwise grind
    password changes or hammer the endpoint; keyed per-user so shared
    networks never cause false positives.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_PASSWORD_CHANGE_PER_HOUR", 10),
        window_seconds=3600,
        key_prefix="rl:password_change",
        block_message="Too many password change attempts. Please try again later.",
    )


def get_password_reset_confirm_limit() -> RateLimitConfig:
    """Per-IP limit for password-reset confirm POSTs.

    Keyed per-IP (the request is anonymous by nature) and checked before
    token validation, so the 429 is identical for valid and invalid links
    — no account or token existence leaks through the throttle.
    """
    return RateLimitConfig(
        max_requests=_env_int(
            "UNVEIL_RATE_LIMIT_PASSWORD_RESET_CONFIRM_PER_HOUR", 5
        ),
        window_seconds=3600,
        key_prefix="rl:password_reset_confirm",
        block_message="Too many password reset attempts. Please try again later.",
    )


def get_account_delete_limit() -> RateLimitConfig:
    """Per-user limit for account-deletion POSTs.

    Bounded per-user: a compromised session must not be able to grind the
    deletion endpoint, and throttled requests never change account state.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_ACCOUNT_DELETE_PER_HOUR", 5),
        window_seconds=3600,
        key_prefix="rl:account_delete",
        block_message="Too many account deletion attempts. Please try again later.",
    )


def get_mailbox_poll_limit() -> RateLimitConfig:
    """Per-user mailbox-poll budget (polls per hour).

    Checked inside the ``email_poll`` job handler: an over-budget poll is
    deferred to the next window (re-enqueued at reset), never dropped, so
    no inbound mail is lost — only delayed. Bounds IMAP traffic per
    account so one mailbox cannot flood the provider or the scheduler.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_MAILBOX_POLL_PER_HOUR", 24),
        window_seconds=3600,
        key_prefix="rl:mailbox_poll",
        block_message="Mailbox poll budget exhausted. Please try again later.",
    )


def get_email_limit_per_user() -> RateLimitConfig:
    """Per-user outbound email budget (send attempts per hour).

    A compromised account must not be able to spend other users' relay
    capacity. Checked by BOTH send paths (scheduler adapter and the
    ``send_removal`` CLI) before any SMTP I/O.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR", 20),
        window_seconds=3600,
        key_prefix="rl:email",
        block_message="Email budget exhausted. Please try again later.",
    )


def get_email_limit_global() -> RateLimitConfig:
    """Global outbound email budget (send attempts per hour, all users).

    Protects the operator's SMTP relay from becoming a spam source no
    matter how many accounts are compromised. Keyed as a single global
    counter (``rl:email:global``), not per-IP or per-user.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR", 100),
        window_seconds=3600,
        key_prefix="rl:email",
        block_message="Email budget exhausted. Please try again later.",
    )


# Email-budget states (M7). Exhaustion is terminal for the window; a
# degraded limiter is a fail-closed enforcement error and must be
# retried, never mistaken for exhaustion (M7 review F3).
BUDGET_OK = "ok"
BUDGET_EXHAUSTED = "exhausted"
BUDGET_DEGRADED = "degraded"


def email_budget_state(user_id: int) -> str:
    """Check/consume one outbound-email slot for ``user_id`` (M7).

    Per-user budget first (a compromised account cannot drain the shared
    one), then the global relay budget. Both counters record send
    *attempts*: a send that fails after this call still consumed its
    slot — conservative against SMTP-relay abuse.

    Returns ``BUDGET_OK`` when the send may proceed, ``BUDGET_EXHAUSTED``
    when either budget is spent, or ``BUDGET_DEGRADED`` when the limiter
    itself failed. The caller MUST NOT send on anything but ``BUDGET_OK``
    (fail closed), must not treat an exhaustion block as a delivery
    failure (no attempt row, no state change), and should retry later on
    ``BUDGET_DEGRADED`` instead of dropping the work (M7 review F3).

    Both checks run in one transaction: when the global budget denies,
    the per-user increment is rolled back, so a global outage cannot
    burn the caller's own quota (M7 review F4). With the opt-in in-memory
    limiter there is no transaction to roll back, so the per-user slot is
    consumed there (single-instance opt-in; documented).
    """
    limiter = get_rate_limiter()
    per_user = get_email_limit_per_user()
    global_cfg = get_email_limit_global()
    try:
        with transaction.atomic():
            per_user_result = limiter.is_limited(
                user_limit_key(per_user, user_id),
                per_user.max_requests,
                per_user.window_seconds,
            )
            if not per_user_result.allowed:
                # The attempt counts against the user's own window.
                if per_user_result.degraded:
                    return BUDGET_DEGRADED
                return BUDGET_EXHAUSTED
            global_result = limiter.is_limited(
                f"{global_cfg.key_prefix}:global",
                global_cfg.max_requests,
                global_cfg.window_seconds,
            )
            if not global_result.allowed:
                # F4: this attempt never happened from the caller's
                # perspective — undo the per-user increment so a global
                # budget outage cannot self-starve the user.
                transaction.set_rollback(True)
                if global_result.degraded:
                    return BUDGET_DEGRADED
                return BUDGET_EXHAUSTED
    except Exception as exc:  # noqa: BLE001 - fail closed, never raise
        logger.warning(
            "email budget check failed (fail-closed): %s", type(exc).__name__
        )
        return BUDGET_DEGRADED
    return BUDGET_OK


def consume_email_budget(user_id: int) -> bool:
    """True when one outbound-email slot was consumed (``BUDGET_OK``).

    Convenience wrapper over ``email_budget_state`` for callers that only
    need allow/deny; callers that must distinguish exhaustion from a
    degraded (retryable) limiter should call ``email_budget_state``.
    """
    return email_budget_state(user_id) == BUDGET_OK


def get_scan_limit() -> RateLimitConfig:
    """Per-user discovery scan rate limit."""
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_SCAN_PER_HOUR", 10),
        window_seconds=3600,
        key_prefix="rl:scan",
        block_message="Too many discovery scans. Please try again later.",
    )


def get_removal_request_limit() -> RateLimitConfig:
    """Per-user removal request creation rate limit."""
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_REMOVAL_REQUEST_PER_HOUR", 10),
        window_seconds=3600,
        key_prefix="rl:removal_request",
        block_message="Too many removal requests. Please try again later.",
    )


def get_submission_limit() -> RateLimitConfig:
    """Per-user rate limit for submission-triggering actions.

    Covers approval (authorize) and manual-confirmation endpoints: both
    cause an outbound broker submission (email or web form) to be enqueued
    or sent. Bounding them per-user stops one account from flooding a
    broker's opt-out endpoint or the operator's mail server.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_SUBMISSION_PER_HOUR", 20),
        window_seconds=3600,
        key_prefix="rl:submission",
        block_message="Too many submission actions. Please try again later.",
    )


def get_mailbox_connect_limit() -> RateLimitConfig:
    """Per-user rate limit for mailbox connection attempts (M8).

    Bounds both app-password trial logins and OAuth start redirects:
    each attempt can open an outbound IMAP/HTTPS session, so one account
    must not be able to flood its provider or the scheduler.
    """
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR", 10),
        window_seconds=3600,
        key_prefix="rl:mailbox_connect",
        block_message="Too many mailbox connection attempts. Please try again later.",
    )


def get_global_api_limit() -> RateLimitConfig:
    """Global per-IP rate limit for all endpoints."""
    return RateLimitConfig(
        max_requests=_env_int("UNVEIL_RATE_LIMIT_GLOBAL_PER_MINUTE", 200),
        window_seconds=60,
        key_prefix="rl:global",
        block_message="Rate limit exceeded. Please slow down.",
    )


# ---------------------------------------------------------------------------
# Resource limits
# ---------------------------------------------------------------------------


def get_max_request_size() -> int:
    """Maximum allowed request body size in bytes."""
    return _env_int("UNVEIL_MAX_REQUEST_SIZE", 1_048_576)  # 1 MB


def get_max_pending_jobs() -> int:
    """Maximum pending/running jobs per user."""
    return _env_int("UNVEIL_MAX_PENDING_JOBS", 100)


def check_resource_limits(request) -> Optional[str]:
    """Check resource limits (request size, etc.).

    Returns error message if limits exceeded, None otherwise.
    """
    max_size = get_max_request_size()

    # Check Content-Length header (fast path, before reading body)
    content_length = request.META.get("CONTENT_LENGTH")
    if content_length:
        try:
            size = int(content_length)
            if size > max_size:
                return f"Request body too large (max {max_size} bytes)"
        except (ValueError, TypeError):
            pass

    # Check actual body size for mutating requests
    if request.method in ("POST", "PUT", "PATCH"):
        if hasattr(request, "body") and len(request.body) > max_size:
            return f"Request body too large (max {max_size} bytes)"

    return None


def check_job_limits(user_id: int) -> tuple[bool, Optional[str]]:
    """Check job scheduling limits for a user.

    Returns (allowed, error_message).
    """
    from .models import ScheduledJob

    max_pending = get_max_pending_jobs()

    # The FK is `owner` (nullable: NULL = system job), so the column is
    # owner_id. Only user-owned jobs count against the per-user cap.
    pending_count = ScheduledJob.objects.filter(
        owner_id=user_id,
        status__in=["pending", "running"],
    ).count()

    if pending_count >= max_pending:
        return False, f"Too many pending jobs (max {max_pending})"

    return True, None


# ---------------------------------------------------------------------------
# View decorators
# ---------------------------------------------------------------------------


def _limited_response(config: RateLimitConfig, result: RateLimitResult):
    """Build a 429 response with Retry-After and rate-limit headers."""
    retry_after = max(1, int(result.reset_at - time.time()))
    response = JsonResponse({"error": config.block_message}, status=429)
    response["Retry-After"] = str(retry_after)
    response["X-RateLimit-Limit"] = str(result.limit)
    response["X-RateLimit-Remaining"] = "0"
    response["X-RateLimit-Reset"] = str(int(result.reset_at))
    return response


def rate_limit_view(get_config, per_user: bool = True, methods: tuple = ("POST",)):
    """Decorator enforcing a per-endpoint rate limit on a view.

    Args:
        get_config: zero-arg callable returning a RateLimitConfig (resolved
            per-request so env/settings overrides apply immediately).
        per_user: when True and the request is authenticated, the limit is
            keyed per-user (shared networks don't cause false positives).
            When False (or unauthenticated), the limit is keyed per-IP.
        methods: HTTP methods to limit. GET is never limited by default so
            form pages and health checks stay usable.

    On exceeding the limit the view is replaced by a 429 JSON response with
    Retry-After. The decorated view's own HTTP-method handling is untouched.
    """

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if methods and request.method not in methods:
                return view_func(request, *args, **kwargs)

            config = get_config()
            user = getattr(request, "user", None)
            user_id = user.pk if (user is not None and user.is_authenticated) else None

            if per_user and user_id:
                result = check_rate_limit(request, config, user_id=user_id)
            else:
                result = check_rate_limit(request, config)

            if not result.allowed:
                return _limited_response(config, result)

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def reset_rate_limit_state() -> None:
    """Replace the global limiter with a fresh default instance and clear
    the shared rate-limit table.

    Used by the test runner to isolate rate-limit state between tests so
    counters from one test never leak into another. Also usable by an
    operator-facing management command if a manual reset is ever needed.
    """
    set_rate_limiter(DatabaseRateLimiter())
    RateLimitEntry.objects.all().delete()
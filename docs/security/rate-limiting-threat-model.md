# Unveil — Rate Limiting & Abuse Prevention (threat model + design)

Status: M7 security hardening (2026-12-27/28). Complements
`docs/security/threat-model.md`. This document describes the abuse
scenarios considered, the controls **implemented and tested in-tree**, and
what is deliberately **not** implemented yet.

> Honesty note: every control below marked *implemented* has a test in
> `core/tests/test_rate_limit.py`. Items marked *deferred* are real gaps,
> not finished work. No claim here implies an independent security audit.

## Scope & assets

Unveil is a self-hosted, privacy-sensitive data-removal service. The
resources an abuser can exhaust:

- **Compute / DB** — account rows, discovery scans, removal requests,
  scheduled jobs.
- **Outbound mail** — the operator's SMTP relay (removal-request emails,
  password-reset mail). Abusing it damages sender reputation.
- **External brokers / APIs** — HIBP k-anonymity lookups and broker
  opt-out endpoints. Flooding them gets the instance banned.
- **Memory** — unbounded rate-limit state under an IP-rotation attack.

Actors: anonymous internet scanners, abusive registered users, a
compromised account, and (rarely) a malicious hosting operator.

## Threat model → controls

| # | Threat | Vector | Control (implemented) |
|---|--------|--------|-----------------------|
| 1 | Mass account creation | automated signup | per-IP limit on `POST /accounts/signup/` (default 5/hr) |
| 2 | Credential stuffing / brute force | login form | per-IP limit (20/hr) **and** per-account *failed-attempt* limit (10/hr), failures-only counting |
| 3 | Password-reset bombing | reset form | per-IP limit (3/hr); identical response whether or not the account exists |
| 4 | Discovery-scan flooding | scan create/API | per-user limit (10/hr); discovery is mocked in tests |
| 5 | Removal-request spam | request create | per-user limit (10/hr) |
| 6 | Submission / mail flooding | authorize + manual confirm | per-user submission limit (20/hr); bounded job retries (M5) |
| 7 | Scheduler queue starvation | job enqueue | per-user pending-job cap (100); checked before state transition |
| 8 | General API flooding | any endpoint | global per-IP limit (200/min) + request-size cap (1 MB) in middleware |
| 9 | Memory exhaustion | IP rotation | LRU eviction once tracked keys exceed `MAX_TRACKED_KEYS` (10 000) |
| 10 | Rate-limit identity spoofing | forged `X-Forwarded-For` | XFF honoured only when `UNVEIL_USE_X_FORWARDED_FOR=1`; per-user limits keyed on user id, not IP |
| 11 | Account enumeration via limits | differing 429s | limit responses are content-independent of account existence; account keys are hashed |
| 12 | Mailbox-connect flooding (M8) | `/mailbox/connect/`, OAuth start | per-user limit (default 10/hr, `UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR`); each attempt can open an outbound IMAP/HTTPS session, and trial logins are bounded (~10 s) so a dead provider host cannot pin a worker |

## Architecture

### Storage backend

- **Default:** in-memory sliding-window `RateLimiter`
  (`core/rate_limit.py`). Thread-safe (single lock). Suitable for a
  single-instance deployment — the supported topology. No Redis, no paid
  infrastructure, no third-party API.
- **Optional shared backend (deferred):** the limiter is reached through
  `get_rate_limiter()` / `set_rate_limiter()`. A multi-instance deployment
  can substitute a shared-backend implementation (e.g. Redis) without
  touching call sites. The contract is
  `is_limited(key, max_requests, window_seconds) -> RateLimitResult`
  (plus `record` / `is_exceeded` / `reset` / `cleanup` / `peek`). This
  interface is defined but **not** implemented beyond the in-memory
  default.

### Sliding window

Each key maps to a list of request timestamps. On each check, timestamps
older than `now - window` are dropped; the key is blocked when the
remaining count reaches `max_requests`, otherwise the request is recorded.
`RateLimiter` accepts an injectable clock so tests are deterministic (no
sleeps, no wall-clock races).

### Keying — why not IP alone

Per the requirement to not rely exclusively on IP addresses (shared NAT,
corporate proxies, IPv6 /64 prefixes, spoofed forwarding headers):

- **Authenticated operations** (scans, removal requests, submissions) are
  keyed **per-user** (`rl:<tier>:user:<id>`). A user behind a shared
  network does not consume strangers' quota, and an attacker cannot escape
  their own quota by rotating IPs.
- **Anonymous operations** (signup, login, password reset) are keyed
  **per-IP**, with the IP hashed (SHA-256, truncated to 64 bits) before
  use as a key, so raw addresses are never persisted in limiter state.
- **Login brute force** additionally uses a **per-account** key
  (`rl:login_acct:account:<hash(username)>`) that counts *failed* attempts
  only, via the `user_login_failed` signal. Successful logins never consume
  the quota, so a legitimate user is not locked out by heavy (but
  successful) use.

### Layers

1. **Middleware** (`core/middleware.py`):
   - `RateLimitMiddleware` — request-size cap (413) and the global per-IP
     limit (429 + `Retry-After` + `X-RateLimit-*` headers). Exempts
     `/healthz/` so orchestrators stay green under load. Runs before CSRF
     so flood traffic is rejected cheaply.
   - `SlowRequestLogMiddleware` — logs (never blocks) requests slower than
     `UNVEIL_SLOW_REQUEST_SECONDS`. Observability only; real timeouts live
     at the I/O layer (outbound HTTP/SMTP timeouts from M5).
2. **View decorators** (`rate_limit_view`) — per-endpoint limits applied
   to `POST` only, so form pages and health checks stay usable. Applied to
   signup, scan create/list, removal-request create, authorize, manual
   confirm, and mailbox connect (M8).
3. **Custom auth views** (`core/auth_views.py`) — `RateLimitedLoginView`
   (per-IP + per-account) and `RateLimitedPasswordResetView` (per-IP),
   wired in `unveil/urls.py` ahead of the stock
   `django.contrib.auth.urls` include.
4. **Resource caps** — `check_resource_limits` (body size) and
   `check_job_limits` (per-user pending jobs) are enforced at the request
   path.

### Bounded retries

Job execution retries are bounded by `ScheduledJob.max_attempts` (M5
scheduler); the rate-limit layer adds `Retry-After` on 429s and caps
per-user pending jobs so a single account cannot monopolise the queue.

## Configuration

All limits are read from the environment by `core/rate_limit.py` at request
time, so self-hosters configure them **without modifying source code**.
Defaults are sensible for a single small instance. See the block comment at
the bottom of `unveil/settings.py` for the authoritative list. Highlights:

```
UNVEIL_RATE_LIMIT_SIGNUP_PER_HOUR          (5)
UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR           (20)
UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR   (10)   # failed attempts only
UNVEIL_RATE_LIMIT_PASSWORD_RESET_PER_HOUR  (3)
UNVEIL_RATE_LIMIT_SCAN_PER_HOUR            (10)
UNVEIL_RATE_LIMIT_REMOVAL_REQUEST_PER_HOUR (10)
UNVEIL_RATE_LIMIT_SUBMISSION_PER_HOUR      (20)
UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR (10)   # M8
UNVEIL_RATE_LIMIT_GLOBAL_PER_MINUTE        (200)
UNVEIL_MAX_REQUEST_SIZE                    (1048576)
UNVEIL_MAX_PENDING_JOBS                    (100)
UNVEIL_SLOW_REQUEST_SECONDS                (10)
UNVEIL_USE_X_FORWARDED_FOR                 (0 = off)
```

Setting a limit to a very high value effectively disables that tier; there
is no separate on/off switch (the global tier can be raised to disable it).

## Privacy

- **No sensitive data in limiter state.** Keys are tier + hashed-IP or
  user id or hashed-username. Identity profiles, emails, and raw request
  bodies never enter rate-limit state (asserted by
  `RateLimitPrivacyTests`).
- **No IP history.** Limiter state is ephemeral; timestamps age out with
  the window and keys are LRU-evicted at the cap. Raw IPs are hashed, not
  stored.
- **No account-existence leak.** Limit responses (429 body, headers) are
  identical regardless of whether the targeted account exists; the
  per-account key is a hash of the submitted username, not account state.
- **Separation from identity data.** Rate-limit state is a standalone
  in-memory structure, unrelated to the encrypted `IdentityProfile` store.

### Retention & cleanup

- Window timestamps expire automatically (sliding window).
- `RateLimiter.cleanup(max_age_seconds)` drops idle keys; it is available
  for a periodic operator job but is not wired to a scheduler (the in-memory
  default self-bounds via LRU eviction).
- Process restart clears all limiter state (acceptable: limits are
  best-effort abuse damping, not a security boundary of record).

## Testing

`core/tests/test_rate_limit.py` (32 tests) covers, deterministically:

- threshold boundaries and `remaining` decrement;
- window reset and partial (sliding) expiry via `FakeClock`;
- concurrent requests (barrier + lock) → exactly the limit allowed;
- per-user account isolation and per-IP anonymous keying;
- IP-spoofing: XFF ignored by default, honoured when enabled, and
  per-user limits unescapeable by IP rotation;
- request-size 413, global 429 + headers, `/healthz/` exemption;
- signup / login (per-IP and per-account, failures-only) / password-reset /
  scan / removal-request / authorize limits through the real request path;
- privacy: no raw IP or username in limiter state.

A custom test runner (`unveil/test_runner.py`) resets limiter state between
tests so counters never leak across the session (shared test-client IP,
repeated pks after transactional rollback).

## Deferred / not implemented (explicit gaps)

- **Shared distributed limiter** (Redis etc.): interface defined, not built.
- **CAPTCHA / proof-of-work** on signup: not implemented.
- **Progressive delays / temporary account lockout** beyond the sliding
  window: not implemented (the per-account failed-login window is the only
  lockout-like control).
- **Email verification** of new accounts: not implemented.
- **Distributed attack damping** (botnets rotating IPs): per-IP limits are
  trivially bypassed by a large botnet; per-user limits cover the
  authenticated case. No anomaly detection yet.
- **Periodic `cleanup()` scheduling**: method exists, not wired to a cron.

These are recorded so the limitations are visible rather than implied to be
finished.
# Unveil — Rate Limiting & Abuse Prevention (threat model + design)

Status: M7 security hardening, round 2 (2026-12-30). Complements
`docs/security/threat-model.md`. This document describes the abuse
scenarios considered, the controls **implemented and tested in-tree**, and
what is deliberately **not** implemented yet.

> Honesty note: every control below marked *implemented* has a test in
> `core/tests/test_rate_limit.py` (63 tests) or the email/send test
> modules. Items marked *deferred* are real gaps, not finished work. No
> claim here implies an independent security audit. Round 2 was verified
> by a fresh-context adversarial review (findings fixed or ledgered in
> `docs/superpowers/plans/2026-12-30-m7-rate-limits.md`).

## Scope & assets

Unveil is a self-hosted, privacy-sensitive data-removal service. The
resources an abuser can exhaust:

- **Compute / DB** — account rows, discovery scans, removal requests,
  scheduled jobs, and rate-limit rows themselves.
- **Outbound mail** — the operator's SMTP relay (removal-request emails,
  password-reset mail). Abusing it damages sender reputation and turns
  the instance into a spam source.
- **Inbound mailbox access** — IMAP sessions against users' mail
  providers (M8). Flooding them gets accounts locked and workers pinned.
- **External brokers / APIs** — HIBP k-anonymity lookups and broker
  opt-out endpoints. Flooding them gets the instance banned.

Actors: anonymous internet scanners, abusive registered users, a
compromised account, multiple compromised accounts (distributed), and
(rarely) a malicious hosting operator.

## Threat model → controls

| # | Threat | Vector | Control (implemented) |
|---|--------|--------|-----------------------|
| 1 | Mass account creation | automated signup | per-IP limit on `POST /accounts/signup/` (default 5/hr) |
| 2 | Credential stuffing / brute force | login form | per-IP limit (20/hr) **and** per-account *failed-attempt* limit (10/hr), failures-only counting |
| 3 | Password-reset bombing | reset form | per-IP limit (3/hr); identical response whether or not the account exists |
| 4 | Password-reset confirm grinding | `accounts/reset/<uidb64>/<token>/` POST | per-IP limit (5/hr) checked **before** token validation, so valid and invalid links get byte-identical 429s |
| 5 | Password-change abuse | settings POST | per-user limit (10/hr); throttled requests never change the password |
| 6 | Account-deletion abuse | delete-account POST | per-user limit (5/hr); throttled requests never change account state |
| 7 | Discovery-scan flooding | scan create/API | per-user limit (10/hr); discovery is mocked in tests |
| 8 | Removal-request spam | request create | per-user limit (10/hr) |
| 9 | Submission / mail flooding | authorize + manual confirm | per-user submission limit (20/hr); bounded job retries (M5) |
| 10 | Outbound SMTP-relay abuse | scheduler send + `send_removal` CLI | per-user email budget (20/hr) **and** global email budget (100/hr) consumed by *both* send paths before any SMTP I/O; exhaustion = terminal result, no attempt row, no send, no state change. A *degraded* limiter (fail-closed DB error) is distinguished from exhaustion: the send is retried with bounded backoff instead of being dropped (and skipped with an honest "limiter unavailable" message by the CLI) |
| 11 | Mailbox poll flooding | `email_poll` jobs | per-user poll budget (24/hr): over-budget polls touch no credentials/IMAP/mail and re-enqueue at the window reset — deferred, never dropped (no inbound mail lost) |
| 12 | Mailbox-connect flooding (M8) | `/mailbox/connect/`, OAuth start **and** OAuth callback | per-user limit (default 10/hr); the GET callback shares the connect budget (an exchange is opened per callback); trial logins bounded (~10 s) |
| 13 | Scheduler queue starvation | job enqueue | per-user pending-job cap (100); checked before state transition |
| 14 | General API flooding | any endpoint | global per-IP limit (200/min) + request-size cap (1 MB) in middleware |
| 15 | Rate-limit identity spoofing | forged `X-Forwarded-For` | XFF honoured only when `UNVEIL_USE_X_FORWARDED_FOR=1`; per-user limits keyed on user id, not IP; per-IP keys are hashed |
| 16 | Account enumeration via limits | differing 429s | limit responses are content-independent of account existence; account keys are hashed |
| 17 | Concurrent bypass | parallel requests racing the counter | DB-backed atomic increments (`transaction.atomic()` + unique-key constraint + create-collision retry): exactly `max_requests` pass per window under thread concurrency (tested) |
| 18 | Cross-worker enforcement gap | multiple gunicorn/celery processes | **database-backed default** — all workers read/write the same `RateLimitEntry` rows; no in-memory-only default that silently fails across workers |
| 19 | Enforcement failure = silent bypass | rate-limit table unreachable | **fails closed**: DB errors block the request (429), never silently admit |

## Architecture

### Storage backend (M7 round 2)

- **Default:** database-backed fixed-window counter
  (`DatabaseRateLimiter`, `core/rate_limit.py`) over the
  `RateLimitEntry` table — one row per key, migration
  `0023_ratelimit_entry.py`. SQLite in development, PostgreSQL in
  production (via `DATABASE_URL`). Every worker and process enforces the
  same counters: there is **no in-memory-only default**. No Redis, no
  paid infrastructure, no third-party API.
- **Atomicity:** the whole check runs inside `transaction.atomic()`;
  the row is read under `select_for_update()` — `SELECT ... FOR UPDATE`
  on PostgreSQL (closing the lost-increment / over-admission race that an
  unlocked read-modify-write has under READ COMMITTED at window
  rollover), silently omitted on SQLite where write serialization plus
  the retry loop provide the same guarantee (verified against the
  installed Django compiler). The fixed-window row is created under the
  unique-key constraint (`one_row_per_rate_limit_key`) — concurrent
  creates collide and retry against the winner — and updated in place.
  Tested with threads in a `TransactionTestCase` (exactly `max_requests`
  allowed).
- **Fail closed:** `IntegrityError`/`OperationalError` on the
  create/update retry (3 attempts, 5 ms backoff); if retries are
  exhausted or any other database error occurs, the request is blocked
  with `degraded=True` — enforcement is never silently disabled, and
  callers can tell a degraded limiter from genuine exhaustion (see
  email budgets below).
- **In-memory opt-in (single instance only):** the original sliding-window
  `RateLimiter` remains, reachable only via explicit
  `set_rate_limiter()` — `get_rate_limiter()` returns the DB limiter by
  default (asserted by a test).
- **Honest limit — fixed window boundary burst:** a fixed window admits
  up to `max_requests` at the end of one window and `max_requests` at
  the start of the next, so up to **2× the configured limit** can pass
  across a boundary. This is a deliberate trade-off: a sliding window
  needs one row *per request* (unbounded write load under flood), which
  the spec forbids.

### Keying — why not IP alone

Per the requirement to not rely exclusively on IP addresses (shared NAT,
corporate proxies, IPv6 /64 prefixes, spoofed forwarding headers):

- **Authenticated operations** (scans, removal requests, submissions,
  password change, account deletion, mailbox connect, mailbox polls,
  outbound email) are keyed **per-user** (`rl:<tier>:user:<id>`), via
  `user_limit_key()` — the single source of truth for the key schema.
  A user behind a shared network does not consume strangers' quota, and
  an attacker cannot escape their own quota by rotating IPs.
- **Anonymous operations** (signup, login, password reset, reset
  confirm) are keyed **per-IP**, with the IP hashed (SHA-256, truncated
  to 64 bits) before use as a key, so raw addresses are never persisted.
- **Login brute force** additionally uses a **per-account** key
  (`rl:login_acct:account:<hash(username)>`) that counts *failed* attempts
  only, via the `user_login_failed` signal. Successful logins never consume
  the quota, so a legitimate user is not locked out by heavy (but
  successful) use.
- **Outbound email** uses two counters: `rl:email:user:<id>` (per-user)
  and `rl:email:global` (operator-wide relay protection).
- **No permanent lockout exists anywhere**: every counter resets with its
  window (default 1 hour).

### Layers

1. **Middleware** (`core/middleware.py`):
   - `RateLimitMiddleware` — request-size cap (413) and the global per-IP
     limit (429 + `Retry-After` + `X-RateLimit-*` headers). Exempts
     `/healthz/` so orchestrators stay green under load. Runs before CSRF
     so flood traffic is rejected cheaply. Does **not** clobber
     view-set rate-limit headers (view-level 429s keep their own
     `X-RateLimit-*` + `Retry-After`).
   - `SlowRequestLogMiddleware` — logs (never blocks) requests slower than
     `UNVEIL_SLOW_REQUEST_SECONDS`. Observability only.
2. **View decorators** (`rate_limit_view`) — per-endpoint limits applied
   to the configured methods, so form pages and health checks stay
   usable. Applied to signup, scan create/list, removal-request create,
   authorize, manual confirm, mailbox connect (GET), and the account
   deletion endpoint.
3. **Custom auth views** (`core/auth_views.py`) — `RateLimitedLoginView`
   (per-IP + per-account), `RateLimitedPasswordResetView` (per-IP),
   `RateLimitedPasswordChangeView` (per-user, checked in `dispatch`), and
   `RateLimitedPasswordResetConfirmView` (per-IP, checked in `dispatch`
   **before** stock token validation so valid/invalid links are
   indistinguishable under throttle), wired in `unveil/urls.py` ahead of
   the stock `django.contrib.auth.urls` include.
4. **Job/scheduler paths (no request object)** — the `email_poll`
   handler checks the per-user poll budget before decrypting credentials
   or touching IMAP; the email submission adapter and the `send_removal`
   CLI both call `consume_email_budget(user_id)` before any SMTP I/O.
5. **Resource caps** — `check_resource_limits` (body size) and
   `check_job_limits` (per-user pending jobs) are enforced at the request
   path.

### Bounded retries & scheduler behavior

- Job execution retries are bounded by `ScheduledJob.max_attempts` (M5
  scheduler); the rate-limit layer adds `Retry-After` on 429s and caps
  per-user pending jobs so a single account cannot monopolise the queue.
- **Poll budget deferral:** an over-budget poll (or a degraded limiter —
  either way: no IMAP) completes its job and creates a successor at the
  window reset via `create_dedupe` with a deterministic per-window key —
  deferred, never dropped, so no inbound mail is lost. The successor is
  created directly rather than through the guarded enqueue: the guard
  refuses when *any* pending/running poll exists, which under a
  concurrent-handler race could refuse for both handlers and drop the
  chain; the unique dedupe key makes racing handlers converge on exactly
  one successor. Not a retry storm: one successor per window.
- **Email budget exhaustion** returns a terminal `PERMANENT` result: no
  `SubmissionAttempt` row, no send, no lifecycle transition — the request
  stays `APPROVED` for a later window. A *degraded* limiter (fail-closed
  enforcement error) instead returns `TRANSIENT`/`retryable`: the
  scheduler retries with bounded backoff (≤5 attempts) so a transient
  database blip never permanently drops an authorized send. M6 rules are
  untouched: SMTP timeout = `AMBIGUOUS`, never auto-retried;
  at-most-one delivered message per approval epoch. Both budget checks
  run in one transaction — a global-budget denial rolls back the
  per-user increment, so a global outage cannot self-starve an account.

## Configuration

All limits are read from the environment by `core/rate_limit.py` at request
time, so self-hosters configure them **without modifying source code**.
Defaults are sensible for a single small instance. See the block comment
in `unveil/settings.py` and `.env.example` for the authoritative list:

```
UNVEIL_RATE_LIMIT_SIGNUP_PER_HOUR                 (5)
UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR                  (20)
UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR          (10)   # failed attempts only
UNVEIL_RATE_LIMIT_PASSWORD_RESET_PER_HOUR         (3)
UNVEIL_RATE_LIMIT_PASSWORD_RESET_CONFIRM_PER_HOUR (5)
UNVEIL_RATE_LIMIT_PASSWORD_CHANGE_PER_HOUR        (10)
UNVEIL_RATE_LIMIT_ACCOUNT_DELETE_PER_HOUR         (5)
UNVEIL_RATE_LIMIT_SCAN_PER_HOUR                   (10)
UNVEIL_RATE_LIMIT_REMOVAL_REQUEST_PER_HOUR        (10)
UNVEIL_RATE_LIMIT_SUBMISSION_PER_HOUR             (20)
UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR        (10)   # M8, incl. OAuth callback
UNVEIL_RATE_LIMIT_MAILBOX_POLL_PER_HOUR           (24)   # per user, per hour
UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR         (20)   # outbound emails / user / hour
UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR           (100)  # outbound emails / ALL users / hour
UNVEIL_RATE_LIMIT_GLOBAL_PER_MINUTE               (200)
UNVEIL_MAX_REQUEST_SIZE                           (1048576)
UNVEIL_MAX_PENDING_JOBS                          (100)
UNVEIL_SLOW_REQUEST_SECONDS                       (10)
UNVEIL_USE_X_FORWARDED_FOR                        (0 = off)
```

Setting a limit to a very high value effectively disables that tier; there
is no separate on/off switch (the global tier can be raised to disable it).

**Operator warning:** set `UNVEIL_USE_X_FORWARDED_FOR=1` only behind a
trusted reverse proxy that *overwrites* `X-Forwarded-For`; otherwise
clients can spoof their IP past per-IP limits.

## Privacy

- **No sensitive data in limiter state.** Keys are tier + hashed-IP or
  opaque user id or hashed-username. Identity profiles, email addresses,
  message contents, and raw request bodies never enter rate-limit state
  (asserted by `RateLimitPrivacyTests`).
- **No IP history.** Raw IPs are hashed (SHA-256, truncated) before use;
  rate-limit rows contain only key, count, window timestamps.
- **No account-existence leak.** Limit responses (429 body, headers) are
  identical regardless of whether the targeted account exists; the
  per-account key is a hash of the submitted username, not account state.
  The password-reset-confirm throttle runs before token validation, so
  valid and invalid links are indistinguishable when throttled.
- **No counter disclosure.** 429 responses carry only `Retry-After` and
  the standard `X-RateLimit-*` headers (limit/remaining/reset) — never
  internal keys, row ids, or which counter fired.
- **Logs.** Rate-limit logging is limited to generic messages (job
  deferrals, generic throttles); no keys, IPs, usernames, or payload
  contents are logged.

### Retention & cleanup

- Rows are keyed by bounded key spaces (user ids, hashed IPs, tier
  names) and reset in place each window — the table does not grow
  per-request.
- **Pruning is wired:** every `tick` scheduler pass deletes rows whose
  `window_start` is older than 24 h (`window_start` is indexed,
  migration `0024`), so IP-rotation and username-grinding key floods
  cannot grow the table without bound. Pruning is best-effort: a prune
  failure is logged and never stops job dispatch (enforcement itself
  still fails closed).
- `reset_rate_limit_state()` (test helper) clears all rows; the custom
  test runner (`unveil/test_runner.py`) invokes best-effort cleanup
  between tests so counters never leak across the session.

## Testing

`core/tests/test_rate_limit.py` (63 tests) covers, deterministically:

- threshold boundaries and `remaining` decrement;
- fixed-window reset and expiry (FakeClock / epoch math);
- **concurrent requests (threads, `TransactionTestCase`) → exactly the
  limit allowed, no lost increments**;
- the row-lock seam on the bump read (F1: `select_for_update` on the
  real ORM path) and fail-closed behavior when the limiter's database
  errors;
- default-limiter-is-database-backed (module default, no self-setting
  reset) **and** separate-limiter-instances-share-counters (the real
  multi-worker property);
- per-user account isolation and per-IP anonymous keying;
- IP-spoofing: XFF ignored by default, honoured when enabled, and
  per-user limits unescapable by IP rotation;
- request-size 413, global 429 + headers, `/healthz/` exemption;
- signup / login (per-IP and per-account, failures-only) / password-reset
  / password-reset-confirm / password-change / account-delete / scan /
  removal-request / authorize / mailbox-connect limits through the real
  request path;
- mailbox poll budget (over budget → no IMAP, job completed, successor at
  window deferral; per-user isolation; the concurrent-deferral race
  leaves ≥1 successor; a degraded limiter defers without touching IMAP);
- email budget states (`ok` / `exhausted` / `degraded`), global-deny
  rolling back the per-user increment, and `tick` pruning stale rows
  (best-effort);
- privacy: real `check_rate_limit → _hash_ip` path stores no raw IP;
  `record()` never raises on database errors.

Email budgets: `core/tests/test_submissions_email.py` (exhaustion → no
outbox, no attempt row, terminal PERMANENT, request stays APPROVED;
global budget shared across users; legitimate send counts one slot) and
`core/tests/test_send_removal.py` (CLI skips on exhaustion).

A custom test runner (`unveil/test_runner.py`) resets limiter state between
tests so counters never leak across the session (shared test-client IP,
repeated pks after transactional rollback).

## Deferred / not implemented (explicit gaps)

- **Distributed / cross-deployment damping** (botnets rotating IPs
  across many networks): per-IP limits are bypassed by a large botnet;
  per-user limits cover the authenticated case. No anomaly detection, no
  cross-IP reputation — deliberately no third-party service.
- **Shared limiter across separate databases / instances** (multiple
  independent Unveil deployments): each deployment shares counters
  within its own database only.
- **CAPTCHA / proof-of-work** on signup: not implemented.
- **Progressive delays / temporary account lockout** beyond the fixed
  window: not implemented (no permanent lockouts by design).
- **Email verification** of new accounts: not implemented.
- **Periodic `RateLimitEntry` pruning** in production: **done** (every
  `tick` pass, 24 h age, indexed column) — retained here only to note
  there is no standalone cron for operators who never run `tick`.
- **Sliding-window precision**: fixed window allows the documented 2×
  boundary burst.

These are recorded so the limitations are visible rather than implied to be
finished.

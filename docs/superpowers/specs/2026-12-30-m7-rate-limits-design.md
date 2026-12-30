# M7 Design: Shared Database-Backed Rate Limiting & Abuse Prevention

**Status:** draft for implementation (standing authorization per operating instructions; no intermediate approval required). Companion to `docs/security/rate-limiting-threat-model.md` and `core/rate_limit.py`.

## Intent and why

M7 (merged 2026-12-28, branch `security/rate-limiting`) implemented rate limiting as an **in-memory** sliding-window `RateLimiter` (`core/rate_limit.py`). Its own docstring says multi-instance deployments must "replace get_rate_limiter() with a shared-backend implementation (Redis, etc.)". This M7 milestone replaces that default with a **shared, database-backed mechanism** compatible with SQLite development and PostgreSQL deployment — no Redis, no Celery, no paid infrastructure — and extends coverage to the endpoints and resources the threat model lists but the merged code does not yet limit.

Unified rule: **no in-memory-only enforcement that silently fails across multiple workers; concurrent limit checks are atomic; enforcement fails closed (block), never open.**

## Goals

1. Shared rate-limit state: any number of application processes/threads enforcing the same counters through the database.
2. Atomic concurrent limit checks (no lost increments, no double-counting races).
3. Compatible with SQLite (development/self-host) and PostgreSQL (deployment), no schema assumptions beyond standard Django ORM.
4. Fail closed when enforcement storage is unreachable: block the request, log, never silently admit flood traffic.
5. Extend coverage: password change, password-reset confirm, OAuth callback, account deletion, mailbox polling, outbound email budgets (per-user + global).
6. Preserve M5/M6/M8 behavior: explicit approval before any broker submission, M6's AMBIGUOUS SMTP handling (no confusing retryable timeout with ambiguous delivery), scheduler retry bounds, idempotency.
7. Observable UX: 429 + Retry-After + X-RateLimit-* headers, human-readable messages, no counter/other-user disclosure.
8. Configuration purely via environment variables with documented defaults.

## Non-goals

- Distributed anomaly detection, botnet damping beyond per-IP/per-user keys, CAPTCHA or proof-of-work (recorded as deferred in the threat model).
- Persisting rate-limit state across process restarts is not required (best-effort damping, not a security boundary of record — matches the merged threat model's honesty note).
- UI redesign (frozen M4e design system).

## Anti-goals (what would make this a failure even if it technically works)

- A limiter that lets one IP/account starve all others (no global-only budget without per-user sub-limits).
- Raw IPs, usernames, or message contents in rate-limit state or logs.
- A 429 that differs depending on whether an account exists (enumeration leak).
- A rate-limit failure mode that silently admits requests the operator meant to block.

## Constraints

- Django 5.2 monolith, server-rendered templates, SQLite default / PostgreSQL via DATABASE_URL.
- No new pip dependencies; stdlib + Django ORM only.
- `makemigrations --check` must remain clean; full suite green.
- Honest labels: document the fixed-window boundary burst (up to 2× limit across a window edge) and the single-process caveat for the in-memory fallback.

## Approaches considered

**A. Status quo (in-memory default, documented Redis replacement path).** Rejected: spec §3 explicitly forbids in-memory-only enforcement that silently fails across workers.

**B. Sliding window with per-request timestamp rows** (one row per request, pruned by cleanup). Accurate but expensive: unbounded row growth under flood, pruning is an unbounded DB operation. Rejected by §3 ("avoid expensive unbounded database operations").

**C. Fixed-window counter, one row per key** (`key`, `count`, `window_start`), incremented inside `transaction.atomic()` + `select_for_update()`. One row, one bounded UPDATE per check. Trade-off: up to 2× the limit can pass across a window boundary — documented honestly in the threat model and settings comments. **Selected.**

## Decided design (how it gets made)

### 1. Model — `core/models.py`

```python
class RateLimitEntry(models.Model):
    key = models.CharField(max_length=200, unique=True, db_index=True)
    count = models.PositiveIntegerField(default=0)
    window_start = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)
```

One migration (`core/migrations/00XX_ratelimitentry.py`). Index on `key`; lookups always by exact key.

### 2. Limiter — `core/rate_limit.py`

- `DatabaseRateLimiter(clock=None)` implementing the existing interface:
  `is_limited(key, max_requests, window_seconds) -> RateLimitResult`, plus `record`, `is_exceeded`, `reset`, `cleanup`, `peek`.
- `is_limited`: `select_for_update()` on the row within `transaction.atomic()`; if window expired → `count = 1, window_start = now`; else `count += 1`; save; `allowed = count <= max_requests`; `reset_at = window_start + window`.
- Clock injectable (`clock or timezone.now`) for deterministic tests (existing `FakeClock` works unchanged).
- `get_rate_limiter()` returns `DatabaseRateLimiter()` by default. `RateLimiter` (in-memory) remains importable and usable via `set_rate_limiter()` for operators who deliberately want single-instance state; documented as single-process only.
- Fail closed: any DB error inside `is_limited` → `RateLimitResult(allowed=False, ...)` (block), exception logged at warning with no request details.

### 3. Key schema (unchanged semantics, now shared)

- Authenticated ops: `rl:<tier>:user:<id>`.
- Anonymous ops: `rl:<tier>:ip:<sha256(ip)[:16]>`.
- Per-account failed logins: `rl:login_acct:account:<sha256(username)>`. Keys never store raw identifiers.

### 4. New/extended coverage

| Endpoint / resource | Limit | Keying | Notes |
|---|---|---|---|
| `POST /accounts/password_change/` | per-user (new `get_password_change_limit`) | user id | stock view wrapped, wired into urls |
| `POST /accounts/password_reset/confirm/<uidb64>/<token>/` | per-IP (new `get_password_reset_confirm_limit`) | IP | wraps stock confirm view |
| `GET /mailbox/oauth/<slug>/callback/` | per-user/IP (existing `get_mailbox_connect_limit`) | user or IP | decorator on callback (currently un-limited: GET, methods default POST) |
| `POST /accounts/delete/` (account deletion) | per-user | user id | new decorator on `delete_account` |
| Mailbox poll job (`email_poll` handler) | per-user polls/hour | user id | checked inside the job handler; over-limit → reschedule later, never drop mail |
| Outbound email (SMTP send path) | per-user + global sends/hour | user id / `rl:email:global` | checked in `EmailSubmissionAdapter.submit()` before sending; counts attempts (conservative) |

Existing limits (signup/login/password-reset/scan/removal-request/submission/mailbox-connect/global) unchanged.

### 5. Email budget (§6)

Checked immediately before the SMTP `send()` in `core/submissions/adapters/email.py.submit()`, for both the scheduler path and `send_removal`. Counts send *attempts* (a failed SMTP attempt still consumes budget — conservative against relay abuse). On exhaustion: `SubmissionResult(ok=False, error_class=PERMANENT, retryable=False, evidence={"reason": "email budget exhausted"})` — job completes terminally (no silent retry storm), request stays APPROVED, user re-approves after the window. Global budget protects the operator's SMTP relay; per-user budget protects other users from a compromised account.

### 6. Tests (TDD, before code)

DB-backed limiter unit tests (atomicity under concurrent threads exactly-limit-allowed, window reset, fail-closed on simulated DB error, no raw identifiers in state), endpoint tests for each new limit through the real request path, XFF spoofing, enumeration resistance, concurrent requests, window expiry, legitimate-user recovery after cooldown, email-budget exhaustion (no message sent, job terminal), scheduler retry under throttling. Synthetic accounts, mock providers, locmem mail backend — no real network, no real broker, no real email.

### 7. Docs

`PROJECT.md` (M7 section: database-backed default, in-memory fallback), `docs/security/rate-limiting-threat-model.md` (rewrite storage section; add email-budget + new-endpoint rows; honest boundary-burst note), `docs/security/threat-model.md`, README, `.env.example` (all env vars), CHANGELOG (`[Unreleased]` M7 entry), roadmap (M7 done), M7 plan (`docs/superpowers/plans/2026-12-30-m7-rate-limits.md`).

## What's left to the builder

The task-by-task plan (invoke `writing-plans`): model + migration, `DatabaseRateLimiter`, default switch + fail-closed, new limits + views + URL wiring, email budget in adapter + `send_removal`, poll budget in job handler, test suite, settings/docs/env, full verification battery, fresh adversarial review, PR and merge.

## 6. Post-review amendments (2026-12-30, fresh adversarial review)

The fresh-context review of the implementation confirmed the design but found one Critical and two Important deviations/defects, fixed before merge:

- **`select_for_update()` restored (F1, Critical).** §2 specified a row lock; the Task 2 implementation dropped it after a suspected `SQLITE_BUSY` under thread contention. The review showed the unlocked read-modify-write loses increments on PostgreSQL READ COMMITTED. Django compiles `select_for_update()` to `SELECT ... FOR UPDATE` on PostgreSQL and silently omits it on SQLite (`features.has_select_for_update`), so it is safe on both — verified by re-running the `TransactionTestCase` concurrency test green. The Task 2 deviation is superseded.
- **Degraded vs exhausted (F3/F4, Important).** `RateLimitResult` gained `degraded`, and `email_budget_state()` returns `ok | exhausted | degraded` inside one transaction (a global deny rolls back the per-user increment). Exhaustion stays terminal `PERMANENT`; a degraded limiter returns `TRANSIENT`/`retryable` from the adapter so a transient DB blip retries with bounded backoff instead of dropping an authorized send.
- **Prune wiring (F2, Important).** `cleanup()` from §4 is now invoked by `tick` on every pass (24 h age, indexed `window_start`, best-effort), so attacker-rotated keys cannot grow the table without bound.
- **Poll-deferral successor (F5).** The deferral path creates its successor directly via `ScheduledJob.objects.create_dedupe` with a deterministic per-window key instead of the guarded enqueue: the guard can refuse for *both* racing handlers, which would drop the chain. The unique dedupe key makes racing handlers converge on exactly one successor.
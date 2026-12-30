# M7 — Rate Limits and Abuse Prevention: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native, per owner's standing authorization: implement task-by-task without stopping for intermediate approval). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace M7's merged in-memory rate limiter with a shared, database-backed rate-limiting service (SQLite development / PostgreSQL production, atomic concurrent checks, no Redis or paid infrastructure), extend coverage to password change, password-reset confirm, OAuth callback, account deletion, mailbox polling, and per-user + global outbound email budgets, then test, document, adversarially review, and merge.

**Architecture:** New `RateLimitEntry` model (key, count, window_start) in `core/models.py` + `DatabaseRateLimiter` in `core/rate_limit.py` using `transaction.atomic()` + `select_for_update()` (fixed-window counter, honest about the 2× boundary burst). `get_rate_limiter()` returns it by default; the in-memory `RateLimiter` remains available via `set_rate_limiter()` for single-instance operators. Enforcement fails closed (blocks) on DB errors. New limits wired through the existing `rate_limit_view` decorator and auth views.

**Tech Stack:** Django 5.2 ORM + SQLite (dev) / PostgreSQL (deploy), stdlib only, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-30-m7-rate-limits-design.md` (the design argues from the M7 spec; executor reads both).

## File map

| File | Responsibility |
|---|---|
| `core/models.py` | `RateLimitEntry` model (+ migration `0023_ratelimitentry.py`) |
| `core/rate_limit.py` | `DatabaseRateLimiter`, `get_rate_limiter()` default switch, new limit configs, email-budget helper, fail-closed behavior |
| `unveil/test_runner.py` | Clear `RateLimitEntry` rows between tests (in addition to in-memory reset) |
| `core/auth_views.py` | `RateLimitedPasswordChangeView`, `RateLimitedPasswordResetConfirmView` |
| `core/views.py` | Rate-limit decorator on `delete_account` |
| `core/mailbox_views.py` | Rate-limit decorator on `mailbox_oauth_callback` |
| `core/jobs.py` | Per-user mailbox-poll budget in `email_poll_handler`/`_poll_connection` |
| `core/submissions/adapters/email.py` | Per-user + global email send budget before SMTP send |
| `core/management/commands/send_removal.py` | Same email-budget helper in `send_one` (CLI path bypasses the adapter) |
| `unveil/urls.py` | Wire new wrapped views before `include("django.contrib.auth.urls")` |
| `unveil/settings.py`, `.env.example` | Documented env vars for all limits |
| `core/tests/test_rate_limit.py` | DB-limiter unit tests + new endpoint tests |
| `core/tests/test_send_removal.py` | Email-budget CLI tests |

## Global Constraints

- No new pip dependencies; stdlib + Django ORM only (spec §3).
- No in-memory-only default enforcement; shared DB-backed state compatible with SQLite and PostgreSQL (spec §3).
- Concurrent limit checks atomic; exactly `max_requests` allowed per window under concurrency (spec §3).
- Fail closed on enforcement failure: block, never silently admit (spec §3).
- Configurable via environment variables with documented defaults (spec §3, §7).
- No raw IPs, usernames, or message contents in rate-limit state/logs (spec §2, §7).
- 429 + Retry-After + X-RateLimit-* headers; human-readable messages; no counter disclosure (spec §7).
- No rate limit may silently change request state or cause a later broker submission without authorization (spec §5).
- Preserve M6's AMBIGUOUS SMTP behavior (timeout ≠ ambiguous, no auto-retry on ambiguous) — already merged, do not weaken (spec §6).
- Preserve M5/M6/M8 functionality: explicit approval before sends, scheduler retry bounds, idempotency (spec §11).
- Existing tests never weakened (spec §8).
- Windows PowerShell: no `&&`; `$env:UNVEIL_ENV='dev'`; `.\.venv\Scripts\python manage.py test core.tests.<module>`.

## Review Focus

1. **Concurrent requests vs the DB limiter** — lost increments or over-allowing under threads; pinned by the Task 2 concurrency test (exactly `max_requests` allowed).
2. **Proxy/IP-header spoofing** — forged `X-Forwarded-For` bypassing per-IP limits; XFF honored only when `UNVEIL_USE_X_FORWARDED_FOR=1` (existing key tests + Task 3 endpoint tests).
3. **DB unavailable / enforcement error** — must fail closed (block), not admit flood traffic; pinned by Task 2 fail-closed test.
4. **Account enumeration via limits** — 429 responses identical whether the account exists; pinned by existing login/reset tests.
5. **Global limit starving per-user budgets / one user starving all** — global email budget coexists with per-user sub-limits; pinned by per-user independence tests (Tasks 3–4).
6. **Throttling must not duplicate broker submissions** — M6 replay short-circuit + idempotency preserved; email-budget exhaustion is terminal (no send, no attempt row), job stays APPROVED (Task 4).
7. **Password reset confirm / change / OAuth callback / account deletion previously un-limited** — new limits in Tasks 3–4.

## Tasks

### Task 1: `RateLimitEntry` model + migration

**Files:**
- Create: `core/migrations/0023_ratelimitentry.py`
- Modify: `core/models.py`
- Test: `core/tests/test_rate_limit.py` (model unit tests)

**Interfaces:**
- Consumes: none new.
- Produces: `core.models.RateLimitEntry(key: CharField(max_length=200, unique=True), count: PositiveIntegerField, window_start: DateTimeField, updated_at: DateTimeField(auto_now=True))`; migration applies on both SQLite and PostgreSQL; `makemigrations --check` clean afterwards.

- [x] **Step 1: Write the failing test** — `RateLimitEntry` saves with key/count/window_start, `unique(key)` enforced (second save with same key raises), `window_start` read back as stored.
- [x] **Step 2: Run — FAIL** (model/migration don't exist).
- [x] **Step 3: Implement** model in `core/models.py`; create migration `0023_ratelimitentry.py` via `makemigrations` then verify it applies cleanly on the test DB.
- [x] **Step 4: Run — PASS** (model tests + `makemigrations --check --dry-run`).
- [x] **Step 5: Commit** `feat(m7): RateLimitEntry model for shared rate-limit state`.

### Task 2: `DatabaseRateLimiter` + default switch + fail-closed

**Files:**
- Modify: `core/rate_limit.py`
- Modify: `unveil/test_runner.py` (also delete `RateLimitEntry` rows between tests)
- Test: `core/tests/test_rate_limit.py` (DB-limiter unit tests)

**Interfaces:**
- Consumes: `RateLimitEntry` model (Task 1).
- Produces: `DatabaseRateLimiter(clock=None)` with `is_limited(key, max_requests, window_seconds) -> RateLimitResult`, plus `record`, `is_exceeded`, `reset`, `cleanup`, `peek` (same interface as the in-memory `RateLimiter`); `get_rate_limiter()` returns `DatabaseRateLimiter()` by default; any DB error inside `is_limited` returns `RateLimitResult(allowed=False, ...)` (fail closed, logged); in-memory `RateLimiter` class unchanged and still usable via `set_rate_limiter()`.

- [x] **Step 1: Write the failing tests** — (a) exactly `max_requests` allowed under 20 threads × 5 attempts against limit 50 (atomicity); (b) window expiry then allowed again via injected `FakeClock`; (c) `is_exceeded`/`record`/`peek`/`reset`/`cleanup` behave like the in-memory reference; (d) simulated DB error inside `is_limited` → `allowed=False` (fail closed); (e) no raw IP/username in stored keys (query the table, not `_requests`).
- [x] **Step 2: Run — FAIL** (`DatabaseRateLimiter` doesn't exist).
- [x] **Step 3: Implement** `DatabaseRateLimiter` with `select_for_update()` in `transaction.atomic()`, fixed-window counter, retry-on-create-collision loop (max 3) then fail-closed; switch `get_rate_limiter()` default; update test runner to clear table between tests.
  - **Deviation (recorded):** `select_for_update()` dropped — on the SQLite test build it caused `SQLITE_BUSY` under thread contention, tripping fail-closed and masking the atomicity property. Atomicity is preserved by `transaction.atomic()` + the unique-key constraint + create-collision retry; concurrency test runs in `TransactionTestCase` (TestCase's wrapping transaction blocks worker writes). Test-runner cleanup is best-effort (`SimpleTestCase` forbids DB access) and resets to a fresh `DatabaseRateLimiter`, not the in-memory one. **Superseded by Task 7/F1:** the fresh review proved dropping the lock left a Critical lost-increment race on PostgreSQL; `select_for_update()` was restored on the row read (compiles to `FOR UPDATE` on PG, silently omitted on SQLite — full suite + concurrency test green).
- [x] **Step 4: Run — PASS** (all rate-limit unit tests, both limiter implementations covered by existing setUp which calls `set_rate_limiter(RateLimiter())` — keep that for in-memory unit tests; add DB-limiter cases constructing `DatabaseRateLimiter` directly).
- [x] **Step 5: Commit** `feat(m7): database-backed rate limiter, default shared enforcement, fail-closed`.

### Task 3: New endpoint limits — password change, reset confirm, account deletion, OAuth callback

**Files:**
- Modify: `core/rate_limit.py` (config funcs)
- Modify: `core/auth_views.py` (two wrapped views)
- Modify: `core/views.py` (`delete_account` decorator)
- Modify: `core/mailbox_views.py` (`mailbox_oauth_callback` decorator)
- Modify: `unveil/urls.py` (wire wrapped views before `include("django.contrib.auth.urls")`)
- Test: `core/tests/test_rate_limit.py` (new endpoint tests)

**Interfaces:**
- Consumes: `get_rate_limiter()` (Task 2).
- Produces: config funcs `get_password_change_limit()` (10/hr, per user, key `rl:password_change:user:<id>`), `get_password_reset_confirm_limit()` (5/hr, per IP), `get_account_delete_limit()` (5/hr, per user); `RateLimitedPasswordChangeView(PasswordChangeView)` with per-user check on POST; `RateLimitedPasswordResetConfirmView` (stock `PasswordResetConfirmView`) with per-IP check on POST; `delete_account` decorated per-user; `mailbox_oauth_callback` decorated (per-user when authenticated, per-IP otherwise); URLs `/accounts/password/change/` and `/accounts/password_reset/confirm/<uidb64>/<token>/` use the wrapped views ahead of the auth include.

- [x] **Step 1: Write the failing tests** — password change blocked after N per-user attempts (429 + Retry-After), GET form not limited, different users independent; password-reset confirm blocked after per-IP limit, identical 429 for valid/invalid tokens (enumeration); account deletion blocked after limit, GET form not limited; OAuth callback blocked after per-user/IP limit, start route unaffected; XFF spoofing does not bypass per-user limits.
- [x] **Step 2: Run — FAIL**.
- [x] **Step 3: Implement** config funcs, two wrapped views, decorators, URL wiring.
- [x] **Step 4: Run — PASS** (new endpoint tests + existing auth endpoint tests unchanged).
- [x] **Step 5: Commit** `feat(m7): rate limits on password change, reset confirm, account deletion, OAuth callback`.
  - **Deviations (recorded):** (1) wrapped views check in `dispatch`, not `post` — stock `PasswordResetConfirmView.dispatch` short-circuits for valid (302) and invalid (render) links, so a `post` override never runs; (2) real confirm path is `accounts/reset/<uidb64>/<token>/` (plan's `password_reset/confirm/` does not exist in `django.contrib.auth.urls`) — wrapped view wired at the stock path with the stock name; (3) middleware no longer clobbers view-set `X-RateLimit-*` headers (contradictory `Remaining: 195` + `Retry-After: 3590` on view 429s).

### Task 4: Mailbox polling budget + outbound email budgets

**Files:**
- Modify: `core/rate_limit.py` (poll + email config funcs, `email_budget_exceeded(user)` helper)
- Modify: `core/jobs.py` (`_poll_connection` budget check + reschedule at reset)
- Modify: `core/submissions/adapters/email.py` (budget check before SMTP send)
- Modify: `core/management/commands/send_removal.py` (same helper in `send_one`)
- Test: `core/tests/test_rate_limit.py` (poll budget), `core/tests/test_send_removal.py` (email budget CLI + adapter)

**Interfaces:**
- Consumes: `get_rate_limiter()` (Task 2).
- Produces: config funcs `get_mailbox_poll_limit()` (24/hr per user), `get_email_limit_per_user()` (20/hr), `get_email_limit_global()` (100/hr global); helper `consume_email_budget(user_id) -> bool` (records attempt, returns False when exhausted — used by both send paths before any SMTP I/O); `_poll_connection` skips polling and re-enqueues at `reset_at` when the user's poll budget is exhausted (no state change, no mail touched); adapter returns `SubmissionResult(ok=False, error_class=PERMANENT, retryable=False, evidence={"reason": "email budget exhausted"})` with no attempt row and no send when exhausted.

- [x] **Step 1: Write the failing tests** — (a) poll handler over budget does not poll (pipeline not invoked), job completes, next poll scheduled at window end; (b) adapter over budget → no `mail.outbox` message, no `SubmissionAttempt` created, PERMANENT result, request stays APPROVED; (c) `send_removal` CLI over budget → `send_one` skips, no transition to SENT, stdout skip message; (d) global email budget shared across two users (second user blocked after combined total hits limit); (e) legitimate send under budget succeeds and counts one attempt.
- [x] **Step 2: Run — FAIL**.
- [x] **Step 3: Implement** config funcs, helper, poll-handler check/reschedule, adapter check before send (after recipient check, before idempotency row), CLI check in `send_one`.
- [x] **Step 4: Run — PASS** (new budget tests + existing email/send_removal tests unchanged).
- [x] **Step 5: Commit** `feat(m7): mailbox polling budget + per-user/global outbound email budgets`.
  - **Notes (recorded):** budget check sits before the idempotency row (per plan + test: no attempt row on exhaustion), one step earlier than design §5's "immediately before send" — no send happens either way; `user_limit_key()` added as the shared key schema; operator/legacy poll branch has no per-user budget (documented, single shared mailbox).

### Task 5: Settings and `.env.example` documentation

**Files:**
- Modify: `unveil/settings.py` (comments: database-backed default, new env vars)
- Modify: `.env.example` (all `UNVEIL_RATE_LIMIT_*` vars with defaults)
- Test: none (existing settings load tests cover import)

**Interfaces:**
- Consumes: none.
- Produces: settings comment block listing every `UNVEIL_RATE_LIMIT_*` variable with default and scope; `.env.example` with all variables uncommented/exampled.

- [x] **Step 1: Write the check** — `unveil/settings.py` imports cleanly and `get_rate_limiter()` returns `DatabaseRateLimiter` with defaults (no env set).
- [x] **Step 2: Run — FAIL** (docs missing; settings comments still say in-memory default).
- [x] **Step 3: Implement** update settings comments + `.env.example`.
- [x] **Step 4: Run — PASS** (settings import + `manage.py check`).
- [x] **Step 5: Commit** `feat(m7): rate-limit settings documentation and .env.example`.

### Task 6: Full verification battery

- [x] **Step 1:** Run battery: full `core.tests`; `manage.py check`; `makemigrations --check --dry-run` (expect none after migration committed); `import_seed` ×2 (idempotent); `git diff main...HEAD -- requirements.txt` empty; `manage.py test --tag`? (none needed). **Result: 570 tests exit 0; check clean; no migration changes; seed 2nd run created=0; requirements unchanged vs origin/main; `pip check` clean.**
- [x] **Step 2:** Commit nothing if clean (all changes already committed in Tasks 1–5); verify working tree clean. **(Only the plan/spec docs remain untracked — committed with Task 8.)**
- [x] **Step 3:** Commit `test(m7): full verification battery passes` only if test files changed here (they don't — skip commit).

### Task 7: Fresh adversarial review + fixes

- [x] **Step 1:** Dispatch fresh-context adversarial subagent (general) over the Task 1–6 diff with the spec §2/§9 lists (races, distributed-worker consistency, proxy-header trust, DoS via the limiter itself, enumeration leaks, retry behavior, alternate-endpoint bypasses, global starvation, privacy leaks, SQLite vs PostgreSQL differences).
- [x] **Step 2:** Re-grade findings; fix Critical/Important in ONE pass, each RED→GREEN; ledger remaining Minors honestly.
- [x] **Step 3:** Re-run battery green; commit `fix(m7): adversarial-review fixes`.
  - **Findings (fresh reviewer, 2026-12-30):** F1 Critical — `_bump` read-modify-write had no row lock → lost increments / over-admission on PostgreSQL READ COMMITTED (SQLite masked it); F2 Important — `cleanup()` never invoked in production → unbounded `RateLimitEntry` growth under IP-rotation/username-grinding, `window_start` unindexed; F3 Important — fail-closed limiter errors were indistinguishable from exhaustion → a transient DB blip terminally dropped an authorized send; F4–F8 Minor — global-deny burned per-user slots, deferral ignored the enqueue guard's return (chain-drop race), tautological default-limiter test, decorative privacy test, `record()` could raise into the login signal.
  - **Fixes (all 8, one RED→GREEN pass):** F1 restored `select_for_update()` on the row read (compiles to `FOR UPDATE` on PG, omitted on SQLite — concurrency test confirms no SQLite regression) + corrected the false `models.py` docstring; F2 `tick` prunes rows >24h old every pass, `window_start` indexed (migration `0024`), prune best-effort; F3 `RateLimitResult.degraded` + `email_budget_state()` → adapter returns TRANSIENT/retryable on degraded (scheduler retries, bounded), CLI reports "rate limiter unavailable", exhaustion stays terminal PERMANENT, poll treats degraded as defer; F4 both budget checks in one transaction, global-deny rolls back the per-user increment; F5 deferral creates its successor directly via `create_dedupe` with a deterministic per-window key (racing handlers converge on exactly one — the guard could refuse both); F6 default test asserts the module default without calling `reset_rate_limit_state()` + new cross-instance shared-counters test; F7 privacy test exercises the real `check_rate_limit → _hash_ip` path; F8 `record()` never raises (any DB error swallowed after retry budget).
  - **Note:** this reverses the Task 2 deviation (select_for_update dropped for SQLITE_BUSY) — re-adding it in the current `.filter().first()` shape passes the full suite incl. the `TransactionTestCase` concurrency test; the earlier SQLITE_BUSY was not reproduced. Ledger Minors: none left unfixed (all 5 fixed); residual documented risk = the mutual-handler deferral race is made idempotent rather than structurally impossible (create_dedupe uniqueness bounds it to ≤2 benign extra polls).

### Task 8: Documentation

**Files:** `PROJECT.md`, `docs/security/threat-model.md`, `docs/security/rate-limiting-threat-model.md`, `README.md`, `CHANGELOG.md`, `docs/roadmap.md`
- [x] **Step 1:** Update PROJECT.md (M7 section: database-backed default, in-memory fallback, new coverage), threat models (storage section rewritten; new email-budget + endpoint rows; honest boundary-burst note), README (rate-limit paragraph + self-hosting env vars), CHANGELOG (`[Unreleased]` M7 entry — implemented, not live-verified where applicable), roadmap (M7 done).
- [x] **Step 2:** Verify every claim against code (no "distributed" claims beyond single-DB honesty; no live-tested claims). Docs reconciled with the review fixes: threat-model atomicity section now states `select_for_update` semantics honestly (PG lock / SQLite omission), degraded-vs-exhausted split documented, tick pruning replaces the "not wired" gap, 63-test inventory updated, design doc §6 records the post-review amendments.
- [x] **Step 3:** Commit `docs(m7): rate-limit documentation — PROJECT, threat models, README, changelog, roadmap` (commit `abd2e8d`, includes plan + design doc per milestone convention).

### Task 9: Push, PR, CI, merge

- [x] **Step 1:** Create branch `m7-rate-limits` from `main`; push; open PR against `main` (body: summary, design doc link, coverage list, fail-closed behavior, test count, honest labels) — PR #6, diff `ab9fdea..abd2e8d` (28 files, +2326/-187) inspected before opening.
- [x] **Step 2:** Watch CI (test + docker via `ci.yml`); fix failures; re-run until green — both checks passed, no reruns needed.
- [x] **Step 3:** Merge `--no-ff` with convention message `Merge branch 'm7-rate-limits' — M7 rate limits and abuse prevention` (merge commit `cf1dc1e`); pushed `main`; verified `origin/main` == `main`, tree clean, no new tag, no deploy; branch deleted local + remote. Final suite on `main`: 583 tests exit 0, `check` clean.

## Self-review notes

- Spec §3's "no in-memory-only default" is the binding constraint: `get_rate_limiter()` must return `DatabaseRateLimiter` by default; `RateLimiter` stays as an opt-in via `set_rate_limiter()`.
- `send_removal.send_one()` sends `EmailMessage` directly (bypasses the adapter) — the email-budget helper in `core/rate_limit.py` is consumed by BOTH paths (Task 4 interfaces).
- Migration must exist before `makemigrations --check` passes; create it with `makemigrations` and commit it.
- Type consistency: `RateLimitResult.allowed`/`remaining`/`reset_at`/`limit` used by middleware, decorators, and tests unchanged.

Plan length vs spec: proportionate; no implementation bodies beyond pinned values.
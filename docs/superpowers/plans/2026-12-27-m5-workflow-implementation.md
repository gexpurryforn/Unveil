# M5 — Broker Coverage & Real-World Workflow Readiness: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the backend infrastructure (submission adapters, tick-loop scheduler, discovery re-checks, IMAP classification, monitoring) that lets Unveil discover exposures, submit removal requests through reusable adapters, track responses, and monitor for re-appearance — all auditable and idempotent.

**Architecture:** Database-backed tick-loop over persistent `ScheduledJob` rows with atomic conditional-UPDATE claiming; submission adapters (`core/submissions/`) with email + manual channels and `SubmissionAttempt` idempotency; `DiscoveryScan` gains an AES-GCM-encrypted identifier column for re-checks; `core/mail/` IMAP classification against synthetic mailboxes; no new dependencies, no website redesign.

**Tech Stack:** Django 5.2 (monolith), Python stdlib smtplib/imaplib/email, AES-GCM via existing `core/crypto.py`, SQLite dev / PostgreSQL CI, `locmem` email backend in tests.

**Spec:** `docs/superpowers/specs/2026-12-27-m5-workflow-architecture.md` — the plan argues from the spec; executors read both.

## Global Constraints

- Django monolith; single app `core`; no Celery/Redis/queue; no mandatory paid APIs (verbatim from spec).
- Python stdlib SMTP/IMAP where practical; no website visual redesign; frontend only for genuine new capability (§11 touchpoints only).
- Synthetic identities only; no live broker submissions; no real mailbox access; no unsupported production-readiness claims (verbatim from spec).
- Existing 182-test suite is the regression baseline; aim for zero modifications to existing tests (verbatim from decision #6).
- `test_authorize_transitions_draft_to_approved` asserts authorization leaves the request `APPROVED`; `test_scan_create_then_detail_shows_findings` does not assert scan status; `send_removal` tests pin the CLI contract exactly.
- Research output requires owner approval before entering production seed data; fictional brokers (`brokers.example.json`) move to test fixtures only.

## Review Focus

| Input / failure mode | Expected behavior | Owning task |
|---|---|---|
| Duplicate submission job enqueue | dedupe_key prevents duplicate `ScheduledJob` | Tick-loop scheduling |
| External send with unknown delivery | record AMBIGUOUS, never auto-retry | Submission adapters |
| Process crash after claiming a job | lease expiry (15 min) reclaims the job | Tick-loop scheduling |
| Malformed IMAP message | classified AMBIGUOUS, stored as hash only | IMAP classification |
| Email claiming independent removal | `removal_confirmed` → `BROKER_CLAIMS_REMOVED` only, never `VERIFIED_REMOVED` | IMAP classification |
| Authorization without send | request stays `APPROVED` after authorize POST | Submission integration |
| Pre-M5 hash-only scan rechecked | `recheck_unsupported`, honest gap | Discovery |
| Encrypted identifier leak | plaintext never in responses/logs/audit | Discovery identifier storage |
| Manual submission without user confirmation | `SubmissionAttempt` stays unconfirmed; no APPROVED→SENT | Manual submission |
| send_removal --confirm without --confirm | CommandError, no mail | Preserved CLI contract |

---

### Task 1: Submission adapter abstraction + SubmissionAttempt model

**Files:**
- Create: `core/submissions/__init__.py`
- Create: `core/submissions/base.py`
- Create: `core/submissions/registry.py`
- Create: `core/migrations/0012_submissionattempt.py`
- Modify: `core/models.py`
- Test: `core/tests/test_submissions_base.py`

**Interfaces:**
- Produces: `core.submissions.base.ErrorClass`, `DisclosurePlan`, `SubmissionResult`, `SubmissionAdapter` (abstract class with `channel`, `implemented`, `validate(req, plan)`, `submit(req, plan, *, approval)`); `core.submissions.registry.adapter_for(channel)`, `registry.register()`.
- Consumes: `RemovalRequest`, `Broker`, `IdentityProfile`, `core.letters.build_deletion_email`, `core.lifecycle.transition`, `core.audit.record_event`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_submissions_base.py
def test_error_class_enum_values():
    from core.submissions.base import ErrorClass
    assert ErrorClass.TRANSIENT == "transient"
    assert ErrorClass.PERMANENT == "permanent"
    assert ErrorClass.NEEDS_USER == "needs_user"
    assert ErrorClass.AMBIGUOUS == "ambiguous"
    assert ErrorClass.NOT_IMPLEMENTED == "not_implemented"

def test_adapter_validate_requires_approved_state():
    # adapter.validate returns errors when state != APPROVED
    ...

def test_adapter_submit_is_abstract():
    # instantiating a subclass without submit() raises TypeError
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_submissions_base -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.submissions'`

- [ ] **Step 3: Implement `ErrorClass`, `DisclosurePlan`, `SubmissionResult`, `SubmissionAdapter` in `core/submissions/base.py`**

One line: module mirrors the spec §4.1 interface; `ErrorClass` is a `str, Enum`; `SubmissionAdapter` is an `ABC` with abstract `channel`, `implemented`, `validate`, `submit`.

- [ ] **Step 4: Implement `adapter_for` + `register` in `core/submissions/registry.py`**

One line: module-level `_ADAPTERS` dict; `register()` decorator adds by channel; `adapter_for(channel)` returns instance or raises `KeyError`.

- [ ] **Step 5: Add `SubmissionAttempt` model to `core/models.py`**

Fields: FK removal_request (CASCADE), channel, idempotency_key (unique), state (prepared|confirmed|failed|skipped), delivery_ref (nullable), error_class (nullable), attempts, created_at/confirmed_at, evidence (JSON, redacted), retryable. Index on `(removal_request, idempotency_key)`.

- [ ] **Step 6: Create migration `0012_submissionattempt.py`**

Run: `.venv\Scripts\python manage.py makemigrations --name submissionattempt core` — verify generated migration matches model; hand-edit if needed.

- [ ] **Step 7: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_submissions_base core.tests.test_models core.tests.test_send_removal -v`
Expected: all PASS

- [ ] **Step 8: Commit**

```bash
git add core/submissions/ core/migrations/0012_submissionattempt.py core/models.py core/tests/test_submissions_base.py
git commit -m "feat(m5): submission adapter abstraction + SubmissionAttempt model"
```

---

### Task 2: Email submission adapter

**Files:**
- Create: `core/submissions/adapters/__init__.py`
- Create: `core/submissions/adapters/email.py`
- Modify: `core/submissions/registry.py`
- Test: `core/tests/test_submissions_email.py`

**Interfaces:**
- Produces: `EmailSubmissionAdapter` (channel="email", implemented=True); `validate(req, plan)` checks state==APPROVED, broker has email channel, disclosure fields non-empty; `submit(req, plan, *, approval)` builds email via `build_deletion_email`, sends via `django.core.mail.EmailMessage`, records Message-ID as delivery_ref, returns `SubmissionResult`.
- Consumes: `SubmissionAdapter` base, `registry.register`, `core.letters.build_deletion_email`, `core.audit.record_event`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_submissions_email.py
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_email_submission_sends_and_records_attempt():
    # approved request + broker with email channel -> 1 email in outbox,
    # SubmissionAttempt confirmed with delivery_ref = Message-ID
    ...

def test_email_submission_rejects_unapproved_request():
    # DRAFT request -> validate returns error, no mail sent
    ...

def test_email_submission_skips_broker_without_email_channel():
    # broker has only web_form channel -> submit returns NOT_IMPLEMENTED,
    # no mail sent, state unchanged
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_submissions_email -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.submissions.adapters'`

- [ ] **Step 3: Implement `EmailSubmissionAdapter` in `core/submissions/adapters/email.py`**

One line: `submit()` validates inside `transaction.atomic()`, builds body via `build_deletion_email`, sends `EmailMessage`, extracts `email.message().get("Message-ID")` as delivery_ref, creates `SubmissionAttempt(idempotency_key=...)` before I/O.

- [ ] **Step 4: Register adapter in `core/submissions/registry.py`**

`register(EmailSubmissionAdapter())`.

- [ ] **Step 5: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_submissions_email core.tests.test_send_removal core.tests.test_views -v`
Expected: all PASS (send_removal CLI contract unchanged)

- [ ] **Step 6: Commit**

```bash
git add core/submissions/adapters/email.py core/submissions/adapters/__init__.py core/submissions/registry.py core/tests/test_submissions_email.py
git commit -m "feat(m5): email submission adapter"
```

---

### Task 3: Manual submission adapter + disclosure package rendering

**Files:**
- Create: `core/submissions/adapters/manual.py`
- Test: `core/tests/test_submissions_manual.py`

**Interfaces:**
- Produces: `ManualAdapter` (channel="manual", implemented=True); `submit()` creates `SubmissionAttempt` in "prepared" state (no network I/O), returns `SubmissionResult(ok=False?)` — actually `ok=True` for "package ready", error_class=None, delivery_ref=None, with `prepared=True` flag; caller renders package.
- Consumes: `SubmissionAdapter` base, `registry.register`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_submissions_manual.py
def test_manual_submission_prepares_without_sending():
    # no mail in outbox; SubmissionAttempt state=prepared; delivery_ref=None
    ...

def test_manual_submission_confirms_transitions_to_sent():
    # mark attempt confirmed -> SubmissionAttempt state=confirmed,
    # confirmed_at set, audit event recorded
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_submissions_manual -v`
Expected: FAIL

- [ ] **Step 3: Implement `ManualAdapter` in `core/submissions/adapters/manual.py`**

One line: `validate()` checks state==APPROVED; `submit()` creates `SubmissionAttempt(state="prepared")` inside transaction, returns result with `prepared=True`.

- [ ] **Step 4: Register adapter + confirm helper**

Register `ManualAdapter()`; add `confirm(attempt_id, user)` helper on `SubmissionAttempt` that sets state="confirmed", `confirmed_at=now`, emits `submission.confirmed` audit event.

- [ ] **Step 5: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_submissions_manual -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add core/submissions/adapters/manual.py core/tests/test_submissions_manual.py
git commit -m "feat(m5): manual submission adapter"
```

---

### Task 4: Tick-loop scheduler model + claim primitive

**Files:**
- Create: `core/scheduler.py`
- Create: `core/migrations/0013_scheduledjob.py`
- Modify: `core/models.py`
- Test: `core/tests/test_scheduler.py`

**Interfaces:**
- Produces: `ScheduledJob` model (job_type, payload JSON, dedupe_key unique, owner FK null=True, run_at, expires_at, status pending|running|done|failed|expired|cancelled, attempts, max_attempts, locked_at, locked_by, last_error, created_at/updated_at/finished_at); indexes `(status, run_at)`, `(job_type, status)`.
- `claim_jobs(worker_id, batch=25, lease_minutes=15, job_type=None)` → list of locked job IDs using single conditional UPDATE (portable across SQLite/PostgreSQL).
- `complete_job(job_id, outcome)`, `fail_job(job_id, error_class, message_redacted)`, `release_job(job_id)`.
- Consumes: Django `timezone`, `F` expressions, `transaction.atomic`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_scheduler.py
def test_claim_is_atomic_under_concurrency():
    # two workers claim overlapping pending jobs; each job claimed exactly once
    ...

def test_lease_expiry_reclaims_stale_job():
    # job locked 20 min ago -> reclaimable; attempts incremented
    ...

def test_dedupe_key_prevents_duplicate_enqueue():
    # get_or_create on dedupe_key returns existing job
    ...

def test_backoff_sets_future_run_at():
    # failure requeues with exponential backoff capped at 1h
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_scheduler -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.scheduler'`

- [ ] **Step 3: Add `ScheduledJob` to `core/models.py`**

One line: model per spec §5.1; `status` choices; `indexes` on `(status, run_at)` and `(job_type, status)`.

- [ ] **Step 4: Create migration `0013_scheduledjob.py`**

Run makemigrations; verify.

- [ ] **Step 5: Implement `claim_jobs` / `complete_job` / `fail_job` / `release_job` in `core/scheduler.py`**

One line: `claim_jobs` does `filter(status=PENDING, run_at__lte=now, dedupe...)[:batch]` then conditional UPDATE `status=RUNNING, locked_at=now, locked_by=worker, attempts=F("attempts")+1` where `locked_at IS NULL OR locked_at < now - lease`.

- [ ] **Step 6: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_scheduler core.tests.test_models -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add core/scheduler.py core/migrations/0013_scheduledjob.py core/models.py core/tests/test_scheduler.py
git commit -m "feat(m5): tick-loop scheduler model + atomic claim"
```

---

### Task 5: Scheduler management command (`tick`)

**Files:**
- Create: `core/management/commands/tick.py`
- Test: `core/tests/test_tick_command.py`

**Interfaces:**
- Produces: `Command` class; `handle(*args, **options)` with `--once`/`--interval`, `--max-jobs`, `--job-type`, `--worker-id`. Runs claim → execute handlers → complete/fail loop. Safe for concurrent execution.
- Consumes: `claim_jobs` from `core.scheduler`; job handler registry (Task 7 wires handlers).

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_tick_command.py
def test_tick_once_claims_and_runs_pending_job():
    # create pending job with handler; call_command('tick', '--once') -> job done
    ...

def test_tick_is_safe_concurrent():
    # two tick processes don't double-execute same job
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_tick_command -v`
Expected: FAIL

- [ ] **Step 3: Implement `tick` command in `core/management/commands/tick.py`**

One line: parses options, loops claiming `max-jobs` jobs, dispatches to handler registry, marks done/failed with backoff; `--once` runs one pass; `--interval` loops with sleep.

- [ ] **Step 4: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_tick_command -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add core/management/commands/tick.py core/tests/test_tick_command.py
git commit -m "feat(m5): tick management command"
```

---

### Task 6: Job handler registry + discovery_run handler

**Files:**
- Create: `core/jobs.py`
- Modify: `core/discovery/engine.py`
- Test: `core/tests/test_jobs_discovery.py`

**Interfaces:**
- Produces: `HANDLERS` dict mapping job_type → handler callable; `discovery_run_handler(job)` runs `DiscoveryEngine.run(user, ...)` from payload ids; marks scan completed/failed/partial based on adapter results.
- `DiscoveryEngine.run` gains: per-adapter result capture (ok/error_class/duration), `status="failed"` when all fail, `partial=True` when some fail; `adapter_results` JSONField on `DiscoveryScan`.
- Consumes: `DiscoveryEngine`, `DiscoveryScan`, `ScheduledJob`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_jobs_discovery.py
def test_discovery_run_handler_persists_adapter_results():
    # job with adapter failure -> scan.status=completed partial=True, adapter_results recorded
    ...

def test_all_adapters_failed_sets_scan_failed():
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_jobs_discovery -v`
Expected: FAIL

- [ ] **Step 3: Add `adapter_results` JSONField + status handling to `DiscoveryScan`**

Migration `0014_discoveryscan_adapter_results.py`.

- [ ] **Step 4: Implement failure capture + status rules in `core/discovery/engine.py`**

One line: wrap each adapter call in try/except, capture `(adapter_name, ok, error_class, message_redacted, duration)`; set status per rules.

- [ ] **Step 5: Implement `core/jobs.py` handler registry + discovery_run handler**

- [ ] **Step 6: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_jobs_discovery core.tests.test_discovery_engine core.tests.test_discovery_views -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add core/jobs.py core/discovery/engine.py core/migrations/0014_*.py core/tests/test_jobs_discovery.py
git commit -m "feat(m5): job handler registry + discovery_run handler"
```

---

### Task 7: Submission send handler + authorize view integration

**Files:**
- Modify: `core/jobs.py` (add submission_send handler)
- Modify: `core/views.py` (removal_request_authorize enqueues job)
- Modify: `core/submissions/registry.py` (wire adapter_for into handler)
- Test: `core/tests/test_jobs_submission.py`
- Test: `core/tests/test_m4e_journeys.py` (only if needed — aim zero changes)

**Interfaces:**
- Produces: `submission_send_handler(job)` resolves RemovalRequest id from payload, re-checks state==APPROVED + approval stamps + channel inside transaction, calls adapter.submit(), creates/confirms SubmissionAttempt, transitions SENT (email) or leaves prepared (manual).
- `removal_request_authorize` POST: `transition(..., APPROVED)` then `ScheduledJob.objects.get_or_create(dedupe_key="submit:<pk>:<approved_at>", ...)`; leaves state APPROVED.
- Consumes: `SubmissionAttempt`, `adapter_for`, `lifecycle.transition`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_jobs_submission.py
def test_authorize_enqueues_but_stays_approved():
    # POST authorize -> state == APPROVED, one ScheduledJob created
    ...

def test_submission_send_email_handler_sends_and_transitions():
    # approved email request -> job sends mail, state -> SENT, attempt recorded
    ...

def test_submission_send_manual_prepares_without_sending():
    # manual channel -> attempt prepared, no mail, state stays APPROVED
    ...

def test_duplicate_enqueue_is_idempotent():
    # two authorize POSTs -> one job (dedupe_key)
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_jobs_submission -v`
Expected: FAIL

- [ ] **Step 3: Implement `submission_send_handler` in `core/jobs.py`**

One line: inside `transaction.atomic()`, reload request, re-validate state==APPROVED and approval stamps, `adapter_for(channel).submit(...)`, create `SubmissionAttempt(idempotency_key=...)` before I/O, on email success `transition(req, "SENT", actor=None)`, on AMBIGUOUS record and stop.

- [ ] **Step 4: Update `removal_request_authorize` to enqueue job**

Replace auto-send with `get_or_create(dedupe_key=...)`.

- [ ] **Step 5: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_jobs_submission core.tests.test_m4e_journeys core.tests.test_views core.tests.test_send_removal -v`
Expected: PASS, zero modifications to m4e_journeys or send_removal tests.

- [ ] **Step 6: Commit**

```bash
git add core/jobs.py core/views.py core/tests/test_jobs_submission.py
git commit -m "feat(m5): submission_send handler + authorize enqueues only"
```

---

### Task 8: Encrypted identifier storage on DiscoveryScan

**Files:**
- Create: `core/migrations/0015_discoveryscan_identifier_encrypted.py`
- Modify: `core/models.py`
- Modify: `core/discovery/engine.py` (populate at scan creation; decrypt inside execution)
- Test: `core/tests/test_discovery_identifier_encryption.py`

**Interfaces:**
- Produces: `DiscoveryScan.identifier_value_encrypted` (TextField, nullable); `DiscoveryScan.set_identifier_value(value)` / `get_identifier_value()` using existing AES-GCM vault (`core/crypto.py`) with AAD `unveil-scan-owner:<user_id>`; historical scans keep `identifier_value_hash` only.
- Consumes: `core.crypto` encrypt/decrypt, `core/audit.py` redaction (never log plaintext).

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_discovery_identifier_encryption.py
def test_scan_stores_encrypted_not_plaintext():
    # scan.get_identifier_value() roundtrips; DB row has no plaintext substring
    ...

def test_decryption_bound_to_owner():
    # ciphertext created for user A fails AAD check for user B
    ...

def test_hash_only_scan_recheck_unsupported():
    # scan with null encrypted value returns recheck_unsupported
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_discovery_identifier_encryption -v`
Expected: FAIL

- [ ] **Step 3: Add field + migration**

`identifier_value_encrypted = models.TextField(null=True, blank=True)`; makemigrations.

- [ ] **Step 4: Implement encrypt/decrypt helpers on DiscoveryScan**

One line: `set_identifier_value` encrypts with user-bound AAD; `get_identifier_value` decrypts; both use `core.crypto`.

- [ ] **Step 5: Populate at scan creation in engine**

`DiscoveryEngine.run` calls `scan.set_identifier_value(identifier_value)` before persisting.

- [ ] **Step 6: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_discovery_identifier_encryption core.tests.test_discovery_engine core.tests.test_discovery_models -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add core/migrations/0015_*.py core/models.py core/discovery/engine.py core/tests/test_discovery_identifier_encryption.py
git commit -m "feat(m5): encrypted identifier storage on DiscoveryScan"
```

---

### Task 9: Discovery re-check + recheck_unsupported

**Files:**
- Modify: `core/discovery/engine.py` (recheck scheduling)
- Create: `core/migrations/0016_discoveryscan_recheck_of.py`
- Modify: `core/models.py` (DiscoveryScan.recheck_of FK self)
- Modify: `core/jobs.py` (discovery_recheck handler)
- Test: `core/tests/test_jobs_discovery_recheck.py`

**Interfaces:**
- Produces: `DiscoveryScan.recheck_of` (FK self, null); `discovery_recheck_handler(job)` creates new scan linked to predecessor, re-runs engine using decrypted identifier; `recheck_unsupported` when no encrypted value (hash-only scan).
- Consumes: `DiscoveryScan.get_identifier_value()`, `DiscoveryEngine.run`.

- [ ] **Step 1: Write the failing test**

```python
# core/tests/test_jobs_discovery_recheck.py
def test_recheck_creates_linked_scan():
    # discovery_recheck job -> new scan with recheck_of=predecessor
    ...

def test_hash_only_scan_recheck_unsupported():
    # no encrypted value -> job records recheck_unsupported, no adapter run
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python manage.py test core.tests.test_jobs_discovery_recheck -v`
Expected: FAIL

- [ ] **Step 3: Add `recheck_of` FK + migration**

- [ ] **Step 4: Implement recheck scheduling on scan completion + handler**

- [ ] **Step 5: Run tests and verify pass**

Run: `.venv\Scripts\python manage.py test core.tests.test_jobs_discovery_recheck core.tests.test_jobs_discovery -v`
Expected: PASS

- [ ] **Step 6: Commit**

---

### Task 10: Cross-scan finding dedup + first_seen_at

**Files:**
- Create: `core/migrations/0017_discoveryfinding_first_seen_at.py`
- Modify: `core/models.py` (DiscoveryFinding.first_seen_at)
- Modify: `core/discovery/engine.py` (cross-scan dedup at persist)
- Test: `core/tests/test_discovery_dedup.py`

**Interfaces:**
- Produces: `DiscoveryFinding.first_seen_at` (DateTimeField); engine persist links `(identifier_value_hash, source, match_value)` across scans.
- Consumes: existing dedup `set`.

- [ ] **Step 1–6:** TDD cycle: test cross-scan dedup sets first_seen_at from earlier scan; new finding gets first_seen_at=now; run tests; commit.

---

### Task 11: IMAP classification (synthetic mailboxes)

**Files:**
- Create: `core/mail/__init__.py`
- Create: `core/mail/client.py` (ImapClient ABC + FakeImap)
- Create: `core/mail/classify.py`
- Create: `core/migrations/0018_inboundmessage.py`
- Modify: `core/models.py` (InboundMessage model)
- Modify: `core/jobs.py` (email_poll handler)
- Create: `core/management/commands/poll_mailbox.py`
- Test: `core/tests/test_mail_classify.py`, `core/tests/test_mail_client.py`

**Interfaces:**
- Produces: `ImapClient` ABC (fetch_unseen → list of raw messages); `FakeImap` for tests; `classify(message) -> (classification, confidence, snippet_redacted)`; `InboundMessage` model (classification, confidence, snippet, linked removal_request via reply_token/Message-ID); `email_poll_handler(job)` polls → classifies → links → acts (ACK→ACKNOWLEDGED, rejection→DENIED, info→NEEDS_USER, broker claim→BROKER_CLAIMS_REMOVED, never VERIFIED_REMOVED).
- Consumes: stdlib `imaplib`/`email`, `core.lifecycle.transition`, `core.audit.record_event`, env `UNVEIL_IMAP_*` (absent → no-op with warning).

- [ ] **Step 1–6:** TDD cycle for classify() covering all 8 classes + malformed MIME + hostile headers (CR/LF, oversized).
- [ ] **Step 7–10:** InboundMessage model + migration + email_poll handler + poll_mailbox command; tests with FakeImap.
- [ ] **Step 11:** Run full mail + jobs test subset; commit.

---

### Task 12: Deadline follow-up reminders

**Files:**
- Modify: `core/jobs.py` (deadline_followup handler)
- Test: `core/tests/test_jobs_deadline.py`

**Interfaces:**
- Produces: `deadline_followup_handler(job)` for ACTIVE_STATES requests: refresh `next_action_at`, emit one `request.overdue` audit per request per day (dedupe `overdue:<request_id>:<date>`), send minimal reminder mail (state + deadline + link only — no identity fields, no payload).
- Consumes: `lifecycle.is_overdue`, `core.mail` send helper.

- [ ] **Step 1–6:** TDD cycle; commit.

---

### Task 13: Verification check + recheck_unsupported honesty

**Files:**
- Modify: `core/jobs.py` (verification_check handler)
- Test: `core/tests/test_jobs_verification.py`

**Interfaces:**
- Produces: `verification_check_handler(job)` for VERIFIED_REMOVED requests: re-runs privacy-preserving adapters only; not found → evidence + bump `Exposure.last_checked_at`; found → REAPPEARED with evidence; unsupported → `recheck_unsupported` recorded honestly. Never VERIFIED_REMOVED from this path.
- Consumes: `DiscoveryEngine`, `Exposure`.

- [ ] **Step 1–6:** TDD cycle; commit.

---

### Task 14: Website touchpoints (functional only)

**Files:**
- Modify: `core/templates/core/scan_detail.html` (meta-refresh while pending/running; partial-run banner from adapter_results)
- Modify: `core/templates/core/broker_detail.html` (per-channel capability line: automated vs manual)
- Modify: `core/templates/core/removal_request_detail.html` (submission attempt history + manual confirmation block + recheck_unsupported note)
- Test: `core/tests/test_views.py` (aim zero changes; verify existing assertions hold)
- Design: existing unslop classes only; no new styles.

- [ ] **Step 1–6:** Implement three template changes; run journey tests; commit.

---

### Task 15: Research validation + import seed integration (owner-gated)

**Files:**
- Modify: `data/brokers.researched-*.json` (from research agents; merged only after owner approval)
- Modify: `core/management/commands/import_seed.py` (stop importing brokers.example.json into directory; point to researched file)
- Move: `data/brokers.example.json` → `core/tests/fixtures/brokers.example.json`
- Modify: `core/tests/test_registry.py` / `test_views.py` / `test_models.py` / `test_lifecycle.py` (repoint example-broker paths to fixtures)

**Interfaces:**
- Produces: researched broker records imported only after owner approval; fictional records fixture-only.
- Consumes: `import_brokers` from `core.registry`.

- [ ] **Step 1:** Review research agent output against primary-source gates (done by me, then owner sign-off).
- [ ] **Step 2:** Move fictional file to fixtures; update import_seed + test paths.
- [ ] **Step 3:** Import approved researched records; run test_registry + seed idempotency smoke; commit.

---

### Task 16: Adversarial security review + regression tests

**Files:**
- Modify: `docs/security/threat-model.md` (add M5 risks/controls)
- Create: `core/tests/test_m5_security.py` (duplicate-send prevention, approval enforcement, ambiguous-not-retried, payload-not-logged, IMAP untrusted, stale-job recovery)
- Test: full `core.tests`

**Interfaces:**
- Produces: regression tests pinning every Review Focus row; updated threat model.

- [ ] **Step 1–6:** Review threat model; write security tests; run full suite; commit.

---

### Task 17: SQLite + PostgreSQL verification + Docker build

**Files:**
- Modify: `.github/workflows/ci.yml` (add Postgres service-container job)
- Test: run suite on SQLite (local) + PostgreSQL (CI service)

**Interfaces:**
- Produces: CI job proving scheduler claim atomicity on PostgreSQL; Docker build smoke.

- [ ] **Step 1:** Add Postgres CI job (uses `postgres:16` service, `DATABASE_URL` env).
- [ ] **Step 2:** Run suite locally on SQLite; verify lock behavior differs but results identical.
- [ ] **Step 3:** Build Docker image (`docker build`).
- [ ] **Step 4:** Commit CI workflow; push; verify remote CI (test + docker).

---

### Task 18: Documentation sync

**Files:**
- Modify: `PROJECT.md` (current milestone → M5, known issues updated)
- Modify: `docs/roadmap.md` (M5 → broker coverage & workflow readiness; M6/M7 shift)
- Modify: `CHANGELOG.md` (M5 unreleased section)
- Modify: `docs/superpowers/plans/2026-12-27-m5-workflow-implementation.md` (mark complete as tasks finish)

- [ ] **Step 1–4:** Update each doc; commit final.

---

## Self-review against the spec

1. **Spec coverage:** Every spec section (§3–§15) maps to tasks: submission adapters (1–3, 7), scheduler (4–5, 7), discovery (6–10), lifecycle (7), email (8, 11), monitoring (9, 12–13), registry/research (10, 15), website (14), security (16), CI/docs (17–18). No gaps.
2. **Step scan:** Each step is one actionable unit (test / run / implement / run / commit). No TBD lines.
3. **Type consistency:** Interfaces use exact names from spec (`SubmissionAttempt`, `ScheduledJob`, `dedupe_key`, `recheck_unsupported`, `ErrorClass`, `DisclosurePlan`, `SubmissionResult`, `identifier_value_encrypted`, `InboundMessage`, `ImapClient`, `FakeImap`).
4. **Review Focus:** all 9 rows have owning tasks with pinned tests.
5. **Proportion:** plan ~18 tasks for a 15-section spec — proportionate; no transcript bodies.

**Plan complete.** The user has already supplied the execution method ("Write the plan and start Phase B"). Proceeding to implementation, Task 1 first, committing after each task, then pushing and verifying remote CI at the end.

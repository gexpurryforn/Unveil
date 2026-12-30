# M9 — Whole-System Security & Production Readiness: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native execution — operator pre-authorized the full milestone through merge and opted out of intermediate approvals; M7 precedent) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Harden the integrated Unveil application (M1–M7 merged at `a990dc2`), verify it in a production-like configuration, and publish an honest production-readiness assessment — merged to `main`, no tag, no deploy.

**Architecture:** Fix-first pipeline: security fixes land as TDD commits grouped by subsystem; production configuration + CI-based PostgreSQL verification close the deployment gap; a fresh-context adversarial review gates the merge; documentation reconciles last. No architectural rewrites (design doc §4 approach C, §6 rulings R1–R3).

**Tech Stack:** Django 5.2.20, Python 3.11, SQLite (dev) / PostgreSQL 16 (prod + CI verification), `cryptography` (AES-GCM/HMAC), Docker Compose, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-30-m9-security-readiness-design.md` (includes builder-check rulings R1–R3 and the severity rubric). Findings ledger: `.superpowers/sdd/2026-12-30-m9-security-readiness/findings.md` (gitignored working file; permanent records go to the threat model, readiness doc, and this plan's ledger notes).

## Global Constraints

- New runtime dependency allowed: **gunicorn only** (R2 justification: Django runserver is not production-grade; image runs it as root). No Redis, Celery, managed services, or other new deps.
- Synthetic identities, local databases, fake providers only. No live broker submissions, no real mailboxes, no OAuth consent, no third-party intrusive testing.
- Never weaken existing tests; adapt only where behavior intentionally changes, and say so in the commit.
- Frozen M4e UI: no design-system changes. The `scan_detail.html` fix (A-5) converts an inline JS handler to a real anchor link — same visual, no new design.
- Test command (PowerShell): `cd D:\Unveil; $env:UNVEIL_ENV='dev'; .\.venv\Scripts\python manage.py test core.tests.<module>`. Full suite: `manage.py test` (583 tests at baseline).
- Every task ends green on its module tests + a commit. Migration chain currently ends at `0024`; new migrations continue numbering.
- Honesty labels (design §7): "implemented + synthetically tested" / "reviewed only" / "unverified — blocker: X". Clean scans prove absence of *known* issues only. Internal review ≠ independent audit.
- Branch: `m9-security-readiness` (created from `a990dc2`). Merge at the end with `--no-ff`; no tag; no deploy.

## Review Focus

The five input classes/failure modes most likely to bite, each pinned to a task test:

1. **Password change must not log out the CURRENT session** (only others) — user-visible breakage if `update_session_auth_hash` is missed. → Task 1 test `test_password_change_keeps_current_session`.
2. **Data migration on existing rows** — discovery hash recompute must survive rows with no findings, missing owners, and re-runs without crashing. → Task 2 `MigrationExecutor` test.
3. **Disclosure content must not change silently** — the derived plan must render the same letter as the hard-coded plan for existing flows (existing letter tests pin this). → Task 4 relies on unchanged `test_letters.py`/`test_submissions_email.py` results.
4. **Deadline-reminder wiring must not spam mail or break tick tests** — daily dedupe key + handler's once-per-day audit dedupe; existing `test_tick_command.py` adapted, never weakened. → Task 6 tests.
5. **CI/compose changes must not break existing jobs or the self-host quickstart** — permissions/pip-audit/postgres jobs added alongside; docker job still builds the hardened image; README quickstart stays valid. → Task 7/8 verification steps.

---

### Task 1: Session hardening — invalidation on password change, reset, deletion (A-1, V-8)

**Files:**
- Create: `core/session_security.py` (helper + `user_logged_in` receiver)
- Modify: `core/apps.py` (import the receiver module in `ready()`), `core/auth_views.py` (`RateLimitedPasswordChangeView`, `RateLimitedPasswordResetConfirmView`), `core/views.py` (`delete_account`), `unveil/settings.py` (no change expected — verify `SESSION_ENGINE` default db)
- Test: `core/tests/test_session_security.py` (new)

**Interfaces:**
- Produces: `core.session_security.invalidate_other_user_sessions(user, *, keep_session_key: str | None = None) -> int` — deletes other `django_session` rows whose data carries the user's stamped id; returns rows deleted. `core.session_security.stamp_session_user(request, user)` — sets `request.session["unveil_uid"] = str(user.pk)`; wired as a `user_logged_in` receiver.
- Storage contract (pinned): value stored as **string** pk; lookup uses `Session.objects.filter(session_data__contains=f'"unveil_uid": "{user.pk}"')` — quoted form prevents prefix false-matches (`"5"` vs `"55"`). DB (JSON) session backend is the only backend in use (verify settings).

- [ ] **Step 1: Write failing tests** in `core/tests/test_session_security.py`:
  - `test_login_stamps_unveil_uid` — after `client.login(...)`, `client.session["unveil_uid"] == str(user.pk)`.
  - `test_password_change_keeps_current_session` — two logged-in clients A and B (same user); change password in A → A's next request still 200/authenticated; B's next authenticated request redirects to login.
  - `test_password_reset_confirm_kills_other_sessions` — start reset in A's flow, complete confirm; other client B logged out.
  - `test_account_deletion_kills_all_sessions` — clients A and B; `delete_account` in A (with password) → both logged out (B gets login redirect); user gone.
  - `test_preexisting_unstamped_sessions_not_invalidated` — a session row without `unveil_uid` survives invalidation (bounded legacy gap; documents the limit).
- [ ] **Step 2: Run** `manage.py test core.tests.test_session_security` → FAIL (module/attribute errors).
- [ ] **Step 3: Implement** `core/session_security.py` (receiver + helper per Interfaces; use `django.contrib.sessions.models.Session`; exclude `keep_session_key`). Wire in `core/apps.py` `ready()` (`import core.session_security  # noqa: F401`). In `RateLimitedPasswordChangeView.form_valid`: after `super().form_valid`, call `update_session_auth_hash(request, form.user)` (keeps current session valid — Django's documented pattern) then `invalidate_other_user_sessions(form.user, keep_session_key=request.session.session_key)`. In `RateLimitedPasswordResetConfirmView.form_valid`: after super (stock flushes current session), invalidate other sessions for the confirmed user. In `delete_account`: invalidate ALL sessions for the user (`keep_session_key=None`) before `logout(request)`/`user.delete()`.
- [ ] **Step 4: Run** module tests → PASS; then full suite (auth view tests must stay green).
- [ ] **Step 5: Commit** `fix(m9): invalidate other sessions on password change, reset confirm, and account deletion`

Ledger (this task): A-2 (14-day session age), A-3 (admin exposure), A-4 (SSL redirect/proxy) → decided/ledgered in Task 8/10; A-7 corrected (logs gitignored); A-8 (no signup email verification) → threat-model line in Task 10.

---

### Task 2: Vault disclosure fixes — identifier plaintext, unsalted hash, error redaction (V-1, V-2, V-3)

**Files:**
- Create: `core/migrations/0025_*.py` (schema: remove `DiscoveryFinding.identifier_matched`; data: recompute scan hashes)
- Modify: `core/models.py` (drop `identifier_matched` field; fix `identifier_value_hash` docstring — no longer claims "salted" falsely, now says HMAC-keyed), `core/discovery/engine.py` (`identifier_hash` → HMAC; write sites stop setting `identifier_matched`; `adapter_results` message redaction at engine.py:140-144), `core/discovery/adapters/breach.py` (:62), `core/discovery/adapters/broker.py` (:54), `core/views.py` (scan JSON/detail reads use the scan's decrypted identifier), `core/jobs.py` (:94, :137, :771 → `_redacted_error`), relevant templates
- Test: `core/tests/test_discovery_identifier_encryption.py` (extend), `core/tests/test_discovery_engine.py`, `core/tests/test_jobs.py` (new redaction tests)

**Interfaces:**
- Produces: `core.crypto.identifier_hash(value: str) -> str` — HMAC-SHA256 over the normalized value, keyed by HKDF-SHA256 derived from `UNVEIL_MASTER_KEY` with `info=b"unveil-discovery-hash-v1"`, hex digest. Deterministic per key (preserves dedup); NOT equal to unsalted SHA-256.
- Contract: `DiscoveryFinding.identifier_matched` is REMOVED — it always duplicated the scan's identifier (engine.py:170, breach.py:62, broker.py:54 all copy `identifier_value`); readers use `scan.identifier_value` (encrypted, owner-AAD, existing getter). Data migration recomputes each scan's hash from its findings' plaintext values BEFORE dropping the column; scans with no findings keep their old hash (unrecoverable — labeled).

- [ ] **Step 1: Write failing tests**:
  - `test_identifier_hash_is_keyed_hmac` — same input → same output; different inputs differ; output ≠ `hashlib.sha256(normalized).hexdigest()`.
  - `test_scan_stores_no_plaintext_identifier` — after `DiscoveryEngine.run` with a synthetic identifier: `DiscoveryFinding._meta.get_field` raises `FieldDoesNotExist` for `identifier_matched` (column gone); no `RateLimitEntry`/`AuditEvent`/`ScheduledJob.last_error`/`InboundMessage.snippet` contains the identifier (reuse the leak-marker pattern from `test_mailbox_security.py:237-276`).
  - `test_migration_0025_recomputes_hashes` — `MigrationExecutor` pattern: migrate to `0024`, insert a scan (unsalted hash) + finding (plaintext `identifier_matched`), migrate to `0025`, assert scan hash == `identifier_hash(value)` and column dropped; run again → no error (idempotent re-run is a no-op by migration semantics); a scan with no findings keeps its hash.
  - `test_job_last_error_redacted` — handler raising an exception whose `str()` carries a marker → `job.last_error` contains no marker (exception class name only), via the three handlers (discovery_run, submission_send, discovery_recheck paths).
  - `test_adapter_results_redacted` — adapter raising a marker-bearing exception → `scan.adapter_results[i]["message"]` has no marker.
- [ ] **Step 2: Run** the new/extended modules → FAIL.
- [ ] **Step 3: Implement** per Interfaces. Migration: data step first (iterate scans, read plaintext from findings where the column still exists, recompute, save), then `RemoveField`. Update views/templates to read `scan.identifier_value` (existing owner-AAD getter). Redaction: route the three `str(exc)[:200]` sites and engine's adapter message through `_redacted_error`-style class-name-only text.
- [ ] **Step 4: Run** `manage.py test core.tests.test_discovery_identifier_encryption core.tests.test_discovery_engine core.tests.test_jobs` → PASS; full suite → PASS (dedup tests must stay green — same-key dedup preserved by determinism).
- [ ] **Step 5: Verify battery**: `manage.py check`, `makemigrations --check --dry-run` (no changes), `import_seed` ×2.
- [ ] **Step 6: Commit** `fix(m9): encrypt-free finding identifiers, keyed discovery hashes, redacted job errors`

Ledger: V-5 (profile label plaintext), V-6/B-7 (snippet PII beyond email/phone), V-7 (mailbox email/host plaintext; rate-limit user-id keys; key re-read perf), V-9 (key rotation deferred by R1) → Task 10 docs.

---

### Task 3: Account-deletion completeness — orphaned inbound messages (V-4)

**Files:**
- Modify: `core/views.py` (`delete_account`, :154-164)
- Test: `core/tests/test_views.py` (deletion tests) or `core/tests/test_inbound_responses.py` — wherever the existing deletion tests live (check first)

**Interfaces:**
- Consumes: nothing new.
- Produces: deletion contract — after `delete_account`, zero `InboundMessage` rows reference the user's connections or requests (they are deleted BEFORE `user.delete()` because SET_NULL FKs would otherwise orphan them mid-cascade).

- [ ] **Step 1: Write failing test** — user with a mailbox connection + linked `InboundMessage` (via connection) and a removal request + message (via request); call the delete view with password; assert `InboundMessage.objects.count() == 0` for both, connection and request gone, user gone, session flushed (Task 1 helper).
- [ ] **Step 2: Run** → FAIL (orphan rows survive).
- [ ] **Step 3: Implement** — in `delete_account`, before `logout`/`user.delete()`: `InboundMessage.objects.filter(Q(mailbox_connection__user=request.user) | Q(removal_request__profile__owner=request.user)).delete()`.
- [ ] **Step 4: Run** module tests → PASS; full suite.
- [ ] **Step 5: Commit** `fix(m9): delete user's inbound messages on account deletion (no orphaned snippets)`

---

### Task 4: Submissions & CLI fixes — disclosure plan stamping, privacy_email fallback, approval audit actor (S-1, S-2, S-3)

**Files:**
- Modify: `core/views.py` (`removal_request_authorize`, :542-566 — stamp `disclosure_fields` into the job payload), `core/jobs.py` (`submission_send_handler`, :129-132 — consume stamped plan, fallback to all-five for pre-fix queued jobs), `core/management/commands/send_removal.py` (`_email_recipient` :79 remove privacy_email fallback; `--approve-request` :88 actor stamping), `core/submissions/base.py` (:86-88 docstring clarification, S-13)
- Test: `core/tests/test_submissions_email.py`, `core/tests/test_send_removal.py`, `core/tests/test_jobs.py`

**Interfaces:**
- Produces: job payload key `disclosure_fields: list[str]` (field names only — no identity data; allowed keys = the existing `FIELD_LABELS` keys minus none: `legal_name, emails, phones, addresses, date_of_birth`; `aliases` stays excluded as today). Handler: `DisclosurePlan(fields=payload.get("disclosure_fields") or DEFAULT_DISCLOSURE_FIELDS)`.
- Contract: letter CONTENT unchanged for existing flows (all populated fields render, letters.py:35-48 renders only listed ∩ populated) — existing letter tests are the pin.

- [ ] **Step 1: Write failing tests**:
  - `test_authorize_stamps_disclosure_fields` — profile with legal_name + email only → enqueued job payload `disclosure_fields == ["legal_name", "emails"]`.
  - `test_handler_uses_stamped_plan` — stamped job sends a letter containing legal name/email but NOT a populated DOB marker absent from the plan (build profile with DOB, stamp without `date_of_birth`, assert letter has no DOB).
  - `test_handler_falls_back_without_stamp` — legacy payload (no key) → all five fields (existing behavior).
  - `test_send_removal_no_privacy_email_fallback` — broker with workflow-less recipient absent but `privacy_email` set → CLI reports the honest reason and sends nothing (no mail to privacy@ address).
  - `test_send_removal_approve_request_stamps_actor` — `--approve-request` → `approved_by` = request owner, audit actor set, stdout notes operator-CLI-on-behalf.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** per Interfaces. S-3 detail: pass the request's owner `User` as actor to `transition` (ownership check passes; `approved_by` stamped; audit emitted) + print "approving on behalf of <username> via operator CLI (per-operator CLI auth is a documented limitation)".
- [ ] **Step 4: Run** `manage.py test core.tests.test_submissions_email core.tests.test_send_removal core.tests.test_jobs core.tests.test_letters` → PASS (letter tests unchanged = content-preserving pin); full suite.
- [ ] **Step 5: Commit** `fix(m9): stamp disclosure plan at authorization, remove CLI privacy-email fallback, audit CLI approvals`

Ledger: S-9 (crash-window duplicate send — inherent, M6 ambiguous-never-retry documented), S-10 (synchronous scans — architecture change, follow-up), S-12 (CSP — inline CSS forces `unsafe-inline` style-src; nonce-based CSP = architectural change; follow-up), A-2/A-3/A-4 (→ Task 8/10), S-11/S-13 (doc fixes in this task), B-5/B-6/B-8/B-9/B-10 (Task 10 docs).

---

### Task 5: Mailbox hardening + hostile-input test fixtures (B-1, B-2, B-3, B-4)

**Files:**
- Modify: `core/mail/client.py` (`fetch_unseen` SIZE pre-check, :276-281), `core/jobs.py` (`_reschedule` existence re-check, :523), `core/mail/pipeline.py` (threading lookup owner-aware deterministic pick, :171-182), `core/tests/imap_test_server.py` (oversized-header + non-UTF8-header fixtures), `core/tests/oauth_test_server.py` (oversized-response fixture)
- Test: `core/tests/test_imap_client_sync.py`, `core/tests/test_mail_poll_handler.py`, `core/tests/test_mail_pipeline.py`, `core/tests/test_mail_oauth.py`

**Interfaces:**
- Produces: `_reschedule(job, connection)` completes the job (no successor) when the connection row is gone; pipeline threading resolution: candidates = `SubmissionAttempt.objects.filter(delivery_ref__in=refs[:10])`, owner-filtered via existing `_owner_ok`, deterministic pick (`order_by("-id").first()` semantics on the filtered set); `fetch_unseen` skips UIDs whose `RFC822.SIZE` exceeds `max_size_bytes` without downloading.

- [ ] **Step 1: Write failing tests**:
  - `test_fetch_unseen_skips_oversized_without_download` — fixture: one oversized message; server records that no RFC822 body was fetched for it.
  - `test_reschedule_no_successor_when_connection_gone` — patched client deletes the connection mid-sync; after handler: job DONE, zero PENDING successors.
  - `test_threading_owner_prefers_own_attempt` — two users' attempts share a `delivery_ref`; each owner's poll links their own (no silent cross-link failure).
  - `test_non_utf8_headers_do_not_crash_pipeline` — fixture header with invalid UTF-8 bytes → message processed (ambiguous/low), no exception, no stored raw bytes beyond existing bounds.
  - `test_oauth_oversized_response_fails_safely` — fixture >64 KiB token response → `OAuthError` (machine code), no hang, no partial token storage.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** per Interfaces. Fixture additions keep the existing recording API (server records fetched UIDs/commands).
- [ ] **Step 4: Run** `manage.py test core.tests.test_imap_client_sync core.tests.test_mail_poll_handler core.tests.test_mail_pipeline core.tests.test_mail_oauth core.tests.test_mailbox_security` → PASS; full suite.
- [ ] **Step 5: Commit** `fix(m9): mailbox hardening — legacy size pre-check, race-proof reschedule, owner-aware threading, hostile fixtures`

---

### Task 6: App-level fixes — deadline reminders wired, atomic fail_job, onclick, compare_digest, doc nits (S-6, S-8, A-5, A-6, S-11)

**Files:**
- Modify: `core/management/commands/tick.py` (daily `deadline_followup` system job each pass), `core/models.py` (`fail_job` F-expression increment, :740-755), `core/templates/core/scan_detail.html` (:47 onclick → anchor link), `core/mailbox_views.py` (:387 `hmac.compare_digest`), `core/discovery/adapters/breach.py` (:3-4 doc "6 characters" → 5), `unveil/settings.py` (:163 same doc nit)
- Test: `core/tests/test_tick_command.py` (adapt + extend), `core/tests/test_scheduler.py`, `core/tests/test_views.py` (scan detail), `core/tests/test_mailbox_oauth_views.py`

**Interfaces:**
- Produces: each `tick` pass ensures exactly one `deadline_followup` job per UTC date: `ScheduledJob.objects.create_dedupe(job_type="deadline_followup", payload={}, dedupe_key=f"deadline:{timezone.now():%Y%m%d}", run_at=timezone.now(), owner=None)`. Handler's existing once-per-day audit dedupe bounds mail (1 reminder per request per day); reminder volume ≤ active requests/day, content = state+deadline+link only (no identity data, verified in existing handler tests).
- `fail_job` semantics unchanged (status transitions, backoff, terminal classes) — only the attempt increment becomes `F("attempts") + 1` via a conditional `update()` on the job pk, then `refresh_from_db()`.

- [ ] **Step 1: Write failing tests**:
  - `test_tick_creates_daily_deadline_job` — `call_command("tick", "--once")` → exactly one PENDING `deadline_followup` job; second pass same day → still one (dedupe); `--once` on a mocked later date → new key (deterministic formatting).
  - `test_fail_job_concurrent_increments` — two `fail_job("transient")` calls on the same job instance → `attempts == 2` (F-expression), status PENDING, backoff set.
  - `test_scan_detail_broker_link_is_anchor` — scan detail HTML contains `href="...broker=..."` and no `onclick` attribute.
  - `test_oauth_state_compare_digest` — matching state still links (existing happy-path tests must stay green; add direct assertion that the view uses constant-time comparison via `mock.patch("hmac.compare_digest")` returning True/False paths).
- [ ] **Step 2: Run** → FAIL (new tests; adapt only assertions contradicted by intentional behavior change — e.g., existing tick tests that count jobs — and record each adaptation in the commit message; never delete a security assertion).
- [ ] **Step 3: Implement** per Interfaces. A-5: replace the `onclick` with an `<a>` reusing the element's existing classes (same visual target, no JS, no design change).
- [ ] **Step 4: Run** `manage.py test core.tests.test_tick_command core.tests.test_scheduler core.tests.test_views core.tests.test_mailbox_oauth_views core.tests.test_jobs` → PASS; full suite.
- [ ] **Step 5: Commit** `fix(m9): wire daily deadline reminders, atomic fail_job counter, anchor broker links, constant-time OAuth state compare`

Ledger: B-1 covered in Task 5; S-12 (CSP), A-2/A-3 (→ Task 8/10 docs).

---

### Task 7: Docker deployment hardening (S-4, ruling R2)

**Files:**
- Modify: `Dockerfile` (pinned base tag `python:3.11-slim-bookworm`, non-root `USER`, gunicorn CMD/entrypoint, HEALTHCHECK via `python -c "urllib.request.urlopen('http://127.0.0.1:8000/healthz')"`, entrypoint runs `migrate && import_seed && exec gunicorn`), `requirements.txt` (+ `gunicorn==<current>` with justification comment), `docker-compose.yml` (add `scheduler` service: same image, `command: python manage.py tick --interval 60`, `depends_on: web`; web keeps its command), `README.md` (self-host section: note scheduler service; quickstart unchanged), `.dockerignore` (verify unchanged sufficiency)
- Test: CI docker job (build smoke) — locally untestable (no Docker on dev host; labeled in readiness doc). Add `core/tests/test_settings.py`-style guard only if a settings knob is introduced (none expected).

**Interfaces:**
- Produces: gunicorn entrypoint `gunicorn unveil.wsgi:application --bind 0.0.0.0:8000 --workers ${UNVEIL_WEB_WORKERS:-2} --timeout 60 --access-logfile - --error-logfile -`; container runs as non-root (numeric uid, own writable `/tmp` only); compose topology: `web` + `scheduler` sharing the database volume — the multi-worker property M7 relies on (DB-backed rate limits, atomic job claims).

- [ ] **Step 1: Update requirements.txt** — add gunicorn (pin the version pip resolves; run `pip install gunicorn` then `pip freeze | Select-String gunicorn`; `pip check` clean; `pip-audit` clean after).
- [ ] **Step 2: Rewrite Dockerfile** per Interfaces (keep the existing whitelist COPY + `.dockerignore` hygiene; keep `UNVEIL_ENV` handling; migrate+seed at entrypoint as today — seed is idempotent, verified).
- [ ] **Step 3: Update docker-compose.yml** — scheduler service; no new ports for scheduler; shared env/volumes as web.
- [ ] **Step 4: Verify what's locally verifiable**: `python -m py_compile` n/a for Dockerfile; run full test suite (unchanged code paths must stay green); `pip check`; `pip-audit -r requirements.txt`. Local image build: **untestable — no Docker on dev host** (recorded; CI job exercises it in Task 8).
- [ ] **Step 5: Commit** `feat(m9): harden Docker deployment — gunicorn, non-root, pinned base, healthcheck, compose scheduler`

---

### Task 8: Production configuration + CI verification (S-5, S-7, §6/§7 items, R3)

**Files:**
- Modify: `unveil/settings.py` (prod SMTP defaults `EMAIL_USE_TLS="1"`/port 587 env-overridable, dev unchanged; `UNVEIL_TRUST_PROXY_SSL=1` → `SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO","https")` + `SECURE_SSL_REDIRECT=True`, documented opt-in), `.github/workflows/ci.yml` (`permissions: contents: read` at top; pip-audit step in the test job; new `postgres` job), `.env.example` (new vars: `UNVEIL_WEB_WORKERS`, `UNVEIL_TRUST_PROXY_SSL`, SMTP TLS note), `scripts/db_backup.py` (new: SQLite backup/restore via `sqlite3` Python API), `docs/` pointer in README or PROJECT (backup procedure)
- Test: `core/tests/test_settings.py` (extend), `core/tests/test_db_backup.py` (new)

**Interfaces:**
- CI `postgres` job (R3 = reading (a)): `services: postgres:16-alpine`; env `DATABASE_URL=postgres://unveil:unveil@localhost:5432/unveil`, `UNVEIL_ENV=dev` (tests) — steps: `migrate` (full chain 0001→0025 on empty PG), full test suite (runtime check: abort to documented subset if >10 min — the suite runs ~2.5 min in CI, full expected), plus a `check --deploy` smoke with prod env (`UNVEIL_ENV=prod`, generated keys, `UNVEIL_ALLOWED_HOSTS`, `UNVEIL_TRUST_PROXY_SSL=1`) asserting only the accepted warnings remain (W005/W021 documented; W008 closed by the proxy-SSL opt-in; W009 closed by a ≥50-char generated key). The suite on PG exercises `select_for_update` FOR UPDATE paths + concurrency tests against a real MVCC database — the M7 F1 verification on PostgreSQL.
- `scripts/db_backup.py`: `python scripts/db_backup.py backup [--db path] [--out path]` (SQLite online backup API) and `restore --in path [--db path]` (refuses unless target absent or `--force`); PG backup/restore = documented `pg_dump`/`pg_restore` commands (not scripted).

- [ ] **Step 1: Write failing tests** — `test_settings.py`: prod default `EMAIL_USE_TLS` True + port 587 (override settings env), dev unchanged; `UNVEIL_TRUST_PROXY_SSL=1` → header + redirect set; unset → both off. `test_db_backup.py`: backup a tmp DB with a row → restore into a fresh path → row present; refuse overwrite without `--force`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** settings + script per Interfaces. CI job YAML per Interfaces (pin action versions consistent with existing ci.yml; dependabot already covers).
- [ ] **Step 4: Local verification**: full suite; `check --deploy` with prod env + `UNVEIL_TRUST_PROXY_SSL=1` → only W005/W021 (record exact output); run `scripts/db_backup.py` backup+restore round-trip against a copy of `db.sqlite3` (not the real one) → green; `pip-audit` clean; `pip check` clean.
- [ ] **Step 5: Commit** `feat(m9): prod SMTP TLS defaults, proxy-SSL opt-in, CI postgres verification, pip-audit, backup script`
- [ ] **Step 6: Push branch + observe CI** (the postgres job runs for the first time here — if it fails, fix within this task; label honestly if the full-suite-on-PG runtime forces the documented subset).

Ledger: W005/W021 (HSTS subdomains/preload — single-host self-host app; follow-up if subdomains ever exist), health-check diagnostics beyond `/healthz` (documented: log-based monitoring; worker IDs in tick logs), logging config (no app-level sensitive logging by design; console default documented).

---

### Task 9: Fresh-context adversarial review + fix pass

**Files:** none pre-committed; findings land in `.superpowers/sdd/2026-12-30-m9-security-readiness/findings.md` (working) and fixes in code/tests.

- [ ] **Step 1:** Dispatch a fresh-context adversarial subagent (general) over the full M9 diff (`a990dc2..HEAD`) AND the integrated application, with the spec §4 test list: cross-user object access, authorization bypasses, hostile OAuth callbacks, forged mailbox threading headers, malicious MIME, token replay, concurrent authorization/submission, rate-limit races, malformed broker responses, scheduler retry/duplicate delivery, DB failures, deletion during active jobs, error/log leakage, hostile/missing configuration. Instruct: do not trust prior reviews; synthetic data only; report C/I/m with file:line.
- [ ] **Step 2:** Re-grade with the design §6 rubric; fix every Critical/Important RED→GREEN (each fix = test first); verify independently (targeted module + full suite).
- [ ] **Step 3:** Ledger remaining Minors honestly (impact, mitigation, follow-up) in this plan + readiness doc.
- [ ] **Step 4:** Full battery green; commit `fix(m9): adversarial-review fixes` (or record "no findings" if truly clean — never fabricate a fix).

---

### Task 10: Threat model, production-readiness assessment, documentation reconciliation

**Files:**
- Modify: `docs/security/threat-model.md` (M9 whole-system review section: seven surfaces, findings fixed, new rows — session invalidation, keyed discovery hashes, SMTP TLS default, Docker hardening, deadline reminders wired, BYO-IMAP outbound surface, legacy operator mailbox cross-owner note, no-signup-verification note; refresh stale `0.1.0a1` status header; ledger minors: CSP, snippet PII, crash-window duplicate, sync scans, key rotation, MFA, suspension, session age, admin exposure, HSTS breadth), `docs/production-readiness.md` (new — spec §8 structure exactly: implemented / tested / reviewed-only / unverified+blockers / architectural limitations / operator actions / blockers to public hosting / suitability verdict; the four explicit distinctions: synthetic vs live provider, synthetic vs real submissions, single-DB vs multi-host, internal review vs external audit), `PROJECT.md`, `CHANGELOG.md`, `README.md` (self-host + scheduler + backup pointer), `docs/roadmap.md`, `SECURITY.md` (if status wording changes), `docs/architecture.md` (deployment row: gunicorn/scheduler if warranted)
- [ ] **Step 1:** Verify every claim against code/tests (no "distributed" claims beyond single-DB honesty; no live-tested claims; clean-scan labels per §7).
- [ ] **Step 2:** Suitability verdict must be earned: private staging / limited beta / public production — argue from evidence (what CI verified on PG, what remains unverified: live OAuth/IMAP/broker, multi-host, real backups on PG, operator key custody).
- [ ] **Step 3:** Commit `docs(m9): whole-system threat model, production-readiness assessment, documentation reconciliation`.

---

### Task 11: Final battery, PR, CI, merge

- [ ] **Step 1:** Full battery on the branch: full test suite exit 0; `manage.py check`; `makemigrations --check --dry-run`; `import_seed` ×2 (second: creates 0); `pip check`; `pip-audit`; `git status` clean.
- [ ] **Step 2:** Push `m9-security-readiness`; open PR against `main` (body: summary, design doc link, findings fixed count, CI verification description, honest labels); **inspect the actual diff** (`git diff main...HEAD --stat` + skim).
- [ ] **Step 3:** Watch CI (test + docker + postgres + pip-audit); fix failures within this task; re-run until green.
- [ ] **Step 4:** Merge `--no-ff` with message `Merge branch 'm9-security-readiness' — M9 whole-system security and production readiness`; push `main`; verify `origin/main` == `main`, tree clean, no new tag, no deploy; delete branch local + remote.
- [ ] **Step 5:** Final report to operator: shipped fixes (C/I/m counts), verification evidence (CI PG run, deploy-check output, backup round-trip), ledgered minors, exact blockers remaining (live-provider verification, key custody, multi-host), suitability verdict.

## Self-review notes

- Spec coverage map: §1→recon (done, ledger), §2→findings ledger + Task 10 threat model, §3→Task 8 (pip-audit CI, permissions) + recon hygiene checks (done), §4→Task 9 (+ Task 5 fixtures), §5→Tasks 1–6 (fixes with tests), §6→Tasks 4, 6, 7, 8, §7→Task 8 (CI PG) + local backup round-trip, §8→Task 10, §9→Task 10, §10→Task 11.
- Type consistency: `invalidate_other_user_sessions(user, *, keep_session_key=None) -> int` used identically in Tasks 1/3; `identifier_hash(value) -> str` in Task 2; `disclosure_fields` payload key in Task 4; `_reschedule` contract in Task 5.
- Proportion: plan is ~1.5× the spec — acceptable for an 11-task security milestone; code bodies intentionally omitted (signatures + test names + assertions only).
- Execution: native (executing-plans) per operator opt-out + M7 precedent; ledger via the task-done script after each task (base = previous task's commit).
# M5 — Broker Coverage & Real-World Workflow Readiness: Architecture

Date: 2026-12-27 · Branch: `m5-workflow` (from `main` @ `6ba3fa3`) · Status: draft for builder review

## 1. Purpose

M5 turns Unveil from "a website with documented broker information" into an
operational backend where **discovery, scheduling, broker submission, email
communication, and removal verification work together through reliable,
auditable workflows**.

This document defines how the seven components interact: submission adapters,
the tick-loop scheduler, the discovery engine, the removal-request lifecycle,
email submission/classification, recurring monitoring, and the broker/jurisdiction
registry. It is the contract the implementation plan is built from.

## 2. Constraints (established, not negotiable)

- Django 5.2 monolith, single app `core`; no microservices, no Celery/Redis/queue
  (justification in §5: a conditional-UPDATE claim loop is sufficient and testable
  at self-host scale; a queue adds an infrastructure dependency without need).
- Python stdlib `smtplib`/`imaplib`/`email` for mail; no mandatory paid APIs.
- Persistent database-backed jobs; SQLite is the dev/test default, PostgreSQL the
  deployment target (`DATABASE_URL`).
- AES-GCM field encryption with user-bound AAD stays the only at-rest protection
  for identity payloads; jobs never carry payload data.
- Website visual design is frozen (unslop design system). Frontend changes only
  for genuinely new backend capability or functional defects (§11).
- Synthetic identities only; no live broker submissions; no real mailbox access;
  no invented broker procedures, deadlines, or legal rights.

## 3. Component overview

```
                ┌───────────────────────────── Django request ─────────────────────────────┐
                │  views (authorize, scan_create, finding_dismiss, …)                      │
                └──────┬──────────────────────────────┬────────────────────────────────────┘
                       │ enqueue (dedupe_key)         │ read models (owner-scoped)
                       ▼                              ▼
   ┌───────────────────────────────┐      ┌──────────────────────────────────────────────┐
   │  ScheduledJob (persistent)    │      │  Domain models                               │
   │  claim → run → done/backoff   │─────▶│  RemovalRequest (12-state lifecycle)         │
   │  core/scheduler.py + tick cmd │      │  DiscoveryScan / DiscoveryFinding            │
   └───────────────┬───────────────┘      │  Exposure, SubmissionAttempt, InboundMessage │
                   │ job handlers          │  Broker, BrokerFact, Jurisdiction, AuditEvent│
                   ▼                       └──────────────────────────────────────────────┘
   ┌───────────────────────────────┐
   │  Handlers (idempotent):       │        ┌────────────────────────────────────────────┐
   │  discovery_run / recheck      │───────▶│  DiscoveryEngine (ThreadPool adapters)     │
   │  submission_send ─────────────│───────▶│  submissions/ adapters (email, api, manual)│
   │  email_poll ──────────────────│───────▶│  mail/ IMAP fetch → classify → transition  │
   │  deadline_followup            │───────▶│  lifecycle.transition + audit              │
   │  verification_check           │───────▶│  evidence-backed re-check / re-listing     │
   └───────────────────────────────┘        └────────────────────────────────────────────┘
```

Data ownership rules:

- `ScheduledJob` owns scheduling state only; payload is **IDs and enum keys,
  never identity data or free text**.
- Domain objects remain owned by their existing models; handlers reload objects
  and re-check authorization at execution time — a queued job is a *suggestion*,
  never an authorization.
- `SubmissionAttempt` owns per-send evidence (delivery refs, error classes,
  redacted evidence); `RemovalRequest.evidence` keeps its existing role for
  verification evidence.
- `InboundMessage` owns classification metadata for received mail; raw bodies
  are processed in memory and discarded (§8).
- `AuditEvent` remains the append-only redacted trail for every state change.

## 4. Submission adapter system (`core/submissions/`)

### 4.1 Interface

```python
# core/submissions/base.py
class ErrorClass(str, Enum):
    TRANSIENT = "transient"          # network/5xx — safe to retry with backoff
    PERMANENT = "permanent"          # rejected address/endpoint — do not retry
    NEEDS_USER = "needs_user"        # identity verification, missing info
    AMBIGUOUS = "ambiguous"          # outcome unknown — NEVER auto-retried
    NOT_IMPLEMENTED = "not_implemented"

@dataclass
class DisclosurePlan:
    fields: list[str]               # identity keys explicitly approved for this send
    letter: str                     # pre-rendered body from core.letters

@dataclass
class SubmissionResult:
    ok: bool
    error_class: ErrorClass | None
    delivery_ref: str | None        # SMTP Message-ID, API receipt id, etc.
    evidence: dict                  # redacted, audit-safe
    retryable: bool

class SubmissionAdapter(ABC):
    channel: str                    # "email" | "web_form" | "api" | "manual"
    implemented: bool               # capability honesty — see §4.3

    def validate(self, req, plan) -> list[str]: ...   # pre-flight errors
    def submit(self, req, plan, *, approval) -> SubmissionResult: ...
```

`core/submissions/registry.py` maps `channel → adapter`. Brokers may document
any channel; a channel without an implemented adapter degrades to the manual
workflow — **never to a claim of automation**.

### 4.2 Adapters shipped in M5

| Channel | Adapter | Behavior |
|---|---|---|
| `email` | `EmailSubmissionAdapter` | Refactors the existing `send_removal` path: validates state + disclosure, sends via Django SMTP, sets/records Message-ID, returns `delivery_ref`. Existing command becomes a thin CLI over the same code path (keeps its 7 tests green). |
| `api` | `HttpApiAdapter` | Generic documented-API POST: JSON body of approved disclosure fields, `Idempotency-Key` header derived from `(request id, attempt seq)`, timeout, response → `delivery_ref` or classified error. Fully implemented and stub-tested; **no broker record may list `api` as a channel until a real documented endpoint is sourced** (basis=`tested` requires live test, out of scope without authorization). |
| `manual` | `ManualAdapter` | Human-in-loop: `submission_send` prepares the disclosure package, creates a `SubmissionAttempt` in an unconfirmed state, and renders the package + instructions (the single allowed `removal_request_detail` block). The user submits through the broker's external site, then explicitly confirms in Unveil. Only on confirmation does the attempt move to confirmed and `APPROVED → SENT`, starting the response deadline from the confirmation timestamp. A rendered package never counts as a submission. |
| `web_form` | — (no adapter) | Documented channels of this type route to `ManualAdapter` with the broker's `opt_out_url` as the procedure. Interface reserved for future authorized browser automation. |

**Browser automation decision:** Playwright is *not* justified in M5 — it adds a
large binary dependency, collides with CAPTCHA/ToS, and identity-document forms
require per-broker review. The adapter interface is designed so an authorized
automation adapter can be added later without touching callers.

### 4.3 Approval, idempotency, retries, evidence

- **Approval at execution time.** Every `submit()` re-checks inside its own
  transaction: `state == APPROVED`, `approved_at`/`approved_by` set, broker still
  has this channel, disclosure ⊆ approved plan. The authorize view enqueues a
  `submission_send` job but leaves the request in `APPROVED` — it never
  automatically sends. Sending happens via `tick` (scheduled) or via
  `send_removal --confirm` (operator-triggered; CLI contract unchanged).
  The job payload may be stale; the re-check is not.
- **Idempotency.** A submission job's `dedupe_key = "submit:<request_id>:<approved_at_ts>"`
  prevents duplicate enqueue. The handler creates a `SubmissionAttempt` with
  `idempotency_key = "<request_id>:<seq>"` (unique) *before* network I/O; a
  completed attempt with the same key short-circuits. `AMBIGUOUS` outcomes are
  recorded and **never auto-retried** — surfacing a possible duplicate send to
  the user beats silently double-submitting their identity.
- **Retry policy.** `TRANSIENT` → requeue with exponential backoff (§5) up to
  `max_attempts`; `PERMANENT`/`NEEDS_USER`/`AMBIGUOUS`/`NOT_IMPLEMENTED` →
  terminal, state unchanged (except `NEEDS_USER`-class broker replies arriving
  via email, which transition via §8), user-visible on the request detail page.
- **Send budgets.** Per-user daily submission cap (default 20, env-overridable)
  enforced at execution time; tick batch caps (§5) bound global throughput.
- **Evidence & audit.** Each attempt → `SubmissionAttempt` row (redacted
  evidence) + `AuditEvent` (`submission.attempt`) with job id and approver id.
  Never log identity values; reuse `core/audit.py` redaction.

## 5. Persistent tick-loop scheduler (`core/scheduler.py`, `core/jobs.py`)

### 5.1 Model

```python
class ScheduledJob(models.Model):
    job_type    = CharField(choices=JOB_TYPES)   # discovery_run, discovery_recheck,
                                                 # submission_send, email_poll,
                                                 # deadline_followup, verification_check
    payload     = JSONField(default=dict)        # IDs / enum keys ONLY
    dedupe_key  = CharField(unique=True, max_length=200)   # enqueue idempotency
    owner       = FK(User, null=True, CASCADE)   # NULL = system job; drives cleanup
    run_at      = DateTimeField()                # earliest execution
    expires_at  = DateTimeField(null=True)       # skip after this
    status      = CharField(choices=pending|running|done|failed|expired|cancelled)
    attempts    = PositiveIntegerField(default=0)
    max_attempts= PositiveIntegerField(default=5)
    locked_at   = DateTimeField(null=True)       # lease start; stale-recovery anchor
    locked_by   = CharField(max_length=64)       # hostname:pid:uuid
    last_error  = CharField(max_length=500)      # redacted
    created_at / updated_at / finished_at
    indexes: (status, run_at), (job_type, status)
```

### 5.2 Claim algorithm (atomic, portable)

```python
# 1. candidates (no lock needed — claim is the filter)
ids = Job.objects.filter(status=PENDING, run_at__lte=now,
                          expires_at__lt=now|isnull=True).order_by("run_at")[:batch]
# 2. atomic claim: single conditional UPDATE, affected-row count = ownership
n = Job.objects.filter(id__in=ids, status=PENDING,
                       locked_at__isnull=True | locked_at__lt=now-LEASE).update(
    status=RUNNING, locked_at=now, locked_by=worker, attempts=F("attempts") + 1)
# only jobs with n==1 on a given row are executed by this worker
```

- **PostgreSQL:** the UPDATE takes row locks; concurrent tickers serialize per
  row; exactly one claimer sees `n=1`.
- **SQLite:** the single-writer lock serializes the whole UPDATE (WAL mode
  allows concurrent readers); correctness identical, throughput lower — fine
  for dev and single-box self-hosting.
- `select_for_update` is deliberately **not** used (SQLite ignores it; the
  conditional UPDATE is the portable primitive). This is the documented
  DB-specific locking behavior; both are exercised by the test suite
  (PostgreSQL via a CI service-container job, §13).

### 5.3 Lifecycle rules

- **Lease & stale recovery:** `LEASE = 15 min`. A `running` job whose
  `locked_at` is older than the lease is reclaimable (crashed worker).
  Reclaim increments `attempts` (bounded by `max_attempts`).
- **Backoff:** failure → `status=pending`, `run_at = now + min(2^attempts × 10s, 1h)`.
  Exhausted → `status=failed`, `last_error` redacted, `AuditEvent(job.failed)`.
- **Expiration:** due but past `expires_at` → `expired` (e.g. a re-check whose
  scan was cancelled; a submission whose request left `APPROVED` long ago).
- **Idempotency:** enqueue = `get_or_create(dedupe_key=…)`; handlers are
  individually idempotent (each short-circuits if its work already happened).
  Repeated ticks are always safe.
- **Ownership & authz:** handlers resolve payload IDs, then re-check
  `owner`/`profile.owner` against the job owner when `owner` is set; system
  jobs (`owner=NULL`) may only act through domain-level guards (state machine,
  DB constraints), never by trusting payload.
- **Account deletion:** `ScheduledJob.owner` cascades with the user; the
  existing account-delete view additionally cancels `pending` jobs and lets
  in-flight ones finish against now-deleted rows → handler treats
  `DoesNotExist` as silent `cancelled`.
- **Limits:** enqueue rejects >25 pending jobs per owner; tick default batch
  = 25 jobs, `--max-jobs` cap; per-user execution quota per tick (prevents one
  user's backlog starving the loop).
- **Logging:** structured lines (`job_type, job_id, outcome, duration_ms,
  error_class`) with `core/audit.py` redaction; payloads never logged.

### 5.4 Command

`python manage.py tick [--once | --interval 5 --max-jobs 25] [--job-type T] [--worker-id X]`
Default `--once` (cron/systemd/Task Scheduler friendly). Safe to run
concurrently from multiple processes (claim algorithm). A `--list` mode prints
pending/running/failed counts for observability (no web UI — keeps the frozen
website untouched).

Docker Compose gains an optional `tick` service (same image, `tick --interval 5`).

`tick` is optional for manual operation but required for scheduled automation.
Ops documentation states this distinction clearly: `send_removal --confirm`
remains the operator "send now" path for email requests, while `tick` powers
scheduled reminders, re-checks, and polls.

## 6. Discovery engine (M5 changes)

- **Adapter failure visibility.** `_run_adapters` currently swallows exceptions.
  New: each adapter result is captured as `(adapter_name, ok, error_class,
  message_redacted, duration)`; persisted on the scan (`adapter_results`
  JSONField, redacted). Rules: all adapters failed → `status="failed"`;
  some failed → `status="completed"` + `partial=True`; none → `completed`.
  An incomplete scan is never presented as fully successful (§11 banner).
- **Persistent execution.** `scan_create` creates the scan (`status=pending`)
  and enqueues `discovery_run` (dedupe `discovery_run:<scan_id>`), then
  performs an **inline best-effort drain of that one job** (same claim
  primitive, time-budgeted) so dev and simple self-hosts stay responsive
  without a scheduler. If the budget expires the scan continues under `tick`.
  `scan_detail` renders `meta http-equiv="refresh" 2` while
  `pending|running` — no JS, no animation.
- **Finding deduplication.** Existing per-scan dedup stays. New cross-scan
  dedup: at persist time, findings sharing `(identifier_value_hash, source,
  match_value)` with an earlier scan get `first_seen_at` (from the earlier
  finding) and render as "previously seen"; genuinely new ones get
  `first_seen_at=now`. Requires an indexed lookup path via
  `DiscoveryScan.identifier_value_hash`.

- **Encrypted identifier storage.** `DiscoveryScan` gains
  `identifier_value_encrypted` (AES-GCM ciphertext, AAD bound to the owning
  user via the existing AES-GCM vault), populated when a scan is created, and
  decrypted only inside authorized discovery execution. Plaintext never
  reaches API responses, templates, logs, exceptions, or audit metadata.
  Pre-M5 hash-only scans carry no plaintext and return `recheck_unsupported`
  when rechecked. A new migration is added; historical scans can never be
  rechecked — this is an honest limitation, not a gap to hide.

- **Re-check scheduling.** On `completed`, enqueue `discovery_recheck` at
  `now + UNVEIL_RECHECK_DAYS` (default 30) with dedupe
  `recheck:<scan_id>`; the job creates a new scan linked via
  `DiscoveryScan.recheck_of` (FK self, null). Findings diff between
  predecessor/successor surfaces "new since last scan".

- **Confidence & provenance.** Unchanged tier model; `FindingDraft` gains
  required-field validation (source, evidence, source_url) so an adapter cannot
  emit an unsupported claim. The broker-registry adapter's substring heuristic
  is tightened to word-boundary matching (precision fix, same `sourced` tier,
  same "registry fact only" evidence text).
- **HIBP adapter untouched** — k-anonymity guarantees preserved and
  re-asserted by existing tests.
- `Exposure.last_checked_at` (never written today) is written whenever an
  exposure participates in a completed scan — feeds monitoring (§9).

## 7. Removal-request lifecycle integration

The 12-state machine, transitions, deadline computation, single-active-effort
constraint, and `VERIFIED_REMOVED`-requires-evidence gate are **unchanged**.
M5 adds:

- **Machine transitions** (from `email_poll`, `deadline_followup`,
  `verification_check`) call `transition(..., actor=None)` — the sanctioned
  internal path — and put `job_id` + `trigger` in the audit metadata. The
  threat-model note "future views MUST pass actor" continues to apply to
  *views* (the existing authorize view passes the user).
- **New effect mapping (email §8):** auto-ack → `ACKNOWLEDGED`; rejection →
  `DENIED`; info/verification needed → `NEEDS_USER`; broker removal claim →
  `BROKER_CLAIMS_REMOVED`. **Nothing from email can reach `VERIFIED_REMOVED`**
  — that transition keeps requiring `verified=True` + evidence ref, produced
  only by the verification path (§9).
- **Delivery failure** (hard bounce): recorded on the attempt + audit; state
  moves `SENT → NEEDS_USER` only when the DSN is unambiguous (dead address),
  otherwise no transition (ambiguous).
- `next_action_at` semantics unchanged; `deadline_followup` (§9) keeps it fresh.

## 8. Email submission & response classification (`core/mail/`)

### 8.1 Outbound reference matching

Each `RemovalRequest` gets a random `reply_token` (8 chars, unique, generated
on first submission). The subject carries `[UVR-<token>]`; sent `Message-ID`
is stored on the `SubmissionAttempt.delivery_ref`. Inbound matching order:
`In-Reply-To`/`References` → token in subject/body → none (quarantined as
unlinked, visible in `--list` output only).

### 8.2 Inbound pipeline (untrusted by construction)

```
poll (imaplib, UID-based, seen-flag, size cap 256KB, max 50 msgs/poll)
  → parse (stdlib email; malformed → AMBIGUOUS, hash only)
  → classify (pure function, rule-based, no network, no DB)
  → link (reply_token / Message-ID → RemovalRequest, owner-scoped)
  → record (InboundMessage: classification + redacted snippet ≤500 chars)
  → act (lifecycle transition where §7 permits, audit event, user notice)
```

Classes: `delivery_failure | auto_ack | identity_verification_required |
info_requested | processing | rejected | removal_confirmed | ambiguous`.

- **Rules are header/body-pattern based** (DSN status codes, `Auto-Submitted`,
  `Precedence: bulk`, Subject/lead-in patterns), each returning
  `confidence ∈ {high, low}`; `low` ⇒ recorded but **no automatic transition**
  (surfaces to the user as "needs review").
- **No raw body is stored.** Processing is in-memory; the stored snippet runs
  through `core/audit.py` redaction. Attachments are ignored (count only).
  HTML parts are not rendered; only `text/plain` (or the text fallback) is
  considered. Header values are sanitized before logging (no CR/LF injection).
- **`removal_confirmed` ⇒ `BROKER_CLAIMS_REMOVED` only.** The docstring, the
  audit metadata (`"broker_claim": true`), and a test all pin this: an email
  can never silently establish independent verification.
- **IMAP config:** `UNVEIL_IMAP_HOST/PORT/SSL/USER/PASSWORD` env; absent →
  `poll` no-ops with a single warning (same pattern as SMTP reset mail).
  Command `poll_mailbox` for manual runs; `email_poll` job for scheduled runs.
  **Live mailbox access is out of scope** (credentials = owner-only blocker).

### 8.3 Synthetic mailbox testing

An `ImapClient` interface with a `FakeImap` fixture fed by handcrafted RFC822
strings covers all 8 classes, threading vs token matching, malformed MIME,
oversized messages, and hostile headers (CR/LF, spoofed From). Real-server
smoke test deferred until owner provides a dedicated test mailbox.

## 9. Recurring monitoring & verification

All driven by scheduler job types (§5), all idempotent:

- **`deadline_followup`** (daily): for `ACTIVE_STATES` requests, refresh
  `next_action_at`, emit at most one `request.overdue` audit per request per
  day (dedupe_key `overdue:<request_id>:<date>`), and send a minimal
  notification mail (state + deadline + link only — no identity fields, no
  payload). **Never silently resend broker requests through scheduled jobs.**
  Broker re-removal requires fresh user approval and a new `submission_send`
  job. Overdue computation reuses `lifecycle.is_overdue` (sourced deadlines
  only; null deadline ⇒ never overdue, as today).
- **`verification_check`** (per `VERIFIED_REMOVED` request, cadence
  `UNVEIL_VERIFY_DAYS` default 90): re-runs discovery adapters **that can
  detect presence without disclosing identity** (currently: registry-mention
  and HIBP-class sources; no third-party "search yourself" form submissions —
  those would expose the profile, which §10 forbids). Outcomes: not found →
  record "re-check clean" evidence, bump `Exposure.last_checked_at`; found →
  `VERIFIED_REMOVED → REAPPEARED` with evidence (re-listing). Where no
  privacy-preserving source can check a broker, the job records
  `recheck_unsupported` and the request detail says so — an honest gap, not a
  false "still removed" claim.
- **`relist` within reappearing:** `REAPPEARED → APPROVED` re-approval reuses
  the existing transition and single-active-effort guard; the follow-up
  submission is a new `SubmissionAttempt` (new dedupe key), never a silent
  resend.
- **Status vocabulary unchanged:** submitted → acknowledged → processing →
  rejected / broker-claimed / independently verified / re-listed. Dashboards
  and templates keep their "broker's word ≠ verified" copy.

## 10. Broker registry & jurisdiction data

- **Coverage target:** 15–30 rigorously sourced real brokers across the 11
  target jurisdictions (target, not quota). Research runs in **parallel
  background agents** during Phases B/D (§12), writing records in the existing
  `import_brokers` payload shape (facts with basis tiers, `source_url` +
  `source_license` required on create, `checked_at` dates) into
  `data/brokers.researched-global.json` (one file, imported by `import_seed`).
  Output review gate: no record without primary-source URLs; no inferred
  channels; `basis` never above evidence actually seen; last-review dates real.
- **Fictional record isolation:** `data/brokers.example.json` (3 fictional,
  currently imported by `import_seed` into the directory) moves to
  `core/tests/fixtures/`; `import_seed` stops importing it; tests that load it
  by path are repointed. The public directory then contains only researched
  records. CI's seed idempotency smoke keeps running on the remaining files.
- **Jurisdiction research** (parallel): NZ holiday-table gaps, JP APPI
  "without delay", India DPDP commencement dates, Bangladesh status, US state
  export formats — recorded in `docs/research/m5-*.md` with provision, URL,
  date checked, confidence, limitations. Schema changes to `Jurisdiction` only
  if a primary source justifies one; deadlines otherwise stay honestly null.
- **Known data bug fixed:** `cpparegistry.py`/`stateregistry.py` emit
  `removal_channels` but `registry.BROKER_FIELDS` only copies
  `submission_channels` (M3 rename) — the key is a silent no-op; aligned.
- **Freshness:** `next_review_at`/`review_status` unchanged; research updates
  `last_verified_at` and `checked_at` honestly.

## 11. Website touchpoints (functional only, design frozen)

1. **`scan_detail`**: meta-refresh while `pending|running`; partial-run banner
   ("3 of 4 sources completed — 1 failed") from `adapter_results`.
2. **`broker_detail`**: per-channel capability line distinguishing
   "automated by Unveil" (implemented adapter) from "documented — manual
   workflow" (no adapter). Pure data-driven text using existing list/badge
   classes.
3. **`removal_request_detail`**: submission attempt history (timestamp,
   channel, outcome class, delivery ref, retry state) — new backend data the
   user must be able to see.

No other templates change. All new UI uses existing design-system classes only.

## 12. Execution phases (from the approved brief)

- **A** Architecture (this doc) → builder review → resolution → implementation plan.
- **B** Submission adapters + scheduler + integration/failure tests.
- **C** Parallel broker/jurisdiction research agents; discovery execution &
  re-check improvements; fictional-record isolation.
- **D** Synthetic IMAP classification; monitoring & verification jobs.
- **E** Adversarial security review with regression tests; full suite; system
  + migration checks; SQLite & PostgreSQL test runs; Docker build; docs; push + CI.

Research agents are launched as soon as Phase B's record shape is stable and
run concurrently with coding; their output is validated by import + review
gates before merging.

## 13. Security architecture (from the beginning)

| Risk | Mechanism |
|---|---|
| Duplicate send | dedupe_key enqueue + unique `SubmissionAttempt.idempotency_key` + pre-I/O attempt row + DB single-active-effort constraint; AMBIGUOUS never auto-retried |
| Stale/malicious job payload | execution-time re-checks (state, approval stamps, channel, disclosure, ownership); payload holds IDs only |
| Approval bypass | `approved_at`/`approved_by` required by adapter `validate()` and re-checked in `submit()`; authorize view remains the only DRAFT→APPROVED path |
| Over-send | per-user daily send cap + tick batch/per-user quotas |
| Identity leakage in logs/errors | `core/audit.py` redaction on job errors, attempt evidence, classification snippets; payloads never logged |
| Email as attack surface | size caps, no raw storage, no HTML rendering, attachment ignore, header sanitization, malformed → AMBIGUOUS, owner-scoped linking, no transition on low confidence |
| Privilege via jobs | owner FK + cascade on account deletion; handler `DoesNotExist` ⇒ cancel; system jobs guarded by domain constraints |
| Encryption/key handling | unchanged AES-GCM/AAD; job payloads and `InboundMessage` carry no encrypted material either |
| Auditability | every attempt/transition/job-failure emits a redacted `AuditEvent` |
| Retry safety | error classification with AMBIGUOUS terminal; backoff bounded; idempotency keys |

Post-milestone adversarial review (Phase E) re-tests all of the above with
regression tests; unresolved risks go honestly into the threat model.

## 14. Testing & verification strategy

- TDD per component: scheduler (claim atomicity under concurrency, backoff,
  expiry, stale reclaim, dedupe, quotas, cascade), adapters (execution-time
  approval re-check, idempotent replay, ambiguous-not-retried, send cap,
  redaction), discovery (partial/failed scans, cross-scan dedup, recheck
  linkage, inline drain), classifier (8 classes, untrusted input, no-verify
  rule), monitoring (overdue dedupe, re-listing transition, unsupported
  recheck honesty), journeys (authorize → job → send → classify → transition).
- Existing 182 tests must stay green throughout (email command tests, journey
  tests, lifecycle gates).
- **PostgreSQL**: new CI job with a `postgres:16` service running the suite
  via `DATABASE_URL` (feasible in GitHub Actions; no Docker on the dev
  machine). SQLite remains the default everywhere else.
- `manage.py check`, `makemigrations --check --dry-run`, Docker build, pip-audit
  as in current CI.

## 15. Non-goals & blockers

- No Playwright/browser automation, no Celery/Redis, no auth rate-limiting/MFA
  (still M7), no key rotation (still reserved), no website redesign.
- **Blockers (owner-only):** live broker submissions (needs explicit
  per-broker authorization + your identity); live IMAP mailbox (needs
  credentials for a dedicated test mailbox); real `api`-channel brokers (need
  documented endpoints + authorization to test). All three are built and
  tested against synthetic fixtures meanwhile.

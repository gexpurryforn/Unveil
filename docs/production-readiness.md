# Unveil — Production Readiness Assessment (M9, 2026-12-30)

> **What this document is:** an honest, evidence-based readiness assessment
> produced by the M9 whole-system security milestone. It is **not** an
> independent security certification, and **not** a professional penetration
> test. A successful automated suite is **not proof of security**. Every
> claim below carries its evidence class: *implemented + synthetically
> tested*, *reviewed only*, or *unverified (blocker named)*.

## 1. What is implemented

The integrated application (M1–M9, `main` at the time of writing):

- **Identity vault:** AES-256-GCM field encryption for identity profiles,
  discovery scan identifiers, and mailbox secrets; fresh random 96-bit
  nonces; owner-bound AAD (transplant fails closed); keyed HMAC discovery
  hashes (M9); fail-closed prod key validation.
- **Auth & sessions:** rate-limited signup/login/password-change/reset/
  confirm/delete; Django 5.2 session auth-hash invalidation (other
  sessions die on password change/reset); active session cleanup on
  account deletion; anti-enumeration-identical 429s.
- **Database-backed abuse prevention (M7):** shared `RateLimitEntry`
  counters (SQLite dev / PostgreSQL prod), row-locked atomic checks,
  fail-closed on limiter errors (degraded ≠ exhausted), 19 env-configurable
  tiers, `tick` pruning of stale rows.
- **Mailbox integration (M8/M9):** OAuth2 (PKCE S256, single-use session
  state, constant-time compare) + app passwords + generic IMAP; TLS-
  validated IMAP, read-only EXAMINE, forward-only UID cursors, header-first
  fetch with size pre-checks; unlinkable mail dropped, never stored;
  redacted snippets; mid-poll disconnect sticks (no resurrection).
- **Submissions (M3–M6, M9):** explicit APPROVED gate re-checked at
  execution inside the adapter transaction; disclosure plan stamped at
  authorization time (populated fields only); broker workflows minimize
  per-broker; idempotency + approval-epoch short-circuit; AMBIGUOUS never
  auto-retried; `VERIFIED_REMOVED` requires evidence.
- **Scheduler (M5–M9):** atomic job claiming, leases + stale recovery,
  bounded retries with backoff, daily deadline-reminder job (M9: wired),
  per-user poll budget with defer-never-drop, email budgets (per-user +
  global) on both send paths.
- **Deployment (M9):** gunicorn non-root hardened image with healthcheck,
  compose web + scheduler services, prod SMTP TLS-on/587 defaults,
  opt-in proxy-SSL enforcement, SQLite online-backup script, CI
  PostgreSQL verification, pip-audit, least-privilege workflow token.

## 2. What has been tested (evidence)

**Local (Windows dev host, SQLite, `UNVEIL_ENV=dev`):**
- Full test suite: 625 tests (624 running locally; the PostgreSQL-gated
  threaded test skips on SQLite) — exit 0.
- `manage.py check` clean; `makemigrations --check` no changes; seed
  import idempotent (×2, second run creates 0).
- `check --deploy` with prod env + `UNVEIL_TRUST_PROXY_SSL=1`: no errors;
  only the accepted W005/W021 warnings (HSTS breadth).
- `scripts/db_backup.py` backup + restore round-trip verified against a
  copy of the 1.8 MB dev database (integrity ok).
- `pip check` clean; `pip-audit` on the pinned tree: no *known*
  vulnerabilities (this proves absence of known issues only).

**CI (GitHub Actions, run 52786910172, all green):**
- `test` job: suite + pip-audit + seed idempotency.
- `postgres` job: **the first PostgreSQL verification ever run** — full
  migration chain 0001→0025 on an empty PostgreSQL 16 database; the whole
  625-test suite against MVCC (including `select_for_update` FOR UPDATE
  paths and the threaded fail_job atomicity test); prod deploy-check
  smoke asserting only accepted warnings.
- `docker` job: image build; `docker compose config` validation; a real
  `compose up` smoke — web passes its healthcheck, the scheduler service
  starts independently and ticks, `/healthz` answers.

**Adversarial review:** fresh-context internal review per milestone
(M7, M9); M9 findings fixed before merge (see CHANGELOG + plan ledger).
This is an **internal** review, not an external audit.

## 3. What has only been reviewed (not tested)

- The hardened Docker image's behavior under sustained production load
  (reviewed: gunicorn config, non-root ownership, healthcheck; tested:
  single CI compose-up smoke).
- `pg_dump`/`pg_restore` procedures (reviewed + documented below; NOT
  executed — no local PostgreSQL, and the CI job verifies migrate/suite,
  not PG dump tooling).
- Multi-host deployment semantics (reviewed: all shared state is
  database-backed — rate limits, job claims, budget counters; tested:
  single-database multi-process/thread only).
- The threat model's residual-risk acceptances (documented, not tested).

## 4. What remains unverified (blockers named)

| Item | Exact blocker |
|---|---|
| Live Gmail/Outlook OAuth consent + token flows | Requires owner-registered OAuth clients + real consent; agent must not use real identities/provider consent. Synthetic loopback OAuth server covers the protocol paths. |
| Live IMAP mailbox polling (Google/Microsoft/generic) | Requires a dedicated test mailbox + owner authorization. Synthetic protocol-level IMAP server covers the client paths. |
| Real broker submissions | Requires the owner's own authorized identity per broker; agent will not submit synthetic or misrepresented identities to real brokers. Synthetic SMTP + letter tests cover the pipeline. |
| Multi-host / multi-machine deployment | Requires real infrastructure; single-DB concurrency is verified (threads + processes + PG). |
| PostgreSQL backup/restore (pg_dump) | Requires a running PG instance with dump tooling; documented commands below, unexecuted. |
| Docker image on the dev host | No Docker installed locally; the image + compose topology are CI-verified (build, config, up-smoke). |
| Independent security audit | Requires an external party; the M9 review is internal. |
| Master-key rotation / re-encryption | Not implemented (deferred by prior ruling); `v1:` prefix reserves it. Key loss = unrecoverable data loss; rotation orphans ciphertext. |

## 5. Known architectural limitations

- **Rate limiting:** fixed-window counters allow up to 2× the configured
  limit across a window boundary; sharing is per single database (no
  cross-deployment reputation — deliberately no third-party service);
  degraded-limiter state fails closed (blocks) and is retryable for
  queued work.
- **Sessions:** Django sliding expiry (2 weeks); no absolute timeout, no
  device list; other-session invalidation on password change/reset is
  Django's per-request auth-hash check (passive), account deletion adds
  active cleanup.
- **Plaintext by design:** mailbox `email_address`/`imap_host` (operationally
  required), profile `label` (free text — users should not type PII into
  it), audit metadata (allowlist-redacted), inbound snippets (emails/phones
  redacted; names/addresses in broker replies can persist — escaped render).
- **Delivery semantics:** SMTP + DB commits cannot be atomic; a crash in
  the narrow window between `send()` and the attempt-state write can
  duplicate on retry (at-least-once there); AMBIGUOUS outcomes are never
  auto-retried; at most one delivered message per approval epoch.
- **Scans run synchronously** inside the request (bounded by rate limits +
  HIBP timeout); moving them to jobs is a future change.
- **No CSP** (inline CSS forces `unsafe-inline` style-src; a nonce-based
  policy is an architectural change — ledgered follow-up).
- **Legacy operator mailbox path** (env-var IMAP) links against every
  user's requests by design (single shared mailbox; only active when
  `UNVEIL_IMAP_HOST` is set).
- **MFA and account suspension** are not implemented (deferred by ruling).

## 6. Required operator actions

1. **Secrets:** generate with
   `python -c "import secrets; print(secrets.token_urlsafe(48))"` (SECRET_KEY)
   and `python -c "import secrets,base64; print(base64.b64encode(secrets.token_bytes(32)).decode())"`
   (MASTER_KEY). Never reuse dev sentinels. Prod refuses weak/missing values.
2. **Key custody:** back up `UNVEIL_MASTER_KEY` encrypted, offline,
   separately from the database. Key loss = permanent data loss; there is
   no recovery path and no rotation tooling yet.
3. **TLS:** terminate TLS at a reverse proxy. Optionally set
   `UNVEIL_TRUST_PROXY_SSL=1` (only when the proxy sets
   `X-Forwarded-Proto`) to enable built-in HTTPS redirect + the proxy SSL
   header. HSTS (2 years) is on in prod.
4. **SMTP:** prod defaults to TLS-on + port 587; set `UNVEIL_EMAIL_HOST/
   USER/PASSWORD/FROM`. Without SMTP configured, password-reset and
   reminder mail goes nowhere (console default) — by design, documented.
5. **Scheduler:** run `manage.py tick` (compose `scheduler` service does;
   bare-metal: cron/systemd/Task Scheduler with `--once` or `--interval`).
   Without it, reminders/polls/scheduled sends never run.
6. **Backups:** SQLite — `python scripts/db_backup.py backup` (online,
   consistent; restore with `restore --in ... [--force]`, integrity-
   checked, `.pre-restore` safety copy). PostgreSQL — `pg_dump
   -Fc unveil > backup.dump` / `pg_restore`; remember the DB alone is
   insufficient without the master key (field-level encryption).
7. **Admin:** `/admin/` is mounted; no staff accounts exist by default —
   create none unless needed, restrict at the proxy.
8. **Monitoring:** watch for `rate-limit cleanup failed` / degraded-limiter
   warnings (fail-closed means outages block requests by design); tick
   worker IDs appear in logs.

## 7. Blockers to public hosting

1. No live-provider verification (OAuth/IMAP/broker submissions are
   synthetic-only) — see §4.
2. No independent security audit — internal reviews only.
3. Master-key rotation/re-encryption not implemented (compromise or loss
   is unrecoverable; runbook required before real user data).
4. No MFA; no account suspension path.
5. Multi-host deployment semantics untested (single-DB verified).

## 8. Suitability verdict

- **Private staging / limited beta (trusted testers, synthetic or
  owner-authorized identities): CONDITIONALLY YES** — with the §6 operator
  checklist complete, HTTPS in front, backups + key custody in place, and
  testers aware of §5's limitations. The codebase is hardened, tested
  (including on PostgreSQL), and honestly labeled.
- **Public production (untrusted users, real identity data): NO** — the
  §7 blockers must close first (live verification under owner
  authorization, external audit, key-rotation tooling, MFA decision).

## 9. Required distinctions (honesty labels)

- **Synthetic OAuth/IMAP testing ≠ live provider verification.** Loopback
  fake servers prove protocol handling; real Gmail/Outlook consent and
  mailboxes are unverified (§4).
- **Synthetic broker workflows ≠ real submissions.** Letters are generated
  and sent to locmem SMTP with synthetic identities; no real broker has
  been contacted; `docs/research/m6-broker-procedures.md` documents
  broker procedures from official sources only.
- **Single-database concurrency ≠ actual multi-host deployment.** Threads
  and processes sharing one database (SQLite + PostgreSQL) are tested;
  multi-machine latency/partition behavior is an operational assumption
  (all shared state is database-backed, reviewed but not multi-host
  tested).
- **Internal adversarial review ≠ independent external audit.** M7 and M9
  reviews were fresh-context but internal; no external party has assessed
  this code.
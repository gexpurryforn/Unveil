# Changelog

All notable changes are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/); versions follow
[Semver](https://semver.org/) (pre-releases: `0.1.0aN`).

## [Unreleased]

### Added

- M4d website: server-rendered UI over the existing backend — design
  system CSS, public landing page, dashboard, identity-profile CRUD
  (redacted detail, never plaintext payload), HTML discovery scans
  (confidence-tiered findings, dismiss), removal requests
  (list/create/detail/authorize), account settings, and branded
  login/signup/password-reset/password-change templates. `core` is
  ordered first in `INSTALLED_APPS` so project registration templates
  override Django admin's. Still pre-release; not production ready.
- M4e product QA & visual refinement: unslop design pass across all
  pages (quiet neutral ramp, single teal accent, 4px spacing,
  sentence-case copy, no emoji, nested radii, focus rings), landing
  hero as a scene, profile list now shows field counts not plaintext
  values, `safe_url` template filter for finding/opt-out links, fixed
  removal-request detail context-key bug (broker/profile data now
  renders), 18 end-to-end journey tests. Full suite: 182 tests
  passing; `manage.py check` clean. Still pre-release; not production
  ready.
- M4 discovery architecture: `DiscoveryScan`/`DiscoveryFinding` models
  with provenance + confidence tiers (verified/corroborated/unverified/
  sourced), identifier value encrypted at rest (AES-GCM, user-bound
  AAD), parallel adapter engine with deduplication, HIBP k-anonymity
  breach adapter (optional key only, never sends raw email),
  broker-registry adapter (sourced facts only), discovery views
  (`scan_list`, `scan_detail`, `finding_dismiss`) with owner-scoped
  access, removal-request evidence tracking
  (`RemovalRequest.evidence`, redacted metadata only; verified removal
  requires evidence ref). Website integration spec written.
- Researched broker seed: Spokeo, BeenVerified, Whitepages, TruthFinder,
  FastPeopleSearch — documented opt-out procedures with basis tiers;
  nothing tested live, nothing sent by the agent.
- Jurisdiction research updates: JP (APPI "without delay", no fixed days,
  null), IN (DPDP rights commence 13 May 2027, null), BD (Act No. 63 of
  2026 enacted, deadlines unsourced, null), NZ (20 working days).
- M5 broker coverage & workflow readiness: submission adapter system
  (email + manual channels, idempotency keys, approval re-check at
  execution time), persistent database-backed tick-loop scheduler
  (atomic claiming, leases, exponential backoff, stale-job recovery),
  discovery re-checks with encrypted identifier storage (AES-GCM,
  user-bound AAD) and cross-scan dedup, IMAP response classification
  (8 classes, synthetic mailboxes, untrusted input), deadline follow-up
  reminders (minimal, no identity data), verification check (honest
  recheck_unsupported), adversarial security regression tests. Broker
  coverage expanded to UK (192.com) plus 6 staged BR/IN/BD records
  pending review. Fictional broker records isolated to test fixtures.
  Full suite: 248 tests passing; `manage.py check` clean. Still
  pre-release; not production ready.
- M7 security hardening — rate limiting & abuse prevention: sliding-window
  in-memory rate limiter (`core/rate_limit.py`) with per-IP (hashed) and
  per-user keying, per-account failed-login counting (failures-only, via
  the `user_login_failed` signal), and LRU key eviction to bound memory
  under IP rotation; `RateLimitMiddleware` (global per-IP cap + request-size
  413 + `Retry-After`/`-RateLimit-*` headers, `/healthz/` exempt) and
  `SlowRequestLogMiddleware` (observability only); per-endpoint limits on
  signup, login, password reset, discovery scans, removal-request creation,
  and submission approval/confirmation; per-user pending-job cap checked
  before state transition; rate-limited login/password-reset views wired
  ahead of the stock auth URLs. All limits are environment-configurable with
  sensible defaults (no Redis, no paid infrastructure); a shared-backend
  interface is reserved but not built. Privacy: no raw IPs or usernames in
  limiter state, account existence not leaked through limit responses.
  Custom test runner isolates limiter state per test. Threat model and
  deferred gaps documented in `docs/security/rate-limiting-threat-model.md`.
  Full suite: 281 tests passing; `manage.py check` clean. Still
  pre-release; not production ready.
- M7 rate limits round 2 — database-backed abuse prevention: replaced the
  in-memory default with `DatabaseRateLimiter` over a new `RateLimitEntry`
  table (SQLite dev / PostgreSQL prod; one row per key, fixed-window
  counter, atomic increments with create-collision retry), so every worker
  and process enforces the same counters — no in-memory-only enforcement
  that silently fails across workers — and enforcement **fails closed**
  when the rate-limit database is unavailable (requests are blocked, never
  silently admitted). The in-memory limiter remains an explicit
  single-instance opt-in (`set_rate_limiter()`). New coverage: password
  change (10/hr per-user), password-reset confirm (5/hr per-IP, checked
  before token validation so valid and invalid links get identical 429s),
  account deletion (5/hr per-user), mailbox OAuth callback (shares the
  mailbox-connect budget), mailbox polling budget (24/hr per user —
  over-budget polls complete without touching credentials/IMAP and
  re-enqueue at the window reset: deferred, never dropped), and outbound
  email budgets (20/hr per-user + 100/hr global) consumed by both send
  paths (scheduler adapter and `send_removal` CLI) before any SMTP I/O —
  exhaustion is terminal with no attempt row, no send, no state change
  (request stays APPROVED; M6 AMBIGUOUS no-auto-retry preserved). Every
  limit is env-configurable with documented defaults (`.env.example`,
  settings comment block); middleware no longer clobbers view-set
  `X-RateLimit-*` headers. Honest limits: fixed-window counters allow up
  to 2× the configured limit across a window boundary; sharing is per
  single database (no cross-deployment reputation — deliberately no
  third-party service). Privacy: hashed/opaque keys, no raw IPs,
  usernames, or message contents in state or logs. A fresh-context
  adversarial review found 1 Critical + 2 Important + 5 Minor issues,
  all fixed before merge: row lock on the bump read (PostgreSQL
  lost-increment race at window rollover), `tick` pruning of stale
  rate-limit rows (bounded table growth under IP-rotation floods),
  degraded-limiter vs exhaustion split (a transient DB blip retries
  with bounded backoff instead of permanently dropping an authorized
  send), global-budget denial rolls back the per-user increment,
  race-proof poll-deferral successor, and test-integrity fixes.
  Implemented + synthetically tested (concurrency, fail-closed,
  budgets, XFF spoofing, enumeration); no live multi-worker deployment
  test. Full suite: 583 tests passing; `manage.py check` clean.
  Threat model and deferred gaps
  in `docs/security/rate-limiting-threat-model.md`; design in
  `docs/superpowers/specs/2026-12-30-m7-rate-limits-design.md`. Still
  pre-release; not production ready.
- M8 real IMAP mailbox integration: per-user `MailboxConnection`
  (secret encrypted AES-256-GCM, AAD-bound to user+connection);
  provider adapters — Gmail (OAuth2 + app password), Outlook
  (OAuth2 only; Microsoft rejects passwords over IMAP since
  2024-09-16), generic IMAP (app password, TLS-only);
  authorization-code + PKCE consent flow with single-use session state
  and replay/code-reuse rejection; production IMAP client (TLS cert
  validation by default, socket timeouts, XOAUTH2, read-only EXAMINE +
  BODY.PEEK, forward-only UIDNEXT cursor with UIDVALIDITY adoption,
  bounded header-first retrieval); shared inbound pipeline for BOTH
  per-user and legacy operator mailboxes (owner-scoped token/threading
  linking, unlinkable mail dropped and never persisted, bodies fetched
  only for linked mail, redacted snippets with email + phone-like
  digit scrubbing, message-id dedupe, confidence-gated transitions —
  high only, `removal_confirmed` never reaches VERIFIED_REMOVED);
  OAuth refresh at ≤120 s before expiry with rotation persistence and
  invalid_grant → reconnect-required; disconnect cancels queued jobs,
  erases credentials, and attempts Google-side revocation best-effort
  (Microsoft has no app-callable revocation — UI says so); `/mailbox/`
  connection page in the frozen design system; read-only "Inbound
  responses" section on removal-request detail; `poll_mailbox
  --connection/--all` modes; per-user mailbox-connect rate-limit tier.
  Fixed two latent M5 bugs: undefined `_TOKEN_RE` (NameError path) and
  bracketed-vs-stripped `delivery_ref` threading mismatch. Testing is
  synthetic only (protocol-level fake IMAP server + fake OAuth
  endpoint): OAuth2 and mailbox paths are **implemented and
  synthetically tested, not live-verified**; live smoke test remains
  blocked on owner authorization + a dedicated test mailbox. Research:
  `docs/research/m8-imap-research.md`. Full suite: 435 tests passing;
  `manage.py check` clean. Still pre-release; not production ready.
- M6 real broker integrations: broker-specific **email workflows** for the
  five seeded brokers whose own documentation documents an email
  submission channel — Serasa Experian (BR, LGPD art. 18, pt-BR letter),
  192.com (GB, UK GDPR art. 17/21 objection), Whitepages (US, CCPA
  §1798.105 deletion + §1798.120 sale/sharing opt-out), Bangladesh
  Whitepages and Amar Porichoy (BD) — built on M5's proven email adapter
  (approval re-check at execution, reply-token stamping, idempotency row
  + replay short-circuit, disclosure minimization). Each workflow
  (`core/submissions/workflows/`) declares the broker's required/preferred
  match fields, legal citations, sourced response period, limitations and
  evidence sources; letters disclose only match fields ∩ approved ∩
  payload. The `web_form` channel degrades to a real **prepared-manual
  package** (a `SubmissionAttempt` in `prepared` state carrying the
  broker's documented opt-out URL + procedure) for CAPTCHA /
  phone-verification / login-walled brokers — never fabricated HTTP. The
  creation view validates the channel and offers a "Guided manual"
  choice; the detail-page confirm gate covers the web_form prepared
  package (APPROVED→SENT + deadline). Seed records updated with
  evidence-based email channels (whitepages `privacyrequest@`, 192-com
  `feedback@`) and dated provenance facts. **Removed before merge:** the
  integration branch's earlier fabricated web-form HTTP adapters (which
  POSTed guessed fields to human-facing pages and keyword-grepped
  responses for success) — research found no broker documents a
  machine-submittable removal interface, and that approach risked false
  removal claims, duplicate submissions, and identity data in evidence.
  All broker letters are **implemented and synthetically tested and
  verified against official broker documentation
  (`docs/research/m6-broker-procedures.md`, 2026-12-29); NOT
  live-verified** — no live broker submission has been made, and live
  smoke tests remain blocked on owner authorization. Also fixed a latent
  M5 bug surfaced by the new tests: `_classify_error` referenced
  `smtplib.SMTPServerBusy` (nonexistent), so any send exception other
  than recipients-refused crashed classification instead of being
  classified; SMTP outcomes are now correctly split — a connection
  failure is transient (safe to retry, never delivered), while a
  timeout, server disconnect, or any other uncertain outcome is
  ambiguous and never auto-retried (owner §3/§5: a mid-DATA timeout
  may already have queued the message, so retrying risks duplicate
  delivery). Full suite: 545
  tests passing; `manage.py check` clean. Still pre-release; not
  production ready.

### Changed

- M3 submission channel: `submission_channels` on Broker with per-channel
  provenance (channel/value/basis, verified/sourced/tested/inferred/
  unknown); `RemovalRequest` approval stamps (`approved_at`/`approved_by`)
  with DB-enforced single-live-effort per (profile, broker); deletion
  letter builder with disclosure minimization; jurisdiction-aware
  deadlines (calendar/working-day units, NZ 20 working days); `send_removal`
  command (preview / approve-and-send, locmem-tested).
- M2c state-registry operator-export importer (`import_state_registry`
  for VT/TX/OR: atomic, dry-run, per-claim `sourced` facts; Oregon
  opt-out narratives stored as facts, never inferred channels).
  VT/TX/OR portal research in `docs/research/m2-sources.md`.

### Fixed

- Landing page composition: hero rebuilt as an asymmetric split with a
  code-built product preview (discovery results plus a removal
  timeline) instead of a centered stack sitting over a dead empty
  band. The looping animated gradient was removed, and the headline,
  lede and actions now share one left edge — `.max-w-xl` was applying
  `margin: auto` and centering only the lede.
- Design system gaps: two dozen utility classes used across templates
  had no CSS at all (`p-4/5/6`, `mt-5`, `mb-0/5`, `space-y-2/3/4`,
  `items-baseline/start`, `text-right`, `gap-4`, `font-mono`, `py-8`,
  `inline`, `block`, `sm:flex-*`, `last:border-0`,
  `border-base-100`), silently collapsing spacing site-wide. Added the
  missing `--color-ink-600` and `--color-accent-700` tokens, which
  were referenced but never defined.
- Active nav state never rendered: templates set `aria-current` as a
  class while the CSS matched the `aria-current="page"` attribute.
- `.text-right` lost to `.table th`/`.table td` specificity, so
  right-aligned count columns stayed left-aligned.
- Dashboard rendered raw state enums (`Needs_User`,
  `Broker_Claims_Removed`) through the `title` filter. It now uses the
  model's display labels, lists only non-zero states, and shows an
  empty state instead of twelve zero rows.
- Broker directory rendered all 625 records on a single page; now
  paginated at 25 per page with controls that preserve the search
  query.
- Content sat flush against the sticky header: `main` had no top
  padding, and `.container`'s `padding` shorthand out-specified a bare
  `main` rule.
- `/favicon.ico` returned 404; it now redirects to the SVG icon, so
  the browser console is clean.
- Footer and search field used inline styles, now moved into the
  design system. Footer links pointed at `#` and now target the
  repository, README and LICENSE.

## [0.1.0a1] — 2026-12-26

Public pre-release of the M1 foundation plus M2a/M2b registry work.
**Not production ready** — see "Known limitations" in
`docs/security/threat-model.md`.

### Added

- M2a registry provenance: `BrokerFact` per-claim records with
  verified/sourced/inferred/unknown basis tiers (schema, importer,
  detail-page rendering).
- Jurisdiction deadlines sourced for GB, CA, BR, AU, KR (official or
  clearly-labelled secondary sources; see `docs/research/m2-sources.md`).
- M2b: CPPA registry import pipeline (`import_cppa`, atomic + dry-run;
  registration facts `sourced`, channels/regions never inferred),
  `next_review_at` freshness tracking + `review_status`, and
  calendar/working-day deadline units (NZ = 20 working days).
  BR/KR deadlines confirmed against primary texts. Validated on the
  real CPPA file: 625 brokers imported locally, re-import idempotent.

### Security

- Fresh-review hardening included in 0.1.0a1 (below): fail-closed prod
  config, stronger secret screening, anonymous-only signup with
  normalized usernames, self-service account deletion, audit value
  scrubbing, broker URL render guard, SMTP-configurable password reset.

### Added (M1 foundation)

- Encrypted identity vault (AES-256-GCM, owner-bound ciphertext),
  broker registry with provenance, jurisdiction seed data
  (deadlines only where sourced), removal-request lifecycle
  (broker-claimed ≠ independently verified), owner-scoped dashboard,
  broker directory, signup/login, self-service account deletion.
- Redacted (allowlist) audit trail emitted on logins and lifecycle
  transitions.
- Docker self-host scaffold (SQLite default, optional PostgreSQL),
  AGPL-3.0 license, governance docs (`SECURITY.md`, `CONTRIBUTING.md`).

### Changed (fresh-review hardening)

- Fail-closed production config: unknown/unset `UNVEIL_ENV` is prod;
  weak/known-pattern secrets and wildcard hosts rejected at startup.
- Signup is anonymous-only with lowercase-normalized usernames.
- Registry imports are atomic and validated (URL schemes, categories,
  provenance required on create, preserved on partial updates).
- Dockerfile uses a COPY whitelist + `.dockerignore` (no baked secrets).

### Known limitations

- No real broker integrations yet (M2 registry, M3 email loop) —
  seeded brokers are fictional examples.
- No login throttling/MFA; password-reset mail needs SMTP config;
  dev-grade Docker server. Full list: `docs/security/threat-model.md`.

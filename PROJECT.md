# PROJECT.md — Unveil persistent context

Last updated: 2026-12-29 (M6 real broker integrations implemented on
branch m6-broker-integration — broker-specific email workflows plus an
honest prepared-manual web_form degradation replace the branch's earlier
fabricated HTTP-adapter approach; M8 mailbox integration and M7 rate
limiting merged to main). Read this first in any new session; update
after every meaningful change.

## Mission

Free, open-source, global-first, self-hostable personal data removal:
discover exposures, file broker opt-out/deletion requests, track
progress against legal deadlines, independently verify removals, and
re-check for reappearance — essential parity with paid services
(Incogni/DeleteMe/Optery/Kanary) without subscriptions, paywalls, or
becoming another data broker.

## Product requirements (essentials)

- Identity vault: minimal, encrypted, per-user isolated profiles.
- Exposure discovery: confirmed vs possible matches distinguished.
- Broker directory: community-maintained, provenance per record.
- Removal channels in order: documented APIs/email → assisted web
  forms → manual. Nothing sent without explicit user approval.
- Lifecycle: submission ≠ acknowledgment ≠ processing ≠ broker-claimed
  ≠ independently verified. Reappearance reopens the loop.
- Global-first: jurisdiction/deadline/format are data; no hardcoded US
  assumptions; advertise only implemented+validated capability.

## Architecture & technology decisions

- Python 3.11 + Django 5.2 LTS monolith, server-rendered templates,
  inline CSS, no CDN (see `docs/architecture.md` for trade-offs vs
  FastAPI+SPA, Next.js, Go binary).
- SQLite default / PostgreSQL via `DATABASE_URL`; AES-256-GCM field
  encryption bound to the owning user via AAD (key rotation NOT yet
  implemented — `v1:` prefix reserves it); stdlib SMTP/IMAP; tick-loop
  jobs before any queue; Playwright deferred to M5.
- License: AGPL-3.0 (`LICENSE`). Publik HQ = distribution only,
  sign-in module deferred pending security review.

## Research findings (summary)

Full brief: `docs/research/prior-art-brief.md`; M2 sources:
`docs/research/m2-sources.md`. Adopt: optout's verified-deadline
tracking + broker-claimed≠verified, invisibilia's encrypted profiles +
law-by-residence, Kanary's disclose-only-what-they-hold, eraser's
broker record shape + manual-task honesty. Avoid: plaintext profiles,
DIY-scope explosion (OpenOptOut scale), unverified counts/claims.
Optery directory is CC BY-NC-SA — do-not-import (AGPL conflict).

## Security requirements

See `docs/security/threat-model.md` (includes the accurate pre-release
limitations list). Headlines: synthetic data only, never log sensitive
payloads, encryption at rest with separate key, per-user isolation,
explicit approval before sends, identity-document brokers excluded by
default. Not production-ready; no independent audit performed.

## Completed features

- M1 foundation: Django scaffold + `/healthz/`; AES-256-GCM vault;
  Broker/Jurisdiction registry with idempotent JSON import;
  encrypted identity profiles + exposures + redacted audit trail;
  removal-request lifecycle (VERIFIED_REMOVED requires re-check;
  deadlines are jurisdiction data); login-gated dashboard, broker
  directory/detail, signup/login; Docker self-host scaffold; AGPL docs.
- Fresh-review hardening + public pre-release `0.1.0a1` (2026-12-26):
  adversarial probe pass over auth/crypto/audit/config/isolation;
  fail-closed prod secrets, anonymous-only signup, normalized
  usernames, self-service account deletion, SMTP-configurable reset,
  audit value scrubbing, URL render guard; CHANGELOG/RELEASE/CI.
  pip-audit: no known vulnerabilities. Secrets scan: clean.
- M2a (2026-12-26): `BrokerFact` provenance tiers (verified/sourced/
  inferred/unknown) in schema+importer+UI; jurisdiction deadlines
  sourced for GB/CA/BR/AU/KR (NZ working-days deliberately unset);
  Optery directory resolved CC BY-NC-SA → do-not-import. 83 tests.
- M2b (2026-12-26): CPPA import pipeline (`import_cppa`, atomic +
  dry-run, facts `sourced`, channels/regions never inferred) validated
  on the real registry file locally (625 brokers, idempotent);
  `next_review_at` freshness + `review_status`; calendar/working-day
  deadline units (NZ 20 working, holidays unmodeled); BR/KR confirmed
  against primary texts. 96 tests.
- M2c (2026-12-26): VT/TX/OR official-portal research (no confirmed
  free bulk downloads; CAPTCHA/Appian/postback constraints) +
  operator-export importer with alias-mapped headers, atomic/dry-run,
  sourced facts only. No new real broker records committed; population
  from primary pages continues under M2c/M2d. 102 tests.
- M3 submission channel (2026-12-26): `submission_channels` on Broker
  (per-channel provenance: channel/value/basis), `RemovalRequest`
  approval stamps (`approved_at`/`approved_by`) with a DB-enforced
  single-live-effort constraint per (profile, broker), jurisdiction-aware
  deletion-letter builder with disclosure minimization (fields disclosed
  only when explicitly requested), legal deadlines cited only when
  sourced (null ⇒ plain request), NZ working-day holidays (2026-2027
  official table), and the `send_removal` management command
  (preview / approve-and-send, locmem-tested, no real mail sent).
  Researched broker seed: Spokeo, BeenVerified, Whitepages, TruthFinder,
  FastPeopleSearch — documented procedures, basis tiers, nothing tested
  live (no agent-submitted requests; synthetic data only).
- M4a-4c (2026-12-27): Discovery architecture — `DiscoveryScan`/
  `DiscoveryFinding` models with provenance + confidence tiers
  (verified/corroborated/unverified/sourced), identifier value encrypted
  at rest (AES-GCM, user-bound AAD), parallel adapter engine with
  deduplication, HIBP k-anonymity breach adapter (optional key only,
  never sends raw email), broker-registry adapter (sourced facts only),
  discovery views (`scan_list`, `scan_detail`, `finding_dismiss`) with
  owner-scoped access, removal-request evidence tracking
  (`RemovalRequest.evidence`, redacted metadata only; verified removal
  requires evidence ref). Website integration spec written
  (`docs/superpowers/specs/m4-website-integration-spec.md`). Full suite:
  149 tests passing.
- M4d website (2026-12-27, branch `m4d-website`): server-rendered site on
  the existing backend — design system (`core/static/core/css/style.css`),
  public landing at `/`, dashboard, owner-scoped identity-profile CRUD
  (detail shows counts/presence only, never plaintext payload), HTML
  discovery scan create/results with confidence tiers + dismiss,
  removal-request list/create/detail/authorize (DRAFT→APPROVED only via
  explicit authorize), account settings, and branded login/signup +
  password reset/change templates (`core` ordered first in
  `INSTALLED_APPS` so project registration templates override admin's).
  Full suite: 164 tests passing; `manage.py check` clean.
- M4e product QA & visual refinement (2026-12-27): unslop design pass
  across all pages (quiet neutral ramp, single teal accent, 4px spacing,
  sentence-case copy, no emoji, nested radii, focus rings), landing hero
  as a scene, profile list now shows field counts not plaintext values,
  `safe_url` template filter for finding/opt-out links, fixed
  `removal_request_detail`/`removal_request_authorize` context-key bug
  (was colliding with Django's `request` context processor, so
  broker/profile data never rendered), 18 new end-to-end journey tests
  (auth, CSRF, cross-account isolation, profile CRUD, discovery scans,
  finding dismissal, broker browsing, removal authorization, lifecycle,
  account deletion). Full suite: 182 tests passing; `manage.py check`
  clean.
- M4e follow-up UI defect fixes (2026-12-27): landing hero rebuilt as
  an asymmetric split with a code-built product preview (discovery
  results + removal timeline) instead of a centered stack over a dead
  empty band, and the looping hero gradient removed; added the two
  dozen utility classes and two color tokens the templates referenced
  but the design system never defined (spacing had been collapsing
  site-wide); fixed the active-nav state (class vs `aria-current`
  attribute), `.text-right` losing to table-cell specificity, raw
  state enums on the dashboard, the unpaginated 625-row broker
  directory, content flush against the sticky header, the
  `/favicon.ico` 404, and inline styles/dead `#` links in the footer.
  Also applied the three migrations (0009-0011) that were outstanding
  in the local dev database. Full suite: 182 tests passing;
  `manage.py check` clean.
- M5 broker coverage & workflow readiness (2026-12-27, branch
  `m5-workflow`): submission adapter system (email + manual channels,
  idempotency keys, approval re-check at execution time), persistent
  database-backed tick-loop scheduler (atomic claiming, leases,
  exponential backoff, stale-job recovery), discovery re-checks with
  encrypted identifier storage (AES-GCM, user-bound AAD) and
  cross-scan dedup, IMAP response classification (8 classes, synthetic
  mailboxes, untrusted input), deadline follow-up reminders (minimal,
  no identity data), verification check (honest recheck_unsupported),
  adversarial security regression tests, broker coverage expanded to
  UK (192.com) plus 6 staged BR/IN/BD records pending review, fictional
  broker records isolated to test fixtures. Full suite: 248 tests
  passing; `manage.py check` clean; remote CI (test + docker) green.
- M6 real broker integrations (2026-12-29, branch
  `m6-broker-integration`): broker-specific **email workflows** for the
  five seeded brokers whose own documentation documents an email
  submission channel — Serasa Experian (BR, LGPD art. 18, pt-BR letter),
  192.com (GB, UK GDPR art. 17/21 objection), Whitepages (US, CCPA
  §1798.105 deletion + §1798.120 sale/sharing opt-out), Bangladesh
  Whitepages and Amar Porichoy (BD) — on M5's proven email adapter
  (approval re-check at execution, reply-token stamping, idempotency +
  replay short-circuit, disclosure minimization). Each workflow
  (`core/submissions/workflows/`) declares the broker's match fields,
  legal citations, sourced period, limitations and evidence sources;
  letters disclose only match fields ∩ approved ∩ payload. The
  `web_form` channel degrades to a real **prepared-manual package**
  (SubmissionAttempt `prepared` with the broker's documented opt-out URL
  + procedure) for CAPTCHA/phone/login-walled brokers. Creation view
  validates the channel + offers "Guided manual"; the detail confirm
  gate covers web_form (APPROVED→SENT + deadline). Seed records gained
  evidence-based email channels (whitepages `privacyrequest@`, 192-com
  `feedback@`) + dated provenance facts. **REMOVED before merge:** this
  branch's earlier fabricated web-form HTTP adapters (Truecaller /
  192.com / Spokeo — POSTed guessed fields to human-facing pages,
  keyword-grepped responses for success, stored identity data in
  evidence, no idempotency); research (`docs/research/m6-broker-procedures.md`,
  2026-12-29) found no broker documents a machine-submittable removal
  interface, and that approach risked false removal claims + duplicate
  submissions. Honest labels: implemented + synthetically tested (mock
  SMTP + synthetic identities) + verified against official broker
  documentation; **NOT live-verified** (no live broker submission made;
  live smoke tests blocked on owner authorization). Also fixed a latent
  M5 bug: `_classify_error` referenced nonexistent
  `smtplib.SMTPServerBusy`, crashing classification on any send error
  other than recipients-refused. Full suite: 541 tests passing;
  `manage.py check` clean.
- M7 security hardening — rate limiting & abuse prevention (2026-12-27/
  28, branch `security/rate-limiting`, merged): sliding-window
  in-memory limiter with per-IP (hashed) + per-user keying,
  per-account failed-login counting, LRU eviction, middleware
  (global cap, request-size 413), per-endpoint decorators on signup /
  login / password reset / scans / removal requests / submissions,
  per-user pending-job cap; env-configurable; 32 tests + custom test
  runner. Docs: `docs/security/rate-limiting-threat-model.md`.
- M8 real IMAP mailbox integration (2026-12-28, branch
  `m8-imap-integration`): per-user `MailboxConnection` (AES-256-GCM
  secret, AAD-bound user+connection); provider adapters (Gmail
  app-password + OAuth2, Outlook OAuth2-only, generic IMAP TLS-only);
  authorization-code + PKCE consent flow with single-use session state;
  production IMAP client (TLS validation, timeouts, XOAUTH2,
  EXAMINE/PEEK read-only, UIDNEXT forward-only cursor, bounded
  header-first fetch); shared pipeline (owner-scoped token/threading
  linking, unlinkable drop on BOTH paths, high-confidence-only
  transitions, phone+email redaction, message-id dedupe); OAuth
  refresh/rotation/revocation (Google best-effort; Microsoft local-only
  per §4.6 research); `/mailbox/` UI in the frozen design system;
  read-only Inbound responses section on request detail; protocol-level
  fake IMAP server + fake OAuth endpoint for synthetic tests. Fixed two
  latent M5 bugs (undefined `_TOKEN_RE`; bracketed-vs-stripped
  threading mismatch). OAuth/mailbox paths: implemented + synthetically
  tested, NOT live-verified (owner-authorization blocker unchanged).
  Full suite: 435 tests passing; `manage.py check` clean.

## Outstanding tasks

Roadmap (`docs/roadmap.md`): M3 email removal loop (command done;
live broker testing blocked pending your own authorized identity —
see Known issues) → M4 discovery/verification → M5 broker coverage &
workflow readiness (done) → M6 monitoring → M7 hardening/release.

## Known issues

- Docker build verified in GitHub Actions on the `v0.1.0a1` tag and
  `main` (2026-12-26); still untested on this dev machine (no Docker).
- NZ modeled as 20 working days (Mon–Fri); public holidays unmodeled
  — computed dates can differ around holidays (limitation in seed).
- CPPA dataset lives only in the local gitignored dev DB. Terms
  resolved 2026-12-26 (ca.gov: state site information public domain
  unless otherwise indicated) — snapshot *may* be committed transformed
  with provenance, but alpha ships pipeline only (no stale snapshot).
- `0.1.0a1` published 2026-12-26 at
  https://github.com/gexpurryforn/Unveil/releases/tag/v0.1.0a1
  (public pre-release; CI green on branch, main, and tag).
- JP null-deadline confirmed (APPI "without delay", no fixed days),
  IN null until 13 May 2027 (DPDP Rules commence), BD enacted
  (Act No. 63 of 2026, assent 10 Apr 2026) but deadlines unsourced —
  all three stay honestly null in the seed (see m2-sources.md).
- NZ modeled as 20 working days (Mon–Fri, national holidays 2026-27
  table); public holidays otherwise unmodeled — computed dates can
  differ around holidays (limitation in seed).
- Pre-release limitations are enumerated in
  `docs/security/threat-model.md` (no throttling/MFA, SMTP-dependent
  reset mail, dev-grade Docker server, etc.). Not production ready.
- M3 blocker: live broker testing requires YOUR own authorized
  identity — the agent will not submit synthetic or misrepresented
  identities to real brokers. Provide access/credentials or a go-ahead
  for a specific broker test when ready.

## Current milestone

M6 — Real Broker Integrations implemented on branch
`m6-broker-integration`: broker-specific email workflows for five
brokers with documented email channels (Serasa Experian, 192.com,
Whitepages, Bangladesh Whitepages, Amar Porichoy) on M5's email
adapter, plus honest prepared-manual `web_form` degradation for
CAPTCHA/phone/login-walled brokers; the branch's earlier fabricated
HTTP adapters were removed before merge. Full suite: 541 tests
passing; `manage.py check` clean. Broker letters are implemented +
synthetically tested + verified against official documentation, NOT
live-verified (owner-authorization blocker unchanged). M8 (mailbox)
and M7 (rate limiting) are merged to main.
Environment: Windows, Python 3.11 venv at `.venv`, Django 5.2.20,
cryptography 51.0.1, dj-database-url 3.2.0.

## Recommended next actions

1. Owner: live smoke test of the mailbox integration against a
   dedicated synthetic test mailbox + registered OAuth clients (the
   only remaining M8 blocker; requires owner credentials/authorization).
2. Merge `m6-broker-integration` (M6 real broker integrations,
   implemented + synthetically tested); then owner-authorized live
   smoke test of the broker email workflows (the remaining M6 blocker).
3. Roadmap M6 (monitoring & dashboard maturity) and M7 remainder
   (MFA options, backup/retention automation, i18n, release
   preparation) still open.
4. Continue broker/jurisdiction research: 6 BR/IN/BD records staged in
   `data/brokers.researched-brinbd.json` pending owner review against
   primary sources before import. EU/AU/NZ/JP/KR still need coverage.
5. Decide whether a future release commits a transformed CPPA
   snapshot (terms resolved; currently pipeline-only by design).
6. Publik HQ listing only after owner approval + sign-in-module
   security review (deferred by decision).
7. Triage Dependabot PRs (pip + GitHub Actions) on the public repo.

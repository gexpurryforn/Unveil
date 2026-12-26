# PROJECT.md — Unveil persistent context

Last updated: 2026-12-26 (pre-release 0.1.0a1 prepared; M2b done).
Read this first in any new session; update after every meaningful change.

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

## Outstanding tasks

Roadmap (`docs/roadmap.md`): M2c US-state/global sourcing → M2d
community review → M3 email loop → M4 discovery →
M5 web forms → M6 monitoring → M7 hardening/release.

## Known issues

- Docker path unvalidated on this machine (CI docker job added in
  pre-release; first green CI run still to be observed after push).
- NZ modeled as 20 working days (Mon–Fri); public holidays unmodeled
  — computed dates can differ around holidays (limitation in seed).
- CPPA dataset lives only in the local gitignored dev DB. Terms
  resolved 2026-12-26 (ca.gov: state site information public domain
  unless otherwise indicated) — snapshot *may* be committed transformed
  with provenance, but alpha ships pipeline only (no stale snapshot).
- GitHub alpha release pending owner-side `gh` install/auth: winget
  MSI reached elevation stage 2026-12-26 (possible UAC prompt on the
  desktop); after install, owner runs `gh auth login`, then the agent
  creates the public repo, pushes, verifies real Actions incl. Docker,
  merges to main, and tags v0.1.0a1. Nothing is claimed published yet.
- JP/IN/BD deadlines unset (honest unknowns; see m2-sources.md).
- Pre-release limitations are enumerated in
  `docs/security/threat-model.md` (no throttling/MFA, SMTP-dependent
  reset mail, dev-grade Docker server, etc.). Not production ready.

## Current milestone

M2 — Global broker registry (M2a+M2b done; M2c pipelines done,
record population ongoing). Pre-release `0.1.0a1` prepared locally on
branch `pre-release-m2`; GitHub publish pending `gh` install/auth
(see Known issues) — branch is push-ready, not yet pushed/merged/tagged.
Environment: Windows, Python 3.11 venv at `.venv`, Django 5.2.20,
cryptography 51.0.1, dj-database-url 3.2.0.

## Recommended next actions

1. Complete `gh` install (approve any UAC prompt) + `gh auth login`;
   then agent creates the public repo, pushes, verifies real Actions
   incl. Docker, merges to main, tags `v0.1.0a1`
   (checklist in `docs/RELEASE.md`; Publik sign-in module deferred).
2. M2c population: per-jurisdiction primary-source broker records
   (UK/EU/CA/AU/NZ/BR/IN/BD/JP/KR) via operator exports/manual
   verification queue — facts only at their evidence tier.
3. Decide whether a future release commits a transformed CPPA
   snapshot (terms resolved; currently pipeline-only by design).

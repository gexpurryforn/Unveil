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

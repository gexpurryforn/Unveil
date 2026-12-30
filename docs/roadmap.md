# Unveil — Roadmap

Principle: working loop before breadth. Each milestone ends with tests
green and only implemented capabilities advertised.

## M1 — Foundation (current)

Django skeleton, encrypted identity vault, broker/jurisdiction registry
with provenance, removal-request lifecycle, dashboard + directory pages,
governance docs, Docker self-host scaffold.
Exit: full test suite passes offline on SQLite; no real personal data
anywhere; docs in PROJECT.md current.

## M2 — Registry & legal sourcing (in progress)

M2a done (2026-12-26): `BrokerFact` provenance tiers
(verified/sourced/inferred/unknown) in schema + importer + detail page;
jurisdiction deadlines sourced for GB/CA/BR/AU/KR (+EU/US-CA), NZ kept
null (20 working days), IN/BD/JP honestly null. Evidence:
`docs/research/m2-sources.md`, design:
`docs/superpowers/specs/2026-12-26-m2-registry-design.md`.
Optery directory resolved **CC BY-NC-SA — do not import** (names may
seed an independent-verification queue only).

- **M2b — CPPA pipeline (done 2026-12-26):** official California CSV →
  validated import (registration facts basis=`sourced`; procedures
  remain `unknown` until tested in M3+). Real-file validation: 625
  created, 0 channels inferred, re-import idempotent. BR/KR confirmed
  against primary texts (planalto; law.go.kr/KLRI). NZ modeled as
  20 working days via `deadline_unit` (holidays unmodeled — see design
  doc). Dataset snapshot is local-only pending republication-terms check.
- **M2c — US state + global sourcing (pipeline done 2026-12-26):**
  VT/TX/OR researched against official portals — no confirmed free
  bulk download (VT CAPTCHA/paid bulk; TX Appian JS portal; OR
  postback license search), so `import_state_registry` ingests
  operator exports with per-claim `sourced` facts (OR opt-out
  narratives as facts, never channels). NZ working-day modeling
  shipped in M2b. Remaining: per-jurisdiction primary-source record
  population (UK/EU/CA/AU/NZ/BR/IN/BD/JP/KR) as ongoing sourcing —
  no records are invented to fill the map.
- **M3a — submission channel (done 2026-12-26):** `send_removal`
  command (preview / approve-and-send over the email channel,
  disclosure-minimized letters via `core.letters`, deadlines as
  sourced data), `submission_channels` provenance on Broker, approval
  stamps + single-live-effort constraint on RemovalRequest. No live
  broker submissions (requires your own authorized identity).
- **M2d — community review:** contribution flow for records/facts with
  tier review (no fact ships above its evidence).

Exit: every shipped record has provenance facts with basis tiers and
checked dates; no unsourced deadlines anywhere.

## M3 — Email removal loop (done 2026-12-27)

Done: jurisdiction-aware letters (statutory wording only where
verified; null deadlines ⇒ plain request), explicit-approve sending via
user SMTP (`send_removal`: preview / approve-and-send, locmem-tested),
deadline reminders from sourced deadlines, sent ≠ deleted enforced by
the state machine.

In progress: broker research and documented opt-out procedures for the
seeded brokers (Spokeo, BeenVerified, Whitepages, TruthFinder,
FastPeopleSearch) — documented procedures only, nothing tested live
(live testing requires your own authorized identity).

Remaining: IMAP reply classification
(deleted/no-data/needs-info/use-form/refused/bounced), repeat cadence
and escalation drafts; synthetic-mailbox end-to-end test; sent ≠
deleted enforced.
Exit: synthetic-mailbox end-to-end test; sent ≠ deleted enforced.

## M4 — Discovery architecture (done 2026-12-27)

Done: identifier-led candidate discovery with provenance + confidence
tiers (verified/corroborated/unverified/sourced), identifier value
encrypted at rest (AES-GCM, user-bound AAD), parallel adapter engine
with deduplication, HIBP k-anonymity breach adapter (optional key only,
never sends raw email), broker-registry adapter (sourced facts only),
discovery views (`scan_list`, `scan_detail`, `finding_dismiss`) with
owner-scoped access, removal-request evidence tracking, website
integration spec written.

M4d website (done 2026-12-27, branch `m4d-website`): server-rendered UI
on the existing backend — landing page, dashboard, identity-profile
CRUD (redacted detail), HTML discovery scans with confidence-tiered
findings + dismissal, removal requests (create/detail/authorize),
account settings, and branded auth/password templates.

M4e product QA & visual refinement (done 2026-12-27): unslop design
pass across all pages, profile list shows field counts not plaintext
values, `safe_url` link guard, fixed removal-request detail context
bug, plus 18 end-to-end journey tests. Full suite 182 tests passing.

M4e follow-up UI defect fixes (done 2026-12-27): landing hero rebuilt
as a split with a code-built product preview (no looping gradient, no
dead empty band); the design system was missing two dozen utility
classes and two color tokens that templates already used, so spacing
had been collapsing site-wide; active-nav state, table right-alignment
specificity, raw state enums on the dashboard, the unpaginated broker
directory, header flush, `/favicon.ico` 404 and inline footer styles
all fixed. Full suite 182 tests passing.

## M5 — Broker Coverage & Real-World Workflow Readiness (done 2026-12-27)

Submission adapter system (email + manual channels, idempotency keys,
approval re-check at execution time), persistent database-backed
tick-loop scheduler (atomic claiming, leases, exponential backoff,
stale-job recovery), discovery re-checks with encrypted identifier
storage (AES-GCM, user-bound AAD) and cross-scan dedup, IMAP response
classification (8 classes, synthetic mailboxes, untrusted input),
deadline follow-up reminders (minimal, no identity data), verification
check (honest recheck_unsupported), adversarial security regression
tests. Broker coverage expanded to UK (192.com) plus 6 staged BR/IN/BD
records pending review. Fictional broker records isolated to test
fixtures. 248 tests passing; remote CI green.

Exit: submission adapters + scheduler tested; discovery re-checks and
email classification working; broker records sourced at evidence tier;
no unsupported claims.

## M6 — Monitoring & dashboard maturity

Scheduled monitoring cycles, digests, household/multi-profile management
with permission proofs, accessibility pass (WCAG 2.2 AA target).

## M7 — Hardening & release

Rate limiting, MFA options, backup/retention automation, i18n locales
with real translations, security review, Publik HQ listing preparation
(public repo + release; sign-in module only after its own threat
review), v0.1.0 release.

Progress (2026-12-28): rate limiting & abuse prevention **done and
merged** (`core/rate_limit.py`, middleware, per-endpoint tiers, custom
test runner — `docs/security/rate-limiting-threat-model.md`). MFA
options, backup/retention automation, i18n, security review, Publik HQ
prep, and the v0.1.0 release remain open.

Progress (2026-12-30): rate-limiting **round 2 done** — database-backed
shared limiter (`RateLimitEntry`, fail-closed, atomic concurrent
checks), extended endpoint coverage (password change/reset confirm/
account deletion/OAuth callback), mailbox poll budget, per-user + global
outbound email budgets, all env-configurable with documented defaults
(`docs/superpowers/specs/2026-12-30-m7-rate-limits-design.md`,
threat model updated). Fresh-context adversarial review completed —
1 Critical + 2 Important + 5 Minor findings all fixed before merge
(row locks, stale-row pruning, degraded-vs-exhausted budgets).
Still open under M7: MFA options, backup/
retention automation, i18n locales, security review, Publik HQ listing
prep, v0.1.0 release.

Exit: release checklist in PROJECT.md complete; no unverified claims
in listing or README.

## M8 — Real IMAP mailbox integration (done 2026-12-28)

Per-user mailbox connections (Gmail OAuth2 + app password, Outlook
OAuth2-only, generic IMAP TLS-only), production read-only IMAP client
(TLS validation, timeouts, forward-only UIDNEXT cursors, bounded
header-first retrieval), privacy pipeline dropping unlinkable mail on
both mailbox paths, confidence-gated transitions, encrypted
credentials with refresh/rotation/revocation semantics, `/mailbox/`
UI in the frozen design system, read-only Inbound responses review
section. 435 tests passing. OAuth2 + mailbox paths are synthetically
tested, **not live-verified**; the live smoke test remains blocked on
owner authorization + a dedicated test mailbox. Design:
`docs/superpowers/specs/2026-12-28-imap-mailbox-integration-design.md`;
research: `docs/research/m8-imap-research.md`.

Note: the broker-integration work on branch `m6-broker-integration` is
labeled "M6" in CHANGELOG/PROJECT.md (distinct from this roadmap's M6 —
monitoring & dashboard maturity — which remains unstarted). As of
2026-12-29 it is implemented as honest, evidence-backed integrations:
broker-specific email workflows for five brokers with documented email
channels (Serasa Experian, 192.com, Whitepages, Bangladesh Whitepages,
Amar Porichoy) plus a real prepared-manual `web_form` degradation for
CAPTCHA/phone/login-walled brokers; the branch's earlier fabricated
web-form HTTP adapters were removed before merge. Implemented +
synthetically tested + verified against official broker documentation
(`docs/research/m6-broker-procedures.md`); NOT live-verified.

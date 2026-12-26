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
- **M2d — community review:** contribution flow for records/facts with
  tier review (no fact ships above its evidence).

Exit: every shipped record has provenance facts with basis tiers and
checked dates; no unsourced deadlines anywhere.

## M3 — Email removal loop

Compose jurisdiction-aware letters (statutory wording only where
verified), explicit-approve sending via user SMTP, IMAP reply
classification (deleted/no-data/needs-info/use-form/refused/bounced),
deadline reminders and escalation drafts, repeat cadence.
Exit: synthetic-mailbox end-to-end test; sent ≠ deleted enforced.

## M4 — Exposure discovery & verification

Broker-site search adapters for supported public people-search sites,
confirmed vs possible match confidence, re-check verification, reappearance
detection feeding new requests.
Exit: verified-removal requires a recorded re-check; confidence tested.

## M5 — Assisted web forms

Playwright runners per broker with human-in-loop CAPTCHA/identity
steps, drift detection when forms change, community plugin review.
Exit: form runner cannot submit identity documents without explicit
per-broker user opt-in.

## M6 — Monitoring & dashboard maturity

Scheduled monitoring cycles, digests, household/multi-profile management
with permission proofs, accessibility pass (WCAG 2.2 AA target).

## M7 — Hardening & release

Rate limiting, MFA options, backup/retention automation, i18n locales
with real translations, security review, Publik HQ listing preparation
(public repo + release; sign-in module only after its own threat
review), v0.1.0 release.
Exit: release checklist in PROJECT.md complete; no unverified claims
in listing or README.

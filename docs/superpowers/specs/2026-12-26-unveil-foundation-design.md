# Unveil Foundation — Design

Date: 2026-12-26. Status: approved by delegation (project brief §11 grants
engineering autonomy and pre-approval for ordinary implementation; no
routine questions will be escalated).

## Intent and why

Paid removal services prove the workflow people need: find exposures,
submit deletion/opt-out requests per broker and jurisdiction, track
replies against legal deadlines, verify removal, and repeat when data
reappears. Unveil delivers that loop free, open-source, global-first,
self-hostable, without becoming another data broker.

## Goals

- Multi-user web app (hosted + self-hosted equivalent core), encryption
  of identity profiles at rest, per-user isolation.
- Community-maintainable broker registry with per-record provenance.
- Jurisdiction as data (deadlines, citations), never hardcoded US law.
- Removal-request lifecycle separating submission, broker replies,
  broker-claimed removal, and independently verified removal.
- No mandatory paid APIs; solo-maintainable; runs on SQLite alone.

## Non-goals (M1)

Real broker integrations, web-form automation, exposure scanning of live
broker sites, multi-language UI content, Publik module integration,
production security claims.

## Anti-goals

Collecting more identity data than matching requires; sending requests
without explicit user authorization; logging sensitive payloads;
advertising unverified coverage, counts, or security properties.

## Constraints

Synthetic identities only in dev/tests. Tests must run offline without
Docker (verified environment: Python 3.11, no Docker). AGPL-3.0.
Prior-art rules in `docs/research/prior-art-brief.md` bind all choices
derived from existing products.

## Approaches considered

**A. Django monolith (Python), server-rendered + HTMX-ready.**
Batteries included: auth, sessions, CSRF, i18n framework, migrations,
admin. SQLite default → PostgreSQL for hosted scale. Strongest prior
art (optout, invisibilia) is Python. Stdlib SMTP/IMAP; Playwright later.
Trade-off: server-rendered UX ceiling; mitigate with progressive
enhancement, accessibility-first templates.

**B. FastAPI + SPA frontend.** Mirrors invisibilia's backend, but auth,
sessions, CSRF, i18n, and admin become DIY — the largest possible
security surface to hand-roll for the most sensitive data class — plus
two stacks to maintain. Rejected.

**C. Next.js/TypeScript monolith.** One language and native Playwright,
but pulls PostgreSQL/Redis gravity, DIY auth, and heavyweight tooling
for self-hosters; contributor ergonomics fine, ops not. Rejected.

**D. Go single binary (eraser pattern).** Best self-host ergonomics,
but thinner i18n/auth/browser-automation ecosystem and smaller
contributor pool for a global legal-data product. Rejected for M1;
revisit only on evidence.

Premature microservices/distributed workers (OpenOptOut scale) rejected
outright: no independent scaling need exists yet.

## Chosen design (A), parts decided

- One Django project, one app (`core`) for M1; split apps only when a
  boundary earns it.
- Data model: `Broker`, `Jurisdiction`, `IdentityProfile` (AES-GCM
  encrypted payload, versioned keys), `Exposure`, `RemovalRequest`
  (lifecycle state machine), `AuditEvent` (metadata only, redacted).
- Registry and jurisdictions seeded from JSON files with provenance;
  example brokers are fictional `.example` records — no fabricated real
  integrations.
- Background work starts as an in-process tick command (invisibilia
  pattern); a real queue (RQ) is introduced only when hosted load proves
  the need.
- No CDN/fonts/analytics/telemetry: the app must work offline and leak
  nothing to third parties.

## Left to the builder

Exact CSS presentation, tick-loop scheduling details, and M2+ registry
sourcing (each record needs a source and license note before import).

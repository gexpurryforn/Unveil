# M2 — Global Broker Registry: Design

Date: 2026-12-26. Status: M2a (schema + sourced jurisdictions) implemented
with this doc; M2b+ pipeline tasks in `docs/roadmap.md`.

## Intent and why

The registry is Unveil's shared factual backbone. Every record must say
not just *what* is claimed (opt-out URL, privacy email, channels,
jurisdictions) but *how well we know it*. Conflating a broker-submitted
registration, a marketing claim, and a tested removal procedure into one
unqualified record would poison everything downstream (letters, scores,
"verified" claims). M2 therefore makes provenance a first-class,
per-claim structure before populating real records at scale.

## Approaches considered

**A. `BrokerFact` rows (chosen).** One row per claim: `field_name`,
`basis`, `summary`, `source_url`, `source_license`, `checked_at`.
Basis tiers: `verified` (checked against a primary source this cycle),
`sourced` (taken from the cited source, not re-tested), `inferred`
(reasoned, not stated by the source), `unknown` (explicitly not
established). Queries and the detail page can group by tier;
re-import replaces facts only when a file supplies them.
Trade-off: more rows and importer complexity than a blob — justified
because tier discipline is the product's core honesty mechanism.

**B. JSON `claims` blob on Broker.** Cheaper migration, but tiers become
unqueryable strings inside JSON; review tooling (M6) would have to parse
blobs. Rejected.

**C. Single broker-level verification tier.** Simplest, but a broker can
have a verified identity and an unknown removal procedure simultaneously;
one label lies in one direction or the other. Rejected.

## Binding rules

- No invented rights, deadlines, eligibility, or opt-out procedures.
  Unsourced ⇒ `deadline_days: null` / basis `unknown`, stated plainly.
- Creating a broker requires provenance (`source_url` +
  `source_license`); partial updates preserve absent fields and facts.
- Registration facts (e.g. CPPA filings) are `sourced` at best: they
  prove the broker filed them, not that its opt-out works. Procedure
  effectiveness stays `unknown` until tested through real requests (M3+).
- Optery's open directory is **CC BY-NC-SA 4.0** — incompatible with an
  AGPL registry (NonCommercial + ShareAlike). Do not import it. Its
  broker *names* may seed an independent-verification queue only, with
  facts obtained from primary/official sources and recorded as such.
- URLs are http/https only (registry validation + template guard).

## Jurisdictions adopted in M2a (`data/jurisdictions.json`)

Sourced deadlines (details + citations in `docs/research/m2-sources.md`):
EU 30 (+60), GB 30 (+60), US-CA 45 (+45), CA 30 (+30, access
deadline — PIPEDA has no GDPR-style deletion right), BR 15, AU 30,
KR 10 (secondary-sourced; confirm vs KLRI text in M2b).
Still null, honestly: IN (phased DPDP rules), BD (draft law), JP
(unsourced), NZ (**20 working days** — calendar-day field must not
absorb it; working-day support is an M2b schema decision).

## Left to the builder (M2b decisions)

- CPPA CSV column mapping (inspect the official header row first;
  columns L–U/Z ranges are documented on the CPPA page) and the
  management command that imports it with `sourced` facts.
- Whether `Jurisdiction` gains `deadline_unit` (calendar/working days)
  or a business-day calendar per jurisdiction (public holidays differ).
- VT/TX/OR registry ingestion formats (online lookups vs downloads).

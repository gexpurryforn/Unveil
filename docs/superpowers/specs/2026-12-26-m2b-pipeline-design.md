# M2b — CPPA Pipeline, Freshness, Deadline Units: Design

Date: 2026-12-26. Status: implemented and validated against the real
official CPPA file (625 rows; dry-run predicted 625, import created
625, re-import updated 625 — zero duplicates). The imported dataset
lives only in the local gitignored dev DB; committing a snapshot
awaits a republication-terms check (see Open questions).

## CPPA transform (`core/cpparegistry.py`, `import_cppa` command)

Official source inspected directly: `registry.csv` from
https://cppa.ca.gov/data_broker_registry/ (625 rows, ~79 columns).
Mapping (all facts basis=`sourced`, checked_at = snapshot date):

- Broker ID + name → slug (name slug; collisions suffix `-<Broker ID>`)
- Primary contact email → `privacy_email` **only if** a single valid
  address (invalid/multiple → blank, no claim made)
- CA-rights page URL → `opt_out_url` fact (http/https only; the
  broker's primary website is never substituted)
- Collection categories, regulated frameworks (FCRA/GLBA/IIPPA/CMIA/
  HIPAA), DBA, and self-reported 2024 delete-request metrics → facts
- Street address/phone from the filing: **not imported** (minimization)

Distinct-concepts rule enforced by construction: `removal_channels`
and `regions` stay empty and `category` stays `other` — a CPPA filing
proves registration, not operating regions, channels, or that deletion
works. Verified on real output: 625 brokers, 493 rights URLs,
**0 channels inferred**, 2,858 facts.

Atomicity preserved: transform errors abort before any write; the
payload import reuses the transactional JSON importer; `--dry-run`
validates inside a rolled-back transaction.

## Freshness / review tracking

`next_review_at` added to Broker and Jurisdiction (optional in JSON
imports, preserved on partial updates like all fields). CPPA imports
set it to checked_at + 365 days (annual January filing cycle).
`core.registry.review_status(date)` buckets records as
unknown/current/due_today/overdue for future dashboards and CI checks.

## Deadline units

`Jurisdiction.deadline_unit` ∈ {calendar, working}. `compute_deadline`
adds Mon–Fri business days for `working` (request day excluded),
timedelta days otherwise. NZ is now modeled faithfully: 20 working
days. **Limitation:** public holidays are not modeled — computed
working-day deadlines can differ from legal ones around holidays;
per-jurisdiction holiday calendars are future work, flagged in the
seed notes. Unknown/unsourced deadlines remain `None` (JP/IN/BD).

## Primary-source confirmations (2026-12-26)

- BR: planalto.gov.br official LGPD text, Art. 19 II — 15 days. Basis
  upgraded to verified; citation switched to planalto.
- KR: law.go.kr/KLRI PIPA Art. 35(3) (period by Presidential Decree) +
  KLRI Enforcement Decree Art. 41(4) ("means 10 days"). Basis upgraded
  to verified (unofficial translation caveat noted in seed).

## Open questions

1. Republication terms for committing a CPPA snapshot to the repo
   (ca.gov conditions of use) — dataset stays local until checked.
2. Working-day holiday calendars per jurisdiction.
3. JP APPI periods by request type; IN DPDP rule commencement;
   BD enacted-law status (all still honestly null).
4. VT/TX/OR ingestion formats (M2c).

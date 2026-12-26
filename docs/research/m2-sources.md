# M2 source research — jurisdictions, registries, licensing

Compiled 2026-12-26 following the `research-existing-projects` skill.
Basis labels: **verified** = official text/guidance read this session;
**sourced** = reputable secondary consistently citing the official text;
**unknown** = not established in this pass. Nothing below upgrades a
secondary claim to verified.

## Jurisdiction deadlines adopted (seed: `data/jurisdictions.json`)

| Code | Deadline adopted | Basis | Source |
|---|---|---|---|
| EU | 30 days (+60 ext.) | sourced | GDPR/CCPA comparison literature (M1 research) |
| GB | 30 days (+60 ext.) | verified | ICO subject-access guide (official): respond without undue delay, within one month; +2 months complex. https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/subject-access-requests/a-guide-to-subject-access/ |
| US-CA | 45 days (+45 ext.) | verified | California AG CCPA page (official) |
| CA | 30 days (+30 ext.) | verified | OPC PIPEDA Principle 4.9 page (official): no later than 30 days; max 30 more with notice. Access deadline only — not a deletion right. |
| BR | 15 days | verified | LGPD Lei 13.709/2018 Art. 19, II — official planalto.gov.br text read directly 2026-12-26 ("no prazo de até 15 (quinze) dias"). |
| AU | 30 days | verified (guidance) | OAIC APP 12 guidelines (official): agencies 30 days statutory; organisations reasonable period, generally ≤30 calendar days. |
| KR | 10 days | verified | PIPA Art. 35(3) official KLRI English rendering (law.go.kr): period prescribed by Presidential Decree; Enforcement Decree Art. 41(4) (KLRI): "means 10 days". Read 2026-12-26; unofficial translation caveat noted. |
| NZ | 20 working days (`deadline_unit=working`) | verified | Privacy Act 2020 via legislation.govt.nz + privacy.org.nz (official): respond ASAP, ≤20 working days, extensions by notice. Mon–Fri counting; public holidays unmodeled (documented limitation). |
| IN | null | sourced | DPDP Act 2023 + Rules notified Nov 2025 (PIB); phased — per-rule sourcing pending. |
| BD | null | sourced | Atlantic Council brief: comprehensive law still draft-stage. |
| JP | null | unknown | APPI deadline not sourced this pass (PPC official text pending). |

## Broker-registry availability by jurisdiction

- **US-CA**: official CPPA registry with downloadable CSVs (current +
  2024/2025 archives) at https://cppa.ca.gov/data_broker_registry/
  (page verified 2026-12-26; brokers filing for 2025 activity).
  Registration responses include contact + collection/sale categories.
  → M2b import pipeline source #1 (basis: sourced).
- **US-VT/TX/OR**: registration regimes exist (VT since 2019; TX/OR
  2023 laws) per EFF + law-firm analyses (sourced). Downloadable-list
  availability varies (CA-style CSV vs online lookup) — verify per state
  in M2b before promising ingestion.
- **UK/EU/CA/AU/NZ/BR/IN/BD/JP/KR**: no broker-specific official registry
  identified in this pass. Brokers there are sourced individually from
  primary pages (basis per claim). (ICO's fee register is a general
  controller register, not a broker registry — verify scope in M2b.)

## Licensing resolution: Optery directory

`github.com/optery/optery-data-brokers-directory` LICENSE.md (read
2026-12-26): **CC BY-NC-SA 4.0** (Optery, Inc.). NonCommercial bars
commercial-purpose reuse and ShareAlike would force CC terms onto
derivatives — both incompatible with Unveil's AGPL-3.0 registry.
**Decision: do not import Optery data.** Broker names may form an
independent-verification queue only; facts must come from primary or
official sources with their own provenance recorded.

## Open questions carried into M2b

1. NZ working-day modeling: `deadline_unit` vs per-jurisdiction holiday
   calendars. Affects `compute_deadline` (calendar `timedelta` today).
2. CPPA CSV exact columns/encodings and update cadence (annual filing
   each January; page last updated 10/30/2026).
3. KR/BR confirmation against official texts (KLRI EN; planalto.gov.br).
4. JP APPI response periods by request type (PPC guidance).
5. IN DPDP Rules 2025 commencement specifics per right (MeitY).
6. BD enacted-law status re-check (draft as of sources found).

## M2b confirmations (2026-12-26)

- **BR verified**: planalto.gov.br official LGPD text read directly —
  Art. 19, II: access statement "no prazo de até 15 (quinze) dias".
  Seed citation switched from translation sites to planalto.
- **KR verified**: law.go.kr KLRI English PIPA Art. 35(3) (period
  prescribed by Presidential Decree) + KLRI Enforcement Decree
  Art. 41(4) ("means 10 days"). English renderings are unofficial
  translations; Korean text is authoritative.
- **NZ modeled**: `deadline_unit=working`, 20 days; Mon–Fri counting,
  public holidays explicitly unmodeled (limitation in seed notes).
- **CPPA pipeline validated on the real file**: official `registry.csv`
  downloaded and inspected (625 rows, ~79 cols). Dry-run predicted
  625; import created 625 brokers / 2,858 facts; 493 with usable
  CA-rights URLs; **0 removal channels inferred**; second import
  updated 625 (idempotent). Dataset kept in the local gitignored DB
  only — republication terms for committing a snapshot still open
  (ca.gov conditions of use to check before any data release).

## M2c state registries — VT / TX / OR (researched 2026-12-26)

Primary inspection outcome: **no confirmed free bulk download** for
any of the three from server-side inspection this session. Pipelines
are therefore operator-export based (official portal export → CSV →
`import_state_registry`), never scraping of CAPTCHA/login systems.

- **Vermont** — Secretary of State, Business Services Division.
  Official landing: https://sos.vermont.gov/corporations/other-services/data-brokers/
  Search: https://bizfilings.vermont.gov/databrokersearch/Search
  (fields observed in search snippets: Data Broker Name, Record
  Number, Physical Address, Filing Status). Third-party trackers
  (Dec 2026) report the search is CAPTCHA-gated and bulk data is a
  paid/login sale — *sourced, tracker-reported*, not re-verified by
  bot-defeating interaction (deliberately not attempted).
- **Texas** — Secretary of State, Business & Commerce Code ch. 510.
  Official portal: https://texas-sos.appianportalsgov.com/data-broker-registry
  (Appian JS application; server response is a 2.5 KB shell — export
  affordance is client-side; secondary reporting describes an export
  button). Operator exports through the portal UI.
- **Oregon** — Division of Financial Regulation (DCBS), HB 2052.
  Official page: https://dfr.oregon.gov/business/licensing/data-broker-registry/pages/index.aspx
  (fetched directly: $600/yr registration, expires Dec 31; brokers file
  a <600-char opt-out-methods narrative that the division publishes).
  License verification: ordcbs.mylicense.com (postback search;
  licensee-download existence is secondary-reported). The published
  narrative is imported as an `opt_out_narrative` fact, never as a
  tested channel.

Licensing for all three: state public-registry records; per-state
republication terms to recheck before committing any snapshot (same
rule as CPPA). Alpha ships pipelines + procedures, not datasets.

Per-jurisdiction record population (UK/EU/CA/AU/NZ/BR/IN/BD/JP/KR):
no official broker registries exist there (M2a finding); records must
come from individual primary pages with per-claim facts. No new real
records were added in M2c — that population work is tracked as
continuing M2c/M2d community sourcing with the importer above.

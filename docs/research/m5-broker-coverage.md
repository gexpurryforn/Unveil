# M5 Broker Coverage Research (2026-12-27)

## Summary

Researched broker records added to `data/brokers.researched-global.json`:

| Broker | Jurisdiction | Category | Channel | Basis | Verified? |
|--------|-------------|----------|---------|-------|-----------|
| 192.com | GB | people_search | web_form | verified | Yes (official removal page fetched) |

Previously researched US brokers remain in `data/brokers.researched.json` (Spokeo, BeenVerified, Whitepages, TruthFinder, FastPeopleSearch — all `sourced`/`verified` basis, documented procedures, none live-tested).

## Per-broker provenance

### 192.com (GB)

**What was verified (fetched and read 2026-12-27):**
- Official removal form at `https://www.192.com/c01/new-request`
- Form fields: name(s), postcode, email; confirmation link required
- One form per name+address; up to 5 further inhabitants at same address
- Requests accepted only for the subject or immediate family
- Removal usually effective within 24 hours (per 192.com privacy/help pages)
- Suppression file kept to prevent re-listing

**What was sourced (stated on official page, not independently tested):**
- Response period: "usually within 24 hours" / "normally 48 hours"
- No identity document required; email confirmation required
- Recurrence: name-and-postcode suppression file

**What could not be checked:**
- Specific contributing data sources (not stated on removal page)
- Whether authorized representatives may submit

**Source:** `https://www.192.com/c01/new-request` (official removal form, fetched 2026-12-27)
**Basis:** `verified` for opt-out URL, submission method, identity verification; `sourced` for response period, recurrence, contribution sources, representative requests.

## Research method

- Primary sources only: official broker opt-out/privacy pages
- No third-party directories (Optery/optout datasets excluded due to CC BY-NC-SA license conflict with AGPL)
- No invented procedures, deadlines, or channels
- No live submissions made (all procedures documented, not tested by Unveil)
- Today's date for checked_at/last_verified_at: 2026-12-27; next_review_at: 2027-06-27

## Outstanding jurisdictions

The following target jurisdictions yielded no primary-source broker records in this session:
- EU (beyond country-specific research), AU, NZ, JP, KR, BR, IN, BD

These remain open research items. Per the M5 architecture, no records are invented to fill gaps; a small reliable directory is preferable to a large thin one.

## Staged research (pending owner review)

`data/brokers.researched-brinbd.json` contains 6 additional records (Serasa Experian, Jusbrasil [BR]; Truecaller, Justdial [IN]; Bangladesh Whitepages, Amar Porichoy [BD]) produced by a research agent that was cut off before completion. All records have source URLs and licenses, but they have **not been independently verified** and are **not wired into import_seed**. They require owner review against primary sources before import.


## Acceptance

No researched broker record enters production seed data until owner review and approval. `data/brokers.researched-global.json` is staged for import but not yet wired into `import_seed` pending review.

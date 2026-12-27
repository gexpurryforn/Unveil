# Prior-Art Brief — M4 Discovery Architecture

Compiled 2026-12-27 following the research-existing-projects skill.

## Inspirations inspected

Commercial/closed-source (no code access — behavior from product pages/docs):
- DNA Web (dnaweb.ai) — exposure discovery platform
- IntelFetch (intelfetch.net) — security-team search tools
- Data Knight (data-knight.io) — digital footprint audit
- OpenArchive (openarchivex.net) — OSINT search engine aggregator

Open source (repos read on GitHub this session):
- Sachin0091/osint-digital-footprint-tracker — local OSINT aggregator (username/email/phone/image)
- PeterPotter1980/FindMe — 15 scan modules, auto-pivot, graded dossier (Confirmed/Corroborated/Unverified), removal letters
- RanaKhan77/Exposure-Check-OSINT — keyless source exposure checker (breaches, infostealer logs, COMB, HIBP k-anonymity, 200-platform username grid), Apache-2.0
- henkas/Glasshaus — self-hostable personal exposure scanner, provenance-backed report
- ATSDopi/The-Eye — 6800+ site username scan, zero paid APIs, modules for email/breach/domain/ip/phone/address/crypto
- OxHsn/Sradarosint — multi-engine OSINT investigation console, identity graph, breach analysis, local dumps
- Codex-Crusader/digital-footprint-cleaner — find and erase digital footprint (Python/Flask)
- KatrielMoses/MailAccess — email OSINT, 82 modules, 5300+ platforms

## Sources

- HIBP API v3 docs: https://haveibeenpwned.com/api/v3 — breachedAccount by email (paid key), k-anonymity by SHA-1 prefix (Pro/High RPM), sensitive/retired breaches excluded, rate-limited by tier
- DNA Web exposure discovery: https://dnaweb.ai/platform/exposure-discovery — identifier-led search, parallel providers, specialist review, categorized findings
- IntelFetch data subjects: https://www.intelfetch.net/data-subjects — identifier → search backend + data providers
- Data Knight data sources: https://data-knight.io/en/how-it-works/data-sources — public web, brokers, breaches, dark web; name matching; seven discovery areas
- OpenArchive OSINT categories: https://openarchivex.net/blog/en/osint-search-engine — breach search engines side-by-side comparison; four-stage pipeline (ingest, normalise, index, search)
- GitHub repos listed above (read via GitHub pages this session)

## How it works (per project)

### Have I Been Pwned — observed via API docs
- Core product: search an email address against known data breaches; returns list of breaches (name, date, domain, data classes).
- Two access modes: direct (full email in URL, disclosed to HIBP, logged) and k-anonymity (first 6 chars of SHA-1 hash of normalized email sent; matching done locally; unrelated results must be discarded immediately, not stored/analyzed).
- Authentication: paid API key (hibp-api-key header) + User-Agent for email/domain/paste/stealer-log search; breach catalogue and data-class endpoints free.
- Rate-limited by subscription tier (Core 10 RPM → Pro 1000 RPM → High RPM 12000 RPM).
- Sensitive and retired breaches never returned by public email search; 404 ≠ never breached.
- Test key available against hibp-integration-tests.com domain.

### DNA Web — observed via product page
- Identifier-led search: name, email, phone, username, domain — "whichever you have permission to search."
- Providers run in parallel (search engines, news, review platforms, forums, social sources, registries), each logged with its own status.
- A specialist reviews results: duplicate and unrelated matches filtered before anything reaches the list.
- Findings categorized into five exposure categories (personal-data exposure, false/impersonating content, policy breaches, security exposure, etc.).
- Explicitly states what it is NOT — never asserts unverified content as fact.

### IntelFetch — observed via data-subjects page
- Customer enters identifier (email, phone, username, name, domain); tools ask search backend + data providers what they hold on it.
- Results can contain emails, names, phones, addresses, DOB, passwords, IPs, social profiles, etc.

### Data Knight — observed via data-sources page
- Seven discovery areas: public search results, social visibility, associated usernames/accounts, image matches, available breach records, people-search/broker exposure, public/professional records.
- Cross-checks public web, data brokers, known data breaches, dark web.
- "Discovery collects candidates. Deciding which of them are true comes later."

### OpenArchive — observed via blog
- Data breach search engines four-stage pipeline: ingest (collect dumps/logs/combolists), normalise (parse into common fields), index (fast lookup by any field), search.
- Source types: service breach, combolist, paste, infostealer log, scraped dataset, leak site dump — each with strength/weakness.
- Side-by-side comparison of discovery categories (device/infrastructure, username/people, breach notification, breach record search, aggregator, archive, code) with what each indexes and its main limit.

### Open source repos — observed via GitHub READMEs
- osint-digital-footprint-tracker: module table with "what's checked / free? / reliability" — each entry tagged high/medium/low confidence based on detection reliability; honest about what it can't do (GitHub behind DataDome → "inconclusive" rather than bypass).
- FindMe: 15 scan modules, auto-pivot (searches what it finds round after round), every finding graded Confirmed/Corroborated/Unverified, profile/exposure risk/timeline/connection graph, removal letters with tracker, free API keys optional.
- Exposure-Check-OSINT: 323 keyless checks across 26 source lanes; parallel fan-out; one honest card per source with severity badges and per-source evidence; exposure score that never fakes a pass.
- Glasshaus: self-hostable personal exposure scanner; provenance-backed exposure report; tells you how to reduce exposure.
- The-Eye: 6800+ site scan, zero paid APIs, zero accounts; dossier creator.
- Sradarosint: unified investigation console; identity graph; auditable scores; local dumps search read-only; optional open-web mentions separate.
- digital-footprint-cleaner: multi-pass search plan (name variants, location-scoped, site-scoped, public-record sweeps); Quick/Standard/Deep.
- MailAccess: 82 modules check 5300+ platforms; every finding says how it was found and how sure.

## Adopt / Adapt / Avoid

Adopt:
- Identifier-led search (name, email, phone, username, domain) as the discovery input model.
- Parallel provider execution with per-source status logging (DNA Web pattern) — every source logged whether reachable or not, so nothing is implied that wasn't actually checked.
- Candidate discovery first, verification second (Data Knight: "Discovery collects candidates. Deciding which of them are true comes later.") — never present unverified match as confirmed.
- Confidence grading per finding (high/medium/low or Confirmed/Corroborated/Unverified) based on detection reliability, not on hoping.
- Provenance per finding — every result says how it was found and from which source (MailAccess pattern).
- Duplicate handling and unrelated-match filtering before results reach the user (DNA Web specialist-review step, automated equivalent).
- K-anonymity for breach lookups (HIBP pattern: send hash prefix, match locally, discard unrelated) — privacy-preserving, never send raw identity to a third party for discovery.
- Auto-pivot chain with depth limit (FindMe pattern) — searches what it finds, round after round, bounded to prevent runaway.
- Removal letters from inside the app with tracker (FindMe) — link discovery findings to removal workflows.
- Honest limitations: report "inconclusive" rather than bypass bot detection (osint-digital-footprint-tracker pattern).

Adapt:
- HIBP is paid + discloses email directly in default mode → Unveil should prefer keyless sources and treat HIBP as an optional, user-configured, k-anonymity-only integration (never default, never send raw email without explicit consent).
- Open-source tools that scrape 200–6000+ sites → Unveil should not scrape people-search/broker sites at scale (CAPTCHA, terms, legal); instead use documented removal channels (M3) and public/official sources only.

Avoid:
- Unauthorized scraping of broker/people-search sites (CAPTCHA, access control, terms of service).
- Sending raw identity (email/phone/name) to arbitrary external search services as default.
- Presenting unverified matches as confirmed (every tool's #1 failure mode per research).
- Paid API keys as default dependency (violates free/no-paid-API principle); optional only.
- Storing unrelated k-anonymity match results (HIBP terms require immediate discard).

## License & copying limits

- All open-source repos listed are MIT/Apache-2.0 or similar permissive — patterns may be adapted with attribution; no code copied wholesale.
- HIBP API requires paid subscription key — optional integration only, never mandatory.
- Commercial services (DNA Web, IntelFetch, Data Knight) — factual observations only; no code/design copy.

## Open questions

1. Which discovery sources to ship enabled by default (keyless only vs optional API-key)?
2. Storage limit for discovery candidate records (avoid accumulating unverified data)?
3. Pivot depth limit to prevent runaway scans?
4. Which identifier types to support at M4 launch (email/phone/username/name subset)?
5. How to surface discovery findings in the website UI (Phase 4)?

## Recommended next design step

Build M4 discovery architecture: identifier model, source adapter interface (parallel execution, per-source status, confidence grading, provenance), keyless breach check (HIBP k-anonymity, optional), candidate store with provenance, and UI spec link to Phase 4. See design doc.

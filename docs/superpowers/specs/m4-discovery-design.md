# M4 — Discovery Architecture: Design

Date: 2026-12-27. Status: design proposed (engineering autonomy delegated by project brief §11; no routine questions escalated). Implements Phase 2 of the post-release objective.

## Intent and why

Discovery is the first half of Unveil's loop: given a user's identity identifiers, find where their information may be exposed, distinguish confirmed matches from possible matches, record evidence and provenance, assign transparent confidence, and link findings to removal workflows. M3a built the submission channel; M4 builds the discovery side so users can act on real findings rather than guesses.

Discovery collects candidates; verification decides which are true. Unveil must never present an unverified match as confirmed, must never send identity information to arbitrary external search services, and must avoid unauthorized scraping or access-control bypass. Synthetic data and mock providers only during development.

## Goals

- Identifier-led discovery: user supplies name/email/phone/username they authorize Unveil to check.
- Per-source candidate findings with provenance (how found, from which source, when) and transparent confidence (verified/corroborated/unverified).
- Duplicate handling across sources; no unverified match presented as confirmed.
- Link each finding to the corresponding broker removal workflow (M3a channel).
- Re-check support over time; user can review and dismiss inaccurate matches.
- Privacy-preserving: keyless sources by default; HIBP only as optional k-anonymity integration with explicit consent; no raw identity sent to third parties by default; no scraping of access-controlled sites.

## Non-goals (M4)

- Real broker-site scraping at scale (CAPTCHA/terms/legal).
- Mandatory paid API keys (HIBP optional only).
- Presenting a broker's "acknowledgment" as independent verification (M3a already keeps sent ≠ verified).
- Full website frontend (Phase 4 separate); backend endpoints + data model only.

## Anti-goals

- Collecting more identity data than discovery requires.
- Sending user identifiers to external services without explicit consent.
- Treating a data-broker listing as a confirmed match without independent evidence.
- Storing unrelated candidates indefinitely.

## Constraints

- Synthetic identifiers only in dev/tests; no real personal identity data.
- No mandatory paid APIs or commercial infrastructure.
- Self-hostable; runs on SQLite alone.
- Every finding carries provenance; every confidence tier is justified.
- Architecture must not change for M4; discovery reuses existing models (IdentityProfile, RemovalRequest, Broker, BrokerFact) plus new DiscoveryFinding and DiscoveryScan models.

## Approaches considered

**A. Django-native discovery adapters (chosen).**
Python source adapters run in-process, each returning candidate findings with provenance and confidence. Keyless sources enabled by default; HIBP k-anonymity optional behind a user-supplied API key. Parallel execution with per-source status. Reuses Django ORM, existing models, no new infra. Trade-off: scraping-heavy sources are out of scope (by design) — discovery relies on public/official sources and documented broker channels.

**B. External OSINT aggregator integration (e.g., OpenArchive, Sradarosint pattern).**
Rejected: would send user identifiers to third-party services by default, violating the privacy constraint and the "no arbitrary external search services" rule. Could be an optional user-configured integration later, but not M4.

**C. Scrape 200–6000+ people-search sites (The-Eye, MailAccess pattern).**
Rejected: unauthorized scraping, CAPTCHA/access-control bypass, terms-of-service risk. Discovery instead relies on the M3 broker registry (documented opt-out channels) and public/official sources.

**D. Separate microservice/worker for discovery.**
Rejected: premature complexity (architecture decision stands — tick-loop before any queue; no independent scaling need yet).

## Chosen design (A), parts decided

### New models

`DiscoveryScan` — one scan run:
- identifier_type (email/phone/username/name), identifier_value (hashed/salted at rest like profiles), user FK, status (pending/running/completed/failed), started_at, finished_at, source_count, finding_count.

`DiscoveryFinding` — one candidate finding:
- scan FK, source (string, e.g. "haveibeenpwned", "whitepages", "ct_logs"), source_type (breach/people_search/public_record/social), identifier matched, match_value (what matched, e.g. the breached email), confidence (verified/corroborated/unverified), evidence (redacted summary, never raw identity), source_url, found_at, dismissed (bool), dismissed_at, dismissed_reason, removal_request FK (optional link to M3 request).

### Domain logic (pure, testable without web layer)

`core/discovery/engine.py`:
- `DiscoveryEngine` runs adapters in parallel (ThreadPoolExecutor, bounded), collects findings, deduplicates by (source, match_value), writes DiscoveryScan + DiscoveryFinding rows, returns summary.
- Adapters are pure functions: `adapter(identifier) -> list[FindingDraft]`; engine handles persistence, dedup, audit.

`core/discovery/adapters/__init__.py` — adapter registry:
- `breach_adapter` — HIBP k-anonymity (optional, requires UNVEIL_HIBP_API_KEY; otherwise skipped with status "skipped: no key").
- `public_record_adapter` — placeholder for public-record sources (keyless, returns unverified candidates).
- `broker_registry_adapter` — links to M3 Broker records with submission channels (turns a registry match into a removal candidate, confidence "sourced").

### Confidence tiers (from research)
- `verified`: independently confirmed (e.g., breach record contains the identifier; re-checked).
- `corroborated`: two or more independent sources agree.
- `unverified`: single source, candidate only — never presented as confirmed.

### Data minimization
- Identifier values stored encrypted at rest (AES-GCM, same vault as IdentityProfile, bound to user via AAD).
- Evidence field stores redacted summaries only; raw match content trimmed.
- Unrelated k-anonymity matches discarded immediately (HIBP terms); never stored.

### Views/API (Phase 4 builds the frontend; M4 builds backend endpoints)
- `POST /discovery/scan/` — start a scan (authenticated user).
- `GET /discovery/scan/<id>/` — scan status + findings.
- `POST /discovery/finding/<id>/dismiss/` — user dismisses a finding.
- `GET /discovery/finding/<id>/remove/` — link to M3 removal channel (creates RemovalRequest DRAFT).

### What's left to the builder (Phase 4/5)
- Website frontend for scan initiation and finding review.
- Additional source adapters (public records, CT logs, etc.) as research validates them.
- Scheduled re-checks (M6 monitoring).
- HIBP key configuration UI.

## Left to the builder

Exact adapter roster beyond HIBP + broker registry; public-record source selection requires per-jurisdiction research (M2c ongoing). Frontend in Phase 4.

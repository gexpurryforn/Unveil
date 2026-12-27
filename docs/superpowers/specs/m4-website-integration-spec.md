# M4 — Website Integration Spec: Discovery → Removal

Date: 2026-12-27. Status: spec (backend endpoints implemented in M4a-4c; frontend deferred to Phase 4).

This spec defines how the discovery backend connects to the user-facing website. It is a contract for Phase 4 frontend work; no frontend code is written here.

## Users & journeys

### Journey 1: Run a discovery scan
1. User is signed in.
2. User opens the scan page, chooses an identifier type (email/phone/username/name) and enters the identifier value.
3. Website POSTs to `POST /discovery/scan/` with `{identifier_type, identifier_value}`.
4. Backend runs adapters in parallel, returns `201` with scan id + status `completed` (synchronous execution) + counts.
5. Website polls or redirects to the scan detail page.

### Journey 2: Review findings
1. User opens `GET /discovery/scan/<id>/`.
2. Backend returns scan summary + findings array. Each finding has:
   - source / source_type (e.g. broker-registry / people_search)
   - identifier_matched / match_value (what matched, never raw identity)
   - confidence (verified / corroborated / unverified / sourced)
   - evidence (redacted summary)
   - source_url (http/https only)
   - dismissed flag
3. Website renders findings grouped by confidence, with `unverified` findings clearly labelled as candidates, never as confirmed removals.

### Journey 3: Dismiss an inaccurate match
1. User clicks "dismiss" on a finding.
2. Website POSTs to `POST /discovery/finding/<id>/dismiss/` with `{reason}`.
3. Backend marks finding dismissed + dismissed_at + dismissed_reason.
4. Finding no longer appears in active findings.

### Journey 4: Link a finding to removal
1. User clicks "request removal" on a finding that links to a broker with an email channel.
2. Website GETs `GET /discovery/finding/<id>/remove-link/` (planned; not yet implemented in M4a — returns broker channel info).
3. Website creates a `RemovalRequest` DRAFT via the M3 lifecycle (profile + broker + jurisdiction), then routes user to the M3 approval flow (`send_removal --approve-request --confirm`).
4. Nothing is sent without explicit user approval; "sent" never means "removed".

## Endpoint contract

| Endpoint | Method | Auth | Request | Response |
|---|---|---|---|---|
| `/discovery/scan/` | POST | session | `{identifier_type, identifier_value}` | `{id, identifier_type, status, source_count, finding_count, started_at}` 201 |
| `/discovery/scan/<id>/` | GET | session, owner | — | `{id, identifier_type, status, source_count, finding_count, started_at, finished_at, findings:[...]}` 200 |
| `/discovery/finding/<id>/dismiss/` | POST | session, owner | `{reason}` | `{id, dismissed}` 200 |

All endpoints return 403 if unauthenticated, 404 if the resource doesn't belong to the requesting user.

## Auth / session requirements

- All discovery endpoints are `@login_required`.
- Scans and findings are owner-scoped (`scan__user=request.user`, `scan.user=request.user`).
- Sessions use Django's secure/HttpOnly cookie flags in production (already configured in `unveil/settings.py`).
- No discovery endpoint is accessible without authentication.

## Dashboard data requirements

- Scan list: user's recent scans (id, identifier_type, status, finding_count, started_at).
- Finding list: per-scan findings with confidence tier, source, dismissal state.
- Dismissed findings are excluded from active counts but retained for audit.

## Identity-profile interactions

- Discovery uses identifiers from the user's `IdentityProfile` (encrypted at rest, AES-GCM, user-bound AAD). The website lets the user select which profile identifier to scan, or enter a new one.
- Identifier values are stored hashed (SHA-256) on `DiscoveryScan.identifier_value_hash`; never plaintext.
- Evidence field on findings contains redacted summaries only — no raw profile payloads.

## Broker directory interactions

- `BrokerRegistryAdapter` turns registry records with `submission_channels` into `sourced` findings.
- A finding linked to a broker with an email `submission_channels` entry can be routed to M3: create `RemovalRequest` (DRAFT) with profile + broker + jurisdiction, then the user approves via `send_removal --approve-request --confirm`.
- Brokers without an email channel are findings only (no removal link) until the M5 web-form channel exists.

## Security & privacy

- No raw identifier is sent to external services by default.
- HIBP breach lookup is optional (`UNVEIL_HIBP_API_KEY`), k-anonymity only (first 6 hex chars of SHA-1 hash sent; full hash never transmitted).
- No scraping of access-controlled/broker sites.
- All finding evidence is redacted (ids/slugs/states/counts only).
- Unrelated k-anonymity match suffixes are discarded immediately, never stored.

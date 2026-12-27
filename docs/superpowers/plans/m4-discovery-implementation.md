# Unveil M4 Discovery Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (execution method pre-supplied by project brief §11: autonomous native execution). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Discovery architecture — identifier-led candidate discovery with provenance, confidence grading, duplicate handling, and removal-workflow linking — plus removal-verification lifecycle states and backend endpoints for the website.

**Architecture:** Django-native discovery adapters (in-process, parallel, keyless-by-default); new DiscoveryScan/DiscoveryFinding models; encrypted identifier storage; removal-request state evidence; backend endpoints for scan/finding management. Frontend deferred to Phase 4.

**Tech Stack:** Python 3.11, Django 5.2, cryptography (AES-GCM), SQLite/PostgreSQL, ThreadPoolExecutor.

**Spec:** docs/superpowers/specs/m4-discovery-design.md

## Global Constraints

- Synthetic identifiers only in dev/tests; no real personal identity data.
- No mandatory paid APIs; HIBP optional key only (UNVEIL_HIBP_API_KEY).
- No scraping of access-controlled/broker sites.
- Every finding carries provenance + confidence; unverified never presented as confirmed.
- Encrypted identifier storage (AES-GCM, user-bound AAD).
- AGPL-3.0; deps pinned; no new mandatory dependencies.

## Review Focus

- Identifier value leaked in logs/errors/audit metadata (expect: redacted/never logged).
- Unverified finding presented as confirmed (expect: confidence tier enforced in queries/serializers).
- HIBP raw email sent to third party (expect: k-anonymity prefix only, skipped without key).
- Duplicate findings across sources not deduped (expect: dedup by source+match_value).
- Identifier stored plaintext (expect: AES-GCM encryption at rest).

---

### Task 1: Discovery models + migrations

**Files:**
- Create: `core/migrations/0010_discoveryscan_discoveryfinding.py` (via makemigrations)
- Modify: `core/models.py`
- Test: `core/tests/test_discovery_models.py`

**Interfaces:**
- Consumes: none (new models).
- Produces: `DiscoveryScan` (identifier_type, identifier_value_hash, user, status, started_at, finished_at, source_count, finding_count) and `DiscoveryFinding` (scan, source, source_type, identifier_matched, match_value, confidence, evidence, source_url, found_at, dismissed, dismissed_at, dismissed_reason, removal_request FK). Identifier value encrypted at rest via existing vault (AES-GCM, user-bound AAD). DiscoveryFinding.confidence choices: verified/corroborated/unverified.

- [ ] Step 1: Write failing test — DiscoveryScan/DiscoveryFinding creation, confidence choices, scan status transitions, finding-dismissal
- [ ] Step 2: Run `.venv\Scripts\python manage.py test core.tests.test_discovery_models` — expect FAIL (models missing)
- [ ] Step 3: `makemigrations`, implement models
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

### Task 2: Discovery engine + adapters (breach + broker registry)

**Files:**
- Create: `core/discovery/__init__.py`, `core/discovery/engine.py`, `core/discovery/adapters/__init__.py`, `core/discovery/adapters/breach.py`, `core/discovery/adapters/broker.py`
- Modify: `core/models.py` (no change expected), `core/discovery/adapters/breach.py` reads `UNVEIL_HIBP_API_KEY`
- Test: `core/tests/test_discovery_engine.py`

**Interfaces:**
- Consumes: Task 1 models; `UNVEIL_HIBP_API_KEY` env (optional).
- Produces: `DiscoveryEngine.run(user, identifier_type, identifier_value) -> DiscoveryScan`; `FindingDraft(source, source_type, identifier_matched, match_value, confidence, evidence, source_url)`. Breach adapter: k-anonymity SHA-1 prefix only (first 6 chars), skips gracefully without key. Broker adapter: returns findings from Broker records with submission_channels (confidence "sourced"). Dedup by (source, match_value). Parallel execution via ThreadPoolExecutor; each adapter logged with status (completed/skipped/error).

- [ ] Step 1: Write failing test — engine runs adapters in parallel, dedups, writes scan+findings, breach adapter skips without key
- [ ] Step 2: Run test — expect FAIL
- [ ] Step 3: Implement engine + adapters
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

### Task 3: Discovery views + endpoints

**Files:**
- Modify: `core/views.py`, `core/urls.py`
- Create: `core/urls.py` additions, `core/templates/...` (none — API/JSON responses for Phase 4 frontend)
- Test: `core/tests/test_discovery_views.py`

**Interfaces:**
- Consumes: Task 2 engine.
- Produces: `POST /discovery/scan/` (authenticated, starts scan), `GET /discovery/scan/<id>/` (status + findings JSON), `POST /discovery/finding/<id>/dismiss/` (user dismisses), `GET /discovery/finding/<id>/remove-link/` (returns M3 broker channel info for removal workflow). JSON responses. Login-required. Owner-scoped (user can only see own scans).

- [ ] Step 1: Write failing view tests (scan create, status, dismiss, remove-link, owner-scoping, login required)
- [ ] Step 2: Run test — expect FAIL
- [ ] Step 3: Implement views + urls
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

### Task 4: Removal verification lifecycle evidence

**Files:**
- Modify: `core/lifecycle.py`, `core/models.py` (RemovalRequest.evidence JSONField), `core/migrations/0011_*.py`
- Test: `core/tests/test_lifecycle_verification.py`

**Interfaces:**
- Consumes: Task 1 models.
- Produces: `RemovalRequest.evidence` (JSONField, redacted metadata only — ids/slugs/states/counts, never payloads); lifecycle transitions record evidence (acknowledgment → broker response id; verified → re-check record id); states already exist (DRAFT...VERIFIED_REMOVED); `VERIFIED_REMOVED` requires `verified=True` (existing guard). New helper `record_removal_evidence(request, evidence_type, evidence_ref)` records auditable evidence per transition.

- [ ] Step 1: Write failing test — evidence recorded on transition, verified-removal requires evidence, evidence redacted (no raw payload)
- [ ] Step 2: Run test — expect FAIL
- [ ] Step 3: Implement evidence field + recording
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

### Task 5: Website integration spec + backend readiness

**Files:**
- Create: `docs/superpowers/specs/m4-website-integration-spec.md`
- Test: none (spec); validated by view tests in Task 3

**Interfaces:**
- Produces: documented user journeys (scan → findings → review → remove-link), backend endpoint contract (request/response shapes), auth/session requirements (login-required, owner-scoped), dashboard data requirements (scan list, finding list, dismissal), identity-profile interactions (discovery uses profile identifiers), broker directory interactions (finding → broker channel → removal request DRAFT).

- [ ] Step 1: Write spec (user journeys, endpoint contract, data requirements)
- [ ] Step 2: Review spec against implemented views (Task 3) — ensure contract matches
- [ ] Step 3: Commit

### Task 6: Verification gate

- [ ] Step 1: Full suite `.venv\Scripts\python manage.py test core.tests` — expect all PASS, pristine output
- [ ] Step 2: `manage.py check` clean; `makemigrations --check` no changes
- [ ] Step 3: Update PROJECT.md, CHANGELOG.md, docs/roadmap.md
- [ ] Step 4: Commit

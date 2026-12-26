# Unveil M1 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (execution method pre-supplied by project brief §11: autonomous native execution, no permission gates for ordinary tasks). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Runnable Django foundation — encrypted vault, registry, lifecycle state machine, dashboard — with a green offline test suite on SQLite.

**Architecture:** Single Django project, one app (`core`); domain logic in pure modules (`crypto`, `lifecycle`, `registry`, `audit`) tested without the web layer; views stay thin.

**Tech Stack:** Python 3.11, Django 5.2 LTS, cryptography (AES-GCM), dj-database-url, SQLite/PostgreSQL.

**Spec:** `docs/superpowers/specs/2026-12-26-unveil-foundation-design.md`

## Global Constraints

- Synthetic identities only; tests use no network and no real data.
- Never log profile payloads, email bodies, or passwords.
- Deadlines come from `Jurisdiction` rows; unset ⇒ `None`, never guessed.
- `VERIFIED_REMOVED` requires an explicit re-check transition.
- Every model with personal data is owner-scoped; views use login-required.
- AGPL-3.0; deps pinned in `requirements.txt`; no paid APIs.

## Review Focus

- Cross-user profile/request leakage via unscoped querysets (expect: 404/empty, never data).
- Tampered/wrong-key ciphertext raising errors containing plaintext (expect: opaque failure, no leak).
- Shortcut sent→verified without recheck (expect: InvalidTransition).
- Jurisdiction with null deadline producing a fabricated deadline (expect: None + policy next-action).
- Registry re-import duplicating slugs or overwriting provenance silently (expect: update-in-place, counts reported).

---

### Task 1: Project scaffold + health endpoint

**Files:**
- Create: `manage.py`, `unveil/__init__.py`, `unveil/settings.py`, `unveil/urls.py`, `unveil/wsgi.py`, `unveil/asgi.py`, `core/__init__.py`, `core/apps.py`, `core/models.py` (empty app shell), `core/views.py`, `core/urls.py`, `requirements.txt`, `.gitignore`
- Test: `core/tests/test_views.py` (`test_healthz_ok`, `test_dashboard_requires_login`)

**Interfaces:**
- Produces: `GET /healthz/` → `200 "ok"` (no auth, no data); settings read `UNVEIL_SECRET_KEY`, `UNVEIL_MASTER_KEY`, `DATABASE_URL` (default SQLite `db.sqlite3`), `UNVEIL_ENV` (dev key fallback only when `dev`).

- [ ] Step 1: Write failing tests for `/healthz/` and login redirect
- [ ] Step 2: Run `.venv\Scripts\python manage.py test core.tests.test_views` — expect FAIL (no urls/views)
- [ ] Step 3: Implement settings/wsgi/asgi/urls minimal; core app shell
- [ ] Step 4: Run tests — expect PASS
- [ ] Step 5: Commit

### Task 2: Encrypted vault (`core/crypto.py`)

**Files:**
- Create: `core/crypto.py`
- Test: `core/tests/test_crypto.py`

**Interfaces:**
- Produces: `encrypt_text(plaintext: str) -> str` (`v1:<b64 nonce>:<b64 ct>`), `decrypt_text(token: str) -> str`, raises `VaultError` on tamper/wrong key; key from `UNVEIL_MASTER_KEY` (base64 32B) or dev fallback.

- [ ] Step 1: Write failing tests: roundtrip, tamper rejected, wrong key rejected, ciphertext lacks plaintext
- [ ] Step 2: Run — expect FAIL (module missing)
- [ ] Step 3: Implement AESGCM with `os.urandom(12)` nonce
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Commit

### Task 3: Jurisdictions + broker registry

**Files:**
- Create: `core/models.py` additions (`Jurisdiction`, `Broker`), `core/registry.py`, `data/jurisdictions.json`, `data/brokers.example.json`
- Test: `core/tests/test_registry.py`

**Interfaces:**
- Consumes: Task 1 settings/DB.
- Produces: `import_jurisdictions(path: str) -> tuple[int, int]` and `import_brokers(path: str) -> tuple[int, int]` returning (created, updated); raises `RegistryError` on missing required fields or duplicate slug within file. Broker JSON fields: `slug, name, category, regions[], privacy_email, opt_out_url, removal_channels[], requires_identity_document, parent_company, source_url, source_license`.

- [ ] Step 1: Write failing tests: import creates rows; re-import updates not duplicates; bad record raises; example file loads (3 fictional brokers)
- [ ] Step 2: Run — expect FAIL
- [ ] Step 3: Implement models + JSON importers + seed files (GDPR 30d & CCPA 45d cited; others null)
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Commit

### Task 4: Identity profiles, exposures, audit redaction

**Files:**
- Create: model additions in `core/models.py` (`IdentityProfile` with `set_payload(dict)`/`get_payload() -> dict`, `Exposure`), `core/audit.py` (`redact(metadata: dict) -> dict`, `record_event(user, action, target_type, target_id, metadata)`)
- Test: `core/tests/test_models.py`, `core/tests/test_audit.py`

**Interfaces:**
- Consumes: Task 2 crypto.
- Produces: encrypted payload roundtrip through DB; redactor strips keys matching password/secret/token/payload/profile/email_body (case-insensitive).

- [ ] Step 1: Write failing tests: DB stores ciphertext not plaintext; other user's profile invisible via owner-scoped helper `profiles_for(user)`; redactor strips sensitive keys, keeps safe ones
- [ ] Step 2: Run — expect FAIL
- [ ] Step 3: Implement
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Commit

### Task 5: Removal lifecycle + deadlines (`core/lifecycle.py`)

**Files:**
- Create: `core/lifecycle.py`, `RemovalRequest` model in `core/models.py`
- Test: `core/tests/test_lifecycle.py`

**Interfaces:**
- Produces: states `DRAFT, APPROVED, SENT, ACKNOWLEDGED, PROCESSING, NEEDS_USER, DENIED, BROKER_CLAIMS_REMOVED, VERIFIED_REMOVED, REAPPEARED, CLOSED_NO_MATCH, WITHDRAWN`; `ALLOWED_TRANSITIONS: dict[str, frozenset[str]]`; `transition(request, new_state, *, verified=False)` raising `InvalidTransition` (VERIFIED_REMOVED requires `verified=True` and current in {BROKER_CLAIMS_REMOVED, PROCESSING, ACKNOWLEDGED}); `compute_deadline(sent_at, jurisdiction) -> datetime | None`; `is_overdue(request, now) -> bool` (False when deadline None).

- [ ] Step 1: Write failing tests: happy path draft→approved→sent→acknowledged→processing→broker_claims→verified; sent→verified rejected; deadline=None jurisdiction ⇒ compute None and not overdue; GDPR row ⇒ sent+30d
- [ ] Step 2: Run — expect FAIL
- [ ] Step 3: Implement state machine + deadline
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Commit

### Task 6: Views, templates, auth wiring

**Files:**
- Create: `core/views.py` additions (`dashboard`, `broker_list`, `broker_detail`), `core/urls.py` additions, templates `core/templates/core/{base,dashboard,broker_list,broker_detail}.html`, `registration/login.html`, `registration/signup.html` (simple forms)
- Test: extend `core/tests/test_views.py` (dashboard counts for owner only; broker list searchfilter; detail 404 unknown slug)

**Interfaces:**
- Consumes: Tasks 1–5. Produces routes `/` (dashboard, login_required), `/brokers/`, `/brokers/<slug>/`, auth via `django.contrib.auth.urls` plus signup view.

- [ ] Step 1: Write failing view tests
- [ ] Step 2: Run — expect FAIL
- [ ] Step 3: Implement views/templates (inline CSS, no external assets)
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Commit

### Task 7: Self-host scaffold + governance docs

**Files:**
- Create: `Dockerfile`, `docker-compose.yml`, `.env.example`, `README.md`, `SECURITY.md`, `CONTRIBUTING.md`
- Test: none (config/docs); validated by `manage.py check`

**Interfaces:**
- Produces: compose with `app` (+ optional `db` postgres profile); README documents SQLite quickstart and env vars; SECURITY.md disclosure policy.

- [ ] Step 1: `manage.py check` baseline
- [ ] Step 2: Author files
- [ ] Step 3: Run full suite; update PROJECT.md
- [ ] Step 4: Freeze requirements (`pip freeze` filtered), commit

### Task 8: Verification gate

- [ ] Step 1: Full suite `.venv\Scripts\python manage.py test` — expect all PASS, pristine output
- [ ] Step 2: `manage.py check` clean; grep repo for accidental real-data patterns (emails in fixtures are `.example` synthetic)
- [ ] Step 3: Update PROJECT.md completed/outstanding/milestone; final commit

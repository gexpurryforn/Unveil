# Unveil M4d — Website Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Unveil public website and authenticated application — a polished, functional web app connected to the existing Django backend. No mock functionality; every control connects to real models, endpoints, authentication, and data.

**Architecture:** Django server-rendered templates with inline CSS (no new frontend framework, no build step, no CDN). Reuses existing models, views, URLs, and the `send_removal`/`lifecycle.transition`/discovery APIs already implemented in M3a/M4a-4c.

**Tech Stack:** Python 3.11, Django 5.2, Django templates, inline CSS, SQLite/PostgreSQL.

**Spec:** `docs/superpowers/specs/m4-website-integration-spec.md`

## Global Constraints

- Synthetic identifiers only in dev/tests; no real personal identity data.
- No mandatory paid APIs; HIBP optional key only.
- No scraping of access-controlled/broker sites.
- Owner-scoped authorization on every authenticated view.
- CSRF protection on all state-changing forms.
- Secure/HttpOnly cookie flags in production (already in settings).
- No logging of sensitive payloads, email bodies, or passwords.
- Every visible control must connect to real backend behavior.

## Review Focus

- Identifier value leaked in URLs/logs/audit metadata (expect: hashed/redacted only).
- Unverified discovery findings presented as confirmed (expect: confidence tier enforced).
- Removal requests created without explicit approval (expect: DRAFT state required before APPROVED).
- Cross-account access to scans/findings/requests/profiles (expect: owner-scoped queryset on every view).
- Sensitive data in browser storage/console logs/URLs (expect: none).
- CSRF protection on all state-changing forms (expect: `{% csrf_token %}` on every POST form).

---

### Task 1: Design system + base template + CSS

**Files:**
- Create: `core/static/core/css/style.css`
- Modify: `core/templates/core/base.html`
- Modify: `core/templates/core/dashboard.html` (adapt to new base)
- Test: `core/tests/test_views.py` (add template-rendering tests)

**Interfaces:**
- Consumes: none.
- Produces: base template with nav, footer, cards, buttons, inputs, badges, alerts; CSS custom properties for color palette; all existing templates extend base without breakage.

- [ ] Step 1: Write failing test — base template renders with brand, nav, footer; CSS file loads
- [ ] Step 2: Run `.venv\Scripts\python manage.py test core.tests.test_views` — expect FAIL (template missing)
- [ ] Step 3: Create CSS file + base template + update dashboard template
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 2: Public landing page + auth templates

**Files:**
- Create: `core/views.py` addition (`landing_page`), `core/templates/core/landing.html`, `core/templates/registration/password_reset_form.html`, `core/templates/registration/password_reset_done.html`, `core/templates/registration/password_reset_confirm.html`, `core/templates/registration/password_reset_complete.html`
- Modify: `core/urls.py` (add landing URL, auth password_reset URLs), `core/templates/registration/login.html`, `core/templates/registration/signup.html`
- Test: `core/tests/test_views.py` (add landing page, auth page tests)

**Interfaces:**
- Consumes: none (landing page is public).
- Produces: `GET /` returns landing page with branding, problem statement, how-it-works, privacy principles, supported jurisdictions, CTA; login/signup/reset templates match design system.

- [ ] Step 1: Write failing tests — landing page returns 200 with branding; login/signup render with CSRF
- [ ] Step 2: Run test — expect FAIL (views/templates missing)
- [ ] Step 3: Implement views, URLs, templates
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 3: Identity profiles (CRUD)

**Files:**
- Create: `core/views.py` additions (`profile_list`, `profile_create`, `profile_detail`, `profile_update`, `profile_delete`), `core/templates/core/profile_list.html`, `core/templates/core/profile_form.html`, `core/templates/core/profile_detail.html`, `core/templates/core/profile_delete.html`
- Modify: `core/urls.py` (add profile URLs)
- Test: `core/tests/test_views.py` (add profile CRUD tests)

**Interfaces:**
- Consumes: `IdentityProfile` model (Task 0 — already exists), `profiles_for()` helper.
- Produces: owner-scoped CRUD for identity profiles; profile payload stored encrypted (AES-GCM via `set_payload`/`get_payload`); profile detail shows only redacted labels (not plaintext values); forms accept names/aliases/emails/phones/addresses/DOB.

- [ ] Step 1: Write failing tests — profile list shows only owner profiles; create stores encrypted payload; detail shows redacted fields; update changes payload; delete removes profile
- [ ] Step 2: Run test — expect FAIL (views/templates missing)
- [ ] Step 3: Implement views, URLs, templates, forms
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 4: Discovery scan views (HTML)

**Files:**
- Modify: `core/views.py` additions (`scan_create_html`, `scan_detail_html`), `core/urls.py`
- Create: `core/templates/core/scan_form.html`, `core/templates/core/scan_detail.html`
- Test: `core/tests/test_discovery_views.py` (add HTML view tests)

**Interfaces:**
- Consumes: `DiscoveryEngine.run()` (Task 0 — already exists), `DiscoveryScan`, `DiscoveryFinding` models.
- Produces: HTML scan start form (identifier type + value), scan detail page showing findings grouped by confidence tier with evidence and dismissal, dismiss action via POST.

- [ ] Step 1: Write failing tests — scan form renders; scan detail shows findings grouped by confidence; dismiss removes finding from active list
- [ ] Step 2: Run test — expect FAIL (views/templates missing)
- [ ] Step 3: Implement views, URLs, templates
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 5: Broker directory + detail improvements

**Files:**
- Modify: `core/templates/core/broker_list.html`, `core/templates/core/broker_detail.html`
- Test: `core/tests/test_views.py` (add broker directory/detail rendering tests)

**Interfaces:**
- Consumes: `Broker`, `BrokerFact` models (Task 0 — already exist).
- Produces: polished broker directory with search/filter, category badges, region badges; broker detail shows provenance, submission channels, identity-document warning, facts with confidence tiers.

- [ ] Step 1: Write failing tests — broker list shows name/category/regions; detail shows provenance + channels
- [ ] Step 2: Run test — expect FAIL (template updates needed)
- [ ] Step 3: Update templates
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 6: Removal requests (create, detail, authorize)

**Files:**
- Modify: `core/views.py` additions (`removal_request_list`, `removal_request_create`, `removal_request_detail`, `removal_request_authorize`), `core/urls.py`
- Create: `core/templates/core/removal_request_list.html`, `core/templates/core/removal_request_form.html`, `core/templates/core/removal_request_detail.html`, `core/templates/core/removal_request_authorize.html`
- Test: `core/tests/test_views.py` (add removal request CRUD + authorize tests)

**Interfaces:**
- Consumes: `RemovalRequest`, `IdentityProfile`, `Broker`, `Jurisdiction` models; `lifecycle.transition()` for state changes; `core.letters.build_deletion_email()` for letter preview.
- Produces: removal request list (owner-scoped), create form (profile + broker + jurisdiction + channel), detail page showing state/deadline/evidence, authorize action (DRAFT→APPROVED via `lifecycle.transition` with actor=request.user), letter preview before approval.

- [ ] Step 1: Write failing tests — removal request list owner-scoped; create makes DRAFT request; authorize transitions to APPROVED with actor; letter preview shows disclosure fields
- [ ] Step 2: Run test — expect FAIL (views/templates missing)
- [ ] Step 3: Implement views, URLs, templates, forms
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 7: Account settings + delete polishing

**Files:**
- Modify: `core/views.py` additions (`settings`), `core/urls.py`
- Create: `core/templates/core/settings.html`
- Modify: `core/templates/core/account_delete.html`
- Test: `core/tests/test_views.py` (add settings test)

**Interfaces:**
- Consumes: Django `User` model, `IdentityProfile` model.
- Produces: settings page showing account email, profile count, scan count, removal request count, change password link, delete account link; account delete page with password confirmation.

- [ ] Step 1: Write failing tests — settings page shows account info; delete requires password confirmation
- [ ] Step 2: Run test — expect FAIL (views/templates missing)
- [ ] Step 3: Implement views, URLs, templates
- [ ] Step 4: Run test — expect PASS
- [ ] Step 5: Commit

---

### Task 8: Full journey testing + polish + docs

**Files:**
- Modify: `core/tests/test_views.py` (add full journey integration test)
- Modify: `core/tests/test_crypto.py` (if needed for profile encryption roundtrip)
- Modify: `PROJECT.md`, `docs/roadmap.md`, `CHANGELOG.md`
- Test: full suite

**Interfaces:**
- Consumes: all previous tasks.
- Produces: end-to-end test covering register → login → onboarding → create profile → start scan → review findings → dismiss finding → browse brokers → create removal request → authorize → track status → delete account; cross-user isolation test; all existing tests still pass.

- [ ] Step 1: Write full journey test
- [ ] Step 2: Run test — expect FAIL (missing pieces)
- [ ] Step 3: Fix any gaps found
- [ ] Step 4: Run full suite — expect PASS
- [ ] Step 5: Update PROJECT.md, roadmap, CHANGELOG
- [ ] Step 6: Commit

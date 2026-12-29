# M6 — Real Broker Integrations: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native, per owner's standing authorization of 2026-12-29: "Do not stop for another approval after writing a plan") to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the existing branch's fabricated HTTP-form adapters with genuine, evidence-backed broker integrations: broker-specific **email workflows** for the five seeded brokers whose official documentation documents an email submission channel, and **honest prepared-manual packages** for the CAPTCHA/ID-document/login-walled brokers — all under M5's proven authorization/idempotency/minimization machinery, synthetically tested, honestly labeled.

**Architecture:** The email channel keeps M5's single proven adapter lifecycle (APPROVED + stamps re-checked at execution, reply-token stamping, idempotency row before I/O, replay short-circuit, SMTP error classification, APPROVED→SENT only on acceptance). A new `core/submissions/workflows/` package adds small per-broker modules (required/preferred fields, language, legal citations, subject, sourced period, limitations, evidence sources) consulted by the email adapter; letters reuse `core/letters.py` (extended with additive helpers, existing output byte-identical when the new parameter is unused). The `web_form` channel degrades to a real prepared-manual package by subclassing `ManualAdapter` semantics. The four fabricated HTTP adapters are **deleted** (research: no documented programmatic interfaces exist; POSTing guessed fields to human pages is fabrication with live side-effect risk).

**Tech Stack:** Django 5.2, stdlib (`smtplib` via Django email, no new deps), existing vault/audit/lifecycle/registry. Tests: Django TestCase + locmem email backend + synthetic identities (`.invalid` TLDs).

**Spec:** Owner's M6 instructions of 2026-12-29 (nine sections; binding requirements condensed under Global Constraints) + `docs/research/m6-broker-procedures.md` (evidence per broker, adopted 2026-12-29) + `docs/research/m6-prior-art.md` (prior art). The existing branch commit `a2916c9` is treated as **untrusted input under review**, not as a spec: its fabricated adapters fail the owner's §2 ("do not invent integration capabilities") and §4 ("not merely placeholder classes or URLs").

## Global Constraints

- No broker request is submitted without APPROVED state + approval stamps, re-checked inside the adapter at execution time (owner §5).
- Never silently send or resend; ambiguous outcomes are never auto-retried; idempotency row before network I/O; replay short-circuits (owner §3/§5).
- Synthetic identities only in tests; real user identity data never used; email bodies/subjects contain only the workflow's match fields (owner §5/§6).
- Never collect or transmit identity documents; CAPTCHA/phone-verification/login walls ⇒ manual-assist, user in control (owner §4).
- No new pip dependencies; stdlib + existing stack only (owner §3).
- Evidence, audit rows, job fields, and logs never contain identity data or credentials (owner §5).
- An accepted submission or broker claim never establishes VERIFIED_REMOVED; M8's inbound-pipeline invariants unchanged (owner §5).
- Owner-scoped access and account-deletion cascade behavior preserved (owner §5).
- Every new/changed broker-record fact carries basis + source_url + checked_at (M2 provenance governance).
- Honest labels everywhere: *implemented + synthetically tested + verified against official documentation; NOT live-verified* (owner §8).
- Frozen M4e design system classes only for any template change (owner §4).
- Existing tests are never weakened; removal of the 14 fabricated-adapter tests is a feature removal called out in the commit + PR (owner §6: "Do not weaken existing tests to make the new suite pass" — these pin behavior the spec forbids).
- Windows PowerShell: no `&&`; `$env:UNVEIL_ENV='dev'`; `.\.venv\Scripts\python manage.py test core.tests.<module>`.
- TDD per task; conventional commits scoped `(m6)`.

## Review Focus

1. **Letter disclosure creep** — a workflow letter accidentally containing fields outside its match set (aliases, DOB, phones not in the workflow's required/preferred list). Expected: letters contain ONLY match fields ∩ approved ∩ payload. Pinned per workflow in Tasks 4–5 (absence assertions).
2. **Non-ASCII letter integrity** — the PT-BR Serasa letter must survive subject/body encoding through locmem and DB (`EmailMessage` utf-8), with correct citations. Pinned in Task 4.
3. **Channel spoofing at creation** — POSTing an arbitrary channel string ("api", "hacked", "") must be rejected, not stored (current create view stores anything). Pinned in Task 8.
4. **web_form confirm path** — owner-only confirm of a prepared web_form attempt transitions APPROVED→SENT with deadline; non-owner 404s; unapproved/no-prepared-attempt states refuse. Pinned in Task 8.
5. **Retry/replay duplication** — transient failure → scheduler retry → at most one delivered message per attempt sequence; idempotent replay returns the prior outcome without a second send (locmem message count == 1). Pinned in Task 6.

---

### Task 1: Remove fabricated HTTP adapters; honest `web_form` degradation

**Files:**
- Delete: `core/submissions/adapters/broker.py`, `truecaller.py`, `nineteen_twenty_com.py`, `spokeo.py`
- Rewrite: `core/submissions/adapters/web_form.py` (subclass `ManualAdapter`, `channel = "web_form"`, `implemented = True`; keep the registry registration; delete ALL HTTP machinery and the slug map)
- Modify: `core/submissions/adapters/__init__.py` (import email, manual, web_form only)
- Delete: `core/tests/test_submissions_brokers.py` (14 tests pinning fabricated behavior — removal called out in commit)
- Test: `core/tests/test_submissions_webform.py` (new)

**Interfaces:**
- Consumes: M5 `ManualAdapter` (validate/submit/confirm), `registry.register/adapter_for`.
- Produces: `adapter_for("web_form")` → `WebFormSubmissionAdapter` (a `ManualAdapter`); `SubmissionResult(ok=True, prepared=True, evidence={"broker_slug", "opt_out_url"})` + a `SubmissionAttempt(state="prepared", channel="web_form", evidence={"broker_slug", "opt_out_url", "procedure"})` for any APPROVED web_form request on a broker with a documented procedure. Task 8's confirm-gate extension consumes this.

- [x] **Step 1: Write failing tests** — `test_submissions_webform.py`: (a) registry routes `web_form`; (b) submit on APPROVED request (broker with `opt_out_url` + `verification_notes`) returns ok+prepared, creates exactly one `prepared` attempt whose evidence contains opt_out_url + procedure and NO identity data (assert no payload values in evidence); (c) replay short-circuits (second submit → `idempotency_replay`, still one attempt); (d) non-APPROVED / missing stamps → PERMANENT, no attempt; (e) broker without documented procedure → PERMANENT error; (f) the adapter module defines no `submission_url`/HTTP attributes (structural honesty pin); (g) `confirm()` marks confirmed + audit event (mirrors manual tests).
- [x] **Step 2: Run — expect FAIL** (module still fabricated).
- [x] **Step 3: Delete the four fabricated modules + old test file; rewrite `web_form.py` as the ManualAdapter subclass; update `__init__.py`.**
- [x] **Step 4: Run — expect PASS**, then full `core.tests` green (expect 443 − 0 + new; the 14 removed tests are gone, everything else unchanged).
- [x] **Step 5: Commit** `feat(m6)!: remove fabricated web-form HTTP adapters; web_form degrades to real prepared-manual packages` (body: why — research found no documented programmatic interfaces; keyword-grep success = false-removal-claim risk; identity data in evidence; no idempotency).

---

### Task 2: `letters.py` additive helpers (existing output byte-identical)

**Files:**
- Modify: `core/letters.py`
- Test: `core/tests/test_letters.py` (extend existing if present, else new)

**Interfaces:**
- Produces: `format_disclosure_block(disclose_fields, profile_payload, labels=None) -> list[str]` (the "- Label: value" lines, default `labels=FIELD_LABELS`); `build_deletion_email(..., extra_lines=None)` — when `extra_lines` is a non-empty list, those lines are inserted after the legal/deadline block and before the disclosure intro; `None` ⇒ byte-identical output to today.

- [x] **Step 1: Write failing tests** — golden-output pin: `build_deletion_email(...)` (no extra_lines) equals the exact current output for a fixed fixture (capture from today's implementation); with `extra_lines=["X"]` the lines appear between the deadline paragraph and "Information to identify my records"; `format_disclosure_block` returns the same lines the full letter embeds; custom labels honored.
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Implement** (pure refactor + additive parameter; `build_deletion_email` calls `format_disclosure_block` internally).
- [x] **Step 4: Run — PASS**, plus `core.tests.test_submissions_email` + `core.tests.test_m4e_journeys` green (no behavior change).
- [x] **Step 5: Commit** `feat(m6): letters disclosure-block helper + additive extra_lines (output-identical default)`.

---

### Task 3: Workflow foundation + registry

**Files:**
- Create: `core/submissions/workflows/__init__.py`, `core/submissions/workflows/base.py`
- Test: `core/tests/test_submissions_workflows.py`

**Interfaces:**
- Consumes: Task 2 helpers.
- Produces: `BrokerEmailWorkflow` class attributes: `slug: str`, `language: str = "en"`, `request_kind: str`, `required_fields: tuple`, `preferred_fields: tuple`, `subject_override: str` (format with `{broker_name}`; "" ⇒ generic), `extra_lines: tuple`, `expected_period: str`, `limitations: str`, `evidence_sources: tuple` (of `(url, accessed)` strings); methods `match_fields(disclose_fields) -> list[str]` (order-stable: required first, then preferred, filtered to disclose_fields) and `build_request(*, profile_payload, broker, jurisdiction, disclose_fields) -> tuple[str, str]` (default: generic letter + `extra_lines` + subject override). Registry: `register_workflow(wf)`, `get_workflow(slug) -> BrokerEmailWorkflow | None`, `WORKFLOWS: dict`.

- [x] **Step 1: Write failing tests** — registry round-trip + unknown slug → None; a dummy workflow: `match_fields` filters/orders correctly; default `build_request` output contains extra lines + overridden subject and only match fields; empty-match edge (disclose_fields ∩ match = empty) raises ValueError from build_deletion_email (documented; validate() prevents it upstream).
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Implement** base + registry; `workflows/__init__.py` imports the five concrete modules once they exist (Task 4/5 land first in import order — sequence the __init__ imports in Task 5's commit, or import lazily here and extend later; choose: keep `__init__.py` registry-only until Task 5 adds imports).
- [x] **Step 4: Run — PASS.**
- [x] **Step 5: Commit** `feat(m6): broker email-workflow base + registry`.

---

### Task 4: Serasa Experian workflow (PT-BR)

**Files:**
- Create: `core/submissions/workflows/serasa_experian.py`
- Test: `core/tests/test_submissions_workflows.py` (extend)

**Interfaces:**
- Consumes: Task 3 base, Task 2 helpers.
- Produces: `SerasaExperianWorkflow` registered for slug `serasa-experian`; `language="pt-br"`; `request_kind="lgpd_erasure"`; `required_fields=("legal_name",)`; `preferred_fields=("date_of_birth", "addresses", "emails", "phones")`; `subject_override="Solicitação de eliminação de dados pessoais (LGPD, art. 18) — {broker_name}"`; overrides `build_request` with a full PT-BR letter: cites LGPD Lei nº 13.709/2018 art. 18 (incisos IV–VI), identifies the data subject via `format_disclosure_block(..., labels=PT_LABELS)`, requests written confirmation, notes retention exceptions (art. 16) are acknowledged; `expected_period="Web LGPD form: até 5 dias úteis (official help article); LGPD art. 19: 15 days for confirmation/access; DPO email route: 'prazo razoável' per policy (researched 2026-12-29)"`; `limitations` records the CPF-matching gap + web-route selfie/ID wall (manual-only, never transmitted); `evidence_sources` = official policy + help URLs accessed 2026-12-29.

- [x] **Step 1: Write failing tests** — PT-BR markers present ("eliminação", "LGPD", "art. 18", "encarregado"); subject override exact; minimization: body contains legal_name but NOT aliases/DOB-when-not-preferred... (DOB IS preferred — assert aliases excluded, and when payload lacks emails/phones/addresses the letter omits those blocks); required-field gate data present for validate (Task 6 consumes).
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Implement** the module + register.
- [x] **Step 4: Run — PASS.**
- [x] **Step 5: Commit** `feat(m6): Serasa Experian LGPD email workflow (pt-BR)`.

---

### Task 5: English workflows ×4 + registry wiring

**Files:**
- Create: `core/submissions/workflows/nineteen_twenty_com.py`, `whitepages.py`, `bangladesh_whitepages.py`, `amar_porichoy.py`
- Modify: `core/submissions/workflows/__init__.py` (import all five → self-register)
- Test: `core/tests/test_submissions_workflows.py` (extend)

**Interfaces (exact values from the research brief):**
- `192-com`: required `("legal_name",)`, preferred `("addresses",)`; subject `"UK GDPR objection and removal request — {broker_name}"`; extra_lines cite UK GDPR art. 21 (objection to legitimate-interests processing) + art. 17 (erasure), request suppression-file addition + written confirmation, note name+postcode identification and one-address-per-request reality; period "usually ≤2 working days (official Privacy Notice §5; 24h for confirmed web-form requests)"; limitations: immediate-family rule, electoral-roll upstream source, proof-of-identity possible.
- `whitepages`: required `("legal_name",)`, preferred `("addresses",)`; subject `"CCPA opt-out (sale/sharing) and deletion request — {broker_name}"`; extra_lines cite Cal. Civ. Code §1798.105 (deletion of non-public info) + §1798.120 (opt-out of sale/sharing), request written confirmation, note listing-URL matching may be requested; period "reply up to two business days (official consumer-rights page); tool route 72h"; limitations: phone-verified automated tool is manual; listing is public information (sale/sharing opt-out is the lever).
- `bangladesh-whitepages`: required `("legal_name",)`, preferred `("phones", "emails", "addresses")`; subject `"Personal data deletion request — {broker_name}"` (generic ok, no override); extra_lines cite the site's own rights policy (deletion/access), request written confirmation within the stated 30-day window; period "≤30 days (official privacy policy); volunteer-run, may take several days"; limitations: retention-obligation caveat.
- `amar_porichoy`: required `("legal_name",)`, preferred `("phones", "emails")`; subject `"Account and personal data deletion request — {broker_name}"`; extra_lines reference their documented delete-account page + privacy contact, request deletion of profiles/data + written confirmation; period "email reply within 24 hours (official contact page)"; limitations: rights framing implicit (privacy contact, not codified procedure); self-service route requires account login.
- Each: `evidence_sources` = official URLs + 2026-12-29.

- [x] **Step 1: Write failing tests** — per broker: subject exact; citation markers present (e.g. "1798.105", "art. 21"/"Article 21", "30 days"/"thirty", "delete-account"); minimization absence assertions (aliases never appear; non-preferred fields absent); registry `get_workflow` returns each slug.
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Implement** four modules + `__init__` imports.
- [x] **Step 4: Run — PASS** (all workflow tests).
- [x] **Step 5: Commit** `feat(m6): broker email workflows — 192.com, Whitepages, Bangladesh Whitepages, Amar Porichoy`.

---

### Task 6: Email adapter workflow hook

**Files:**
- Modify: `core/submissions/adapters/email.py`
- Test: `core/tests/test_submissions_email.py` (extend) + `core/tests/test_submissions_brokers.py` (new — integration)

**Interfaces:**
- Consumes: Tasks 3–5 (`get_workflow`), M5 adapter internals unchanged otherwise.
- Produces: `EmailSubmissionAdapter.validate` adds: when `get_workflow(req.broker.slug)` exists, every `workflow.required_fields` entry must be in `plan.fields` AND non-empty in the payload, else error `"broker {slug} workflow requires unavailable fields: ..."`. `submit` builds the letter via `workflow.build_request(...)` when a workflow exists, else the existing generic call. Evidence/attempt/transition/classification logic untouched.

- [x] **Step 1: Write failing tests** — integration (locmem): APPROVED request for `serasa-experian` → sent message subject/body are the PT-BR workflow letter; only match fields disclosed (body excludes "aliases" values); for `192-com` → UK GDPR citation present; evidence == `{broker_slug, message_id}` (assert NO identity substring anywhere in evidence); replay: second submit → no new message (locmem outbox length stays 1), `idempotency_replay`; unapproved → no send; missing required field (payload without legal_name) → PERMANENT with the workflow error, no send; transient classification unchanged (existing tests).
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Implement** the hook in `validate` + `submit`.
- [x] **Step 4: Run — PASS** + full suite green.
- [x] **Step 5: Commit** `feat(m6): email adapter consults broker workflows (minimized letters, required-field gate)`.

---

### Task 7: Seed record updates (evidence-based)

**Files:**
- Modify: `data/brokers.researched.json`, `data/brokers.researched-global.json`
- Test: `core/tests/test_registry.py` (extend) or new `core/tests/test_seed_m6.py`

**Interfaces:**
- Produces: `whitepages` record: `submission_channels` += `{"channel": "email", "value": "privacyrequest@whitepages.com", "basis": "sourced"}`; `privacy_email` corrected `support@whitepages.com` → `privacyrequest@whitepages.com` (official consumer-rights page: privacy requests go to privacyrequest@; support@ is marketing-unsub per Data Policy); new fact(s) with source_url + checked_at 2026-12-29 + basis. `192-com` record: += `{"channel": "email", "value": "feedback@192.com", "basis": "sourced"}` + fact citing Privacy Notice §5 + T&C §16. `truecaller` record: add a fact recording the nuance (unlisting web form is reCAPTCHA-gated ⇒ manual-assist; support@truecaller.com is a documented *assistance* contact, not a documented unlisting submission channel). `beenverified`/`truthfinder`: append dated facts/notes from the 2026-12-29 official reads (BeenVerified: search→select→verification-link→confirmation-email, ~24h; TruthFinder: PeopleConnect suppression center, name+DOB+verifiable phone/email, "a few days"). All edits keep `last_verified_at`/`next_review_at` semantics; channel `basis` values must pass the registry validator.

- [x] **Step 1: Write failing tests** — import both seed files into a fresh registry: whitepages has an email channel == privacyrequest@whitepages.com and `privacy_email` == privacyrequest@; 192-com has email channel feedback@192.com; every channel entry has basis ∈ allowed; every new fact has checked_at + source_url; importing twice is idempotent (second run created=0).
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Edit the JSON records.**
- [x] **Step 4: Run — PASS** + `manage.py import_seed` twice locally (idempotent) + full suite green.
- [x] **Step 5: Commit** `feat(m6): seed records — whitepages/192-com email channels, privacy_email fix, dated provenance facts`.

---

### Task 8: Views — channel validation, creation choice, web_form confirm path

**Files:**
- Modify: `core/views.py` (`removal_request_create`, `removal_request_detail`), `core/templates/core/removal_request_form.html`, `core/templates/core/removal_request_detail.html`
- Test: `core/tests/test_views.py` (extend) + `core/tests/test_m4e_journeys.py` (extend)

**Interfaces:**
- Produces: create view validates `channel ∈ {"email", "web_form", "manual"}`; POST channel `"manual"` is stored as the broker's documented `web_form` channel value when the broker has one, else `"manual"`; channel `"email"` at creation requires the broker to document an email channel OR have `privacy_email` (else re-render with error — runtime adapter check remains the backstop). Detail view confirm gate extends to prepared-attempt channels: `req.channel in ("manual", "web_form")` with a `prepared` attempt (existing manual behavior unchanged, including the APPROVED→SENT transition + deadline). Templates: creation form gains a second radio "Guided manual" with hint (Unveil prepares the disclosure package + your broker's documented procedure; you complete the submission at the broker, then confirm here); detail page's confirm block covers web_form and shows `opt_out_url` + procedure for prepared attempts. Design-system classes only.

- [x] **Step 1: Write failing tests** — journeys: (a) create with bogus channel ("hacked") → not stored, error surfaced; (b) create email-channel request for a broker with email channel → DRAFT; approve; send via locmem → SENT (regression of M5 path); (c) create "guided manual" for a web_form broker (e.g. truecaller) → channel stored web_form; approve; scheduler/handler submit → prepared attempt; detail page shows procedure + confirm; owner confirms → SENT + deadline set; (d) non-owner confirm → 404; (e) confirm without prepared attempt (e.g. fresh manual request pre-send) → no transition; (f) email choice for a broker with no email channel/privacy_email → creation error.
- [x] **Step 2: Run — FAIL.**
- [x] **Step 3: Implement** view + template changes.
- [x] **Step 4: Run — PASS** + full suite green.
- [x] **Step 5: Commit** `feat(m6): channel validation + guided-manual choice + web_form confirm path`.

---

### Task 9: Documentation & honest labels

**Files:** Modify `PROJECT.md`, `docs/roadmap.md`, `CHANGELOG.md`, `README.md`, `docs/security/threat-model.md`; research brief already committed.

- [x] **Step 1:** Update PROJECT.md (M6 completed-features entry: what was built, what was REMOVED and why, test counts, honest label), roadmap (M6 section status), CHANGELOG (`[Unreleased]` M6 entry — must state: implemented + synthetically tested + verified against official broker documentation; NOT live-verified; fabricated-adapter removal called out), README (capability paragraph: email workflows for 5 brokers, guided manual for walled flows, no CAPTCHA bypass, no live submissions), threat-model rows (M6: no fabricated channels; letter minimization; manual-assist walls; record provenance; evidence hygiene).
- [x] **Step 2:** Verify every claim against code/tests (no "live-tested", no "works with Broker X" beyond synthetic).
- [x] **Step 3:** Commit `docs(m6): project context, changelog, roadmap, threat model — honest status labels`.

---

### Task 10: Full verification + adversarial review + fixes

- [x] **Step 1:** Battery: full `core.tests`; `manage.py check`; `makemigrations --check --dry-run` (expect none — no model changes); `import_seed` ×2; `git diff main...HEAD -- requirements.txt` empty.
- [x] **Step 2:** Dispatch fresh-context adversarial subagent (general) with: the diff range, this plan, the research brief, the owner's §5/§7 lists (accidental disclosure, duplicate requests, authorization bypass, wrong broker assumptions, false removal claims, unsafe retries, cross-user exposure, stale research claims). Read-only review.
- [x] **Step 3:** Re-grade findings; fix Critical/Important in ONE pass, each RED→GREEN; ledger Minors honestly.
- [x] **Step 4:** Re-run battery green; commit fixes `fix(m6): adversarial-review fixes ...`.

---

### Task 11: Push, PR, CI, merge

- [ ] **Step 1:** Push `m6-broker-integration`; open PR against `main` (body: summary, evidence, the removed-fabricated-adapters callout, deferred minors, honest labels, blockers).
- [ ] **Step 2:** Watch CI (test + docker); fix failures; merge `--no-ff` with convention message `Merge branch 'm6-broker-integration' — M6 real broker integrations`; push main.
- [ ] **Step 3:** Verify `origin/main` == `main`, tree clean, no new tags, no deploy. Final report: shipped, evidence, rulings, deferred minors, blockers.

---

## Self-review notes

- Owner-spec coverage: §1 inspect→done (findings drove Task 1); §2 research→brief committed; §3 architecture→Tasks 1,3,6 (isolated workflow modules, no giant dispatcher; structured results/error classes inherited from M5 base); §4 real integrations→Tasks 4–6 (email) + Task 1 (manual fallback); §5 authorization/privacy→Global Constraints + Tasks 1,6,8 (pinned); §6 testing→per-task test steps + Review Focus; §7 review→Task 10; §8 docs→Task 9; §9 ship→Task 11.
- Type consistency: workflow attribute names fixed in Task 3 and reused verbatim in Tasks 4–6; `match_fields`/`build_request` signatures stable; seed channel entry schema matches `_validate_submission_channels` ({channel, value, basis}).
- Proportion: plan ≈ spec-length; no implementation bodies beyond pinned values.
# M6 Prior-Art Research: Real Broker Integration Framework

Date: 2026-12-27 · Status: draft

## Purpose

Survey existing open-source data removal implementations and official broker
opt-out procedures to inform the design of Unveil's M6 broker integration
framework. This document identifies what to adopt, adapt, and avoid — it is
NOT a license to copy proprietary code.

## 1. Open-Source Implementations Inspected

### optout (AGPL-3.0)

**Source:** Public GitHub repository (AGPL-3.0 licensed)

**Adopted:**
- Verified-deadline tracking: record when a broker's stated response period
  expires and flag requests for follow-up.
- Broker-claimed ≠ independently verified: distinction between a broker
  saying "removed" and Unveil independently confirming removal.

**Avoided:**
- AGPL-3.0 license conflict with Unveil's AGPL is compatible, but the
  project's scope (DIY-scope explosion, OpenOptOS scale) is not a model
  Unveil wants to follow.
- Any proprietary code or implementation details.

### DeleteMe, Incogni, Kanary, Optery, eraser

**Source:** Public product documentation, READMEs, blog posts (observed only,
no code access).

**Adopted (concepts only):**
- Kanary's disclose-only-what-they-hold principle: send each broker only the
  identity fields needed to locate records.
- eraser's broker record shape: structured broker records with submission
  channels, evidence tiers, response periods.
- Invisibilia's law-by-residence: jurisdiction rules are data, not code.

**Avoided:**
- Proprietary automation techniques, CAPTCHA bypasses, browser automation
  scripts.
- Any paid service API integration.

### eraser (MIT)

**Source:** Public GitHub repository (MIT licensed)

**Adopted:**
- Broker record shape: slug, name, category, regions, opt-out URL, privacy
  email, submission channels with basis tiers, verification notes.
- Manual-task honesty: clearly mark which requests require human action
  versus which are automated.

**Avoided:**
- Any implementation code (Unveil writes its own adapters).

## 2. Broker Submission Methods Observed

| Broker | Jurisdiction | Method | Endpoint Type | Auth Required | ID Document |
|--------|-------------|--------|---------------|---------------|-------------|
| Truecaller | IN | Web form | https://www.truecaller.com/unlisting | Phone number confirmation | No |
| 192.com | GB | Web form | https://www.192.com/c01/new-request | Email confirmation | No |
| Spokeo | US | Web form | https://www.spokeo.com/optout | Email confirmation | No |
| BeenVerified | US | Web form | support.beenverified.com FAQ | Email link verification | No |
| Whitepages | US | Web form | whitepages.com/suppression-requests | Not specified | No |
| Serasa Experian | BR | Web form + email + postal | serasa.com.br privacy page | Email confirmation | Unknown |
| Jusbrasil | BR | Web form (per-page) | jusbrasil.com.br support articles | Login required | Yes |
| Bangladesh Whitepages | BD | Email + web form | whitepagesbd.com/contact | Not specified | Unknown |
| Amar Porichoy | BD | Web form (self-service) + email | amarporicoy.com/delete-account | Login (mobile/email) | No |

**Key observation:** All removal procedures observed are web-form or email
based. None provide a documented programmatic API. No CAPTCHA bypass or
browser automation is justified or implemented.

## 3. Legal and Technical Constraints

### Legal constraints

- **No unauthorized submissions:** Every request requires explicit user
  approval (APPROVED state with approval stamps).
- **No identity document uploads without explicit authorization:** Brokers
  requiring ID documents (e.g., Jusbrasil) route to the manual workflow.
- **No fabricated verification:** A broker's removal claim (email saying
  "removed") maps to BROKER_CLAIMS_REMOVED, never VERIFIED_REMOVED.
- **Jurisdiction-aware deadlines:** Deadlines are sourced data only;
  unsourced jurisdictions cite no statutory period.

### Technical constraints

- **No mandatory paid APIs:** All integrations use standard HTTP(S) web
  forms or email.
- **No browser automation:** Playwright is deferred; no CAPTCHA bypass,
  no headless browser submission.
- **Stdlib only:** No `requests` library; `urllib.request` for HTTP
  submission, consistent with existing `BreachAdapter`.
- **Timeouts and size limits:** All outbound requests have timeouts;
  response bodies are size-capped.
- **No raw body storage:** Inbound email bodies are processed in-memory
  and not stored (existing M5 constraint).

## 4. Failure Modes Observed

| Failure Mode | Broker Example | Handling |
|-------------|---------------|----------|
| Bot-walled / CAPTCHA | FastPeopleSearch, Serasa website | Channel documented but adapter returns NOT_IMPLEMENTED; degrades to manual |
| Form requires login | Jusbrasil | Requires authentication; routes to manual |
| No dedicated opt-out form | Bangladesh Whitepages | General contact form used; documented limitation |
| Bot-walled / Cloudflare | FastPeopleSearch | Channel list empty; no adapter possible |
| Rate limiting / throttling | Generic | Exponential backoff, max 5 attempts |
| Ambiguous response | Generic | Recorded as AMBIGUOUS, never auto-retried |
| Malformed response | Generic | Treated as AMBIGUOUS, logged, no state change |

## 5. Adopt / Adapt / Avoid

### Adopt

- **Broker-specific adapter subclasses:** Each broker gets its own adapter
  class with broker-specific submission logic, URL, form fields, and
  response parsing.
- **Adapter metadata:** Each adapter documents supported jurisdictions,
  request types, required/optional information, ID document requirements,
  evidence sources, and limitations.
- **Synthetic test servers:** Test adapters against mock HTTP servers that
  simulate broker responses (success, rejection, timeout, malformed,
  ambiguous).
- **Idempotency keys:** Every submission creates a `SubmissionAttempt`
  with a unique idempotency key before network I/O.
- **Error classification:** TRANSIENT (retry with backoff), PERMANENT (no
  retry), NEEDS_USER (user action required), AMBIGUOUS (never auto-retry).

### Adapt

- **Email adapter pattern:** The existing `EmailSubmissionAdapter` pattern
  (validate → build → send → classify → transition) is adapted for HTTP
  web-form submission.
- **Discovery adapter pattern:** The `BreachAdapter`/`BrokerRegistryAdapter`
  pattern (name, source_type, run() method) is adapted for submission
  adapters.

### Avoid

- **Propietary code copying:** No code copied from optout, eraser, or any
  other project. Unveil writes its own adapters.
- **Browser automation:** No Playwright, no headless browser, no CAPTCHA
  bypass.
- **Paid APIs:** No mandatory paid services.
- **Live broker testing:** No submissions to real brokers during
  development; all testing uses synthetic mailboxes and mock HTTP servers.

## 6. Integrations to Implement (M6)

Based on the research above, the following brokers have documented,
accessible procedures suitable for M6 implementation:

| Broker | Jurisdiction | Method | Confidence | Rationale |
|--------|-------------|--------|------------|-----------|
| Truecaller | IN | Web form | High | Official unlisting page, simple phone-number form, well-documented 24-hour response |
| 192.com | GB | Web form | High | Official removal form, name+postcode+email, confirmation link |
| Spokeo | US | Web form | High | Official opt-out page, profile URL+email, confirmation link |

These three provide geographic coverage (IN, GB, US) and distinct form
patterns (phone-only, name+postcode+email, profile URL+email), giving
good coverage of the different web-form submission patterns brokers use.

Brokers NOT implemented in M6 (reasons):
- **BeenVerified:** Bot-walled support pages; procedure not directly
  verifiable.
- **Whitepages:** Bot-walled support pages; procedure not directly
  verifiable.
- **TruthFinder:** Bot-walled help pages; exact identity fields unconfirmed.
- **FastPeopleSearch:** Bot-walled (Cloudflare); no submission channel.
- **Serasa Experian:** Bot-walled website; procedure sourced but not
  directly verifiable.
- **Jusbrasil:** Requires login; per-page reporting; no static opt-out URL.
- **Bangladesh Whitepages:** General contact form, no dedicated deletion
  endpoint.
- **Amar Porichoy:** Self-service after login; requires authentication.

## 7. What Not to Copy

- No code from optout, eraser, invisibilia, or any other project.
- No proprietary broker APIs (none exist for the brokers in scope).
- No browser automation or CAPTCHA solving.
- No real broker submissions during development.
- No synthetic identities submitted to real brokers.

## 8. Recommended Implementation Approach

1. Abstract `BrokerSubmissionAdapter` base class with broker metadata
   fields and submission lifecycle.
2. Concrete adapters for Truecaller, 192.com, Spokeo using `urllib.request`
   for HTTP submission.
3. Mock HTTP test servers for each adapter simulating success, rejection,
   timeout, malformed, and ambiguous responses.
4. Website integration: per-broker submission capability display on
   `removal_request_detail`.
5. Documentation: PROJECT.md, roadmap, CHANGELOG, threat model updates.

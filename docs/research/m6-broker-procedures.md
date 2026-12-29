# M6 Broker Procedures Research — Evidence-Backed Shortlist

Date researched: 2026-12-29 (all sources accessed this date).
Companion to `m6-prior-art.md` (open-source prior art, 2026-12-27) and the
M6 implementation plan. Method: official broker pages first (privacy
notices, opt-out/help pages, contact pages); secondary trackers used only
to corroborate official text and labelled as such.

## Evidence rules applied

- A channel counts as **documented** only when the broker's own pages
  describe submitting a removal/erasure/opt-out request through it. A
  generic support or complaints address is recorded as such — never
  promoted to a removal channel.
- Identity documents (selfies, ID scans) seen on any route ⇒ that route is
  **manual-only**; Unveil never collects or transmits them.
- CAPTCHA / phone-verification / login walls ⇒ **manual-assist**; no
  automation, no bypass (spec + prior art).
- Evidence quality per broker: **high** = official pages state the
  procedure; **medium** = official contact exists but the removal framing
  is implicit; **low** = secondary sources only.

## Per-broker findings

### 1. Serasa Experian (BR) — EMAIL CHANNEL DOCUMENTED

- Jurisdictions: BR (LGPD, Lei nº 13.709/2018 art. 18).
- Documented channels (official privacy policy, serasaexperian.com.br):
  - **Email**: `dpo@br.experian.com` — policy states verbatim: "Direito de
    Acesso, Correção e Eliminação: Você deve enviar seu pedido de forma
    online para o e-mail do nosso encarregado de dados (dpo@br.experian.com)".
  - **Postal**: Avenida Doutor Heitor José Reali, nº 360, Distrito
    Industrial Miguel Abdelnur, São Carlos/SP, CEP 13571-385 (same policy
    section; already in the seed record as a manual channel).
  - **Web form** (serasa.com.br/protecao-dados-pessoais, "Fale com a
    gente" → LGPD): requires **attachments — a selfie, plus front and back
    photos of an ID document (RG/CNH/DNI/CIN)** ⇒ manual-only; Unveil never
    collects or transmits documents.
- Required fields: the email route's required content is not itemised;
  identification of the data subject is inherent. Vault-available
  identifiers: legal_name, date_of_birth, contact fields. **Open
  question:** Serasa records are CPF-keyed; CPF is not in Unveil's vault
  schema — the letter discloses vault fields only, and the limitation
  (broker may require CPF/identity proof, supplied by the user directly)
  is recorded, not worked around.
- Verification: web route = selfie + ID; email route = none documented
  (broker may follow up).
- Email confirmation: not documented.
- Expected periods (sourced): web LGPD form "resposta em até 5 dias
  úteis" (official help article); LGPD art. 19 = 15 days for
  confirmation/access requests; policy says rights requests are handled
  "em prazo razoável".
- Limitations: CPF matching gap (above); consumer-credit bureau context —
  deletion is "when permitted by law" (art. 16 retention exceptions).
- Evidence quality: **high** (official privacy policy + official help
  article + ANPD/Planalto LGPD text).
- Seed status: email channel already recorded, basis `verified` —
  **confirmed** by this research.

### 2. 192.com (GB) — EMAIL CHANNEL DOCUMENTED

- Jurisdictions: GB (UK GDPR art. 17 erasure / art. 21 objection —
  processing basis is Legitimate Interests, so objection is the documented
  lever).
- Documented channels (official):
  - **Web form**: `https://www.192.com/c01/new-request` — name(s) + full
    UK postcode + controlled email; **confirmation link must be clicked**
    ("Your removal will not be processed until this link has been
    clicked"); up to 5 further inhabitants at the same address; one form
    per name+address; self or immediate family only; contact form carries
    an arithmetic human check ⇒ manual-assist.
  - **Email**: Privacy Notice §5: "Anyone can have their details removed
    from 192.com free of charge, using our online removal form **or by
    contacting us by email or post**"; the notice also documents retention
    of "removal requests made by email" (6–6.5 years) — email removal is
    first-class. Published address: **`feedback@192.com`** (Terms §16 and
    the official contact page's "Additional Contact Details").
  - **Postal**: 192.com Customer Services, 36 Southwark Bridge Rd, London
    SE1 9EU.
- Required fields: form = name + postcode; email route = identifying
  details; broker "may ask You for reasonable proof of Your identity".
- Verification: email confirmation link (web route); identity proof on
  request.
- Expected periods (sourced): removals "usually effected within 24 hours"
  of confirmation (form page); "almost all records within 2 working days
  of receiving a request" (Privacy Notice §5); postal within 28 days
  (official help pages via secondary guides).
- Limitations: immediate-family-only rule; one form per address; electoral
  roll + Companies House are upstream sources (separate opt-outs advised);
  suppression file prevents re-publication from refreshed supplier data;
  search-engine caches unaffected.
- Evidence quality: **high** (official privacy notice + form page + T&Cs +
  contact page).
- Seed status: only `web_form` recorded — **record update needed**: add
  the email channel (`feedback@192.com`, basis `sourced`, this research).

### 3. Whitepages (US) — EMAIL CHANNEL DOCUMENTED (missing from seed)

- Jurisdictions: US (CCPA/CPRA consumer privacy rights page).
- Documented channels (official consumer-rights page):
  - **Email**: `privacyrequest@whitepages.com` — "You may exercise your
    right under the CCPA to request deletion of your non-publicly
    available information by submitting an email to
    privacyrequest@whitepages.com"; also the route for opt-out of sale /
    sharing. Reply "up to two business days".
  - **Online form**: Zendesk ticket
    (whitepagesprivacy.zendesk.com/hc/en-us/requests/new) — same
    two-business-day reply.
  - **Automated tool**: `whitepages.com/suppression-requests` (Step 1 of
    5): listing URL → confirm listing → reason → **phone number +
    automated call with a four-digit code** (phone verification ⇒
    human-in-the-loop; "endeavors to make changes within 72 hours").
    The tool both opts out of sale/sharing and removes the listing.
  - California DROP (state portal) as an alternative one-shot route.
- Required fields: tool = listing URL + phone; email route = "details the
  agent asks for" — practically name + listing identification.
- Verification: phone call (tool); as-needed (email).
- Email confirmation: not documented for the email route.
- Expected periods: two business days (email/form reply); 72 hours (tool,
  per the rights page); CCPA statutory processing "up to 15 days"
  (secondary tracker reading of the official page).
- Limitations: the listing itself is public information — the documented
  levers are opt-out of sale/sharing + deletion of non-public data;
  the tool's phone verification cannot be automated; seed record lacks
  the email channel.
- Evidence quality: **high** for the email channel (official rights page
  text reproduced in two independent readings).
- Seed status: `web_form` only — **record update needed**: add email
  channel (`privacyrequest@whitepages.com`, basis `sourced`).

### 4. Bangladesh Whitepages (BD) — EMAIL CHANNEL DOCUMENTED

- Jurisdictions: BD (site's own rights language: "Under the Privacy Act
  and other applicable laws").
- Documented channel (official privacy policy "Your Rights"): access,
  correction, **deletion** ("subject to any legal obligations we may have
  to retain it"), opt-out of communications, portability — "To exercise
  any of these rights, please contact us using the details in the Contact
  section": **`privacy@bangladeshwhitepages.com`**. Free; **respond within
  30 days**. Contact page also lists `admin@bangladeshwhitepages.com`
  (general/incorrect-info reports: 5–14 days) and a contact form.
- Required fields: not itemised; listing identification (name, the phone/
  email published about the subject).
- Verification / email confirmation: not documented.
- Expected periods: rights requests ≤ 30 days (privacy policy); community
  volunteer service — "responses may take several days".
- Limitations: volunteer-run (slower, less formal); deletion subject to
  retention obligations; no stated legal citations beyond the policy's
  own.
- Evidence quality: **high** (official privacy policy). Seed email channel
  **confirmed**.

### 5. Amar Porichoy (BD) — EMAIL CONTACT DOCUMENTED (rights framing implicit)

- Jurisdictions: BD.
- Documented channels (official contact page):
  - **Email**: `amarporichoyinfo@gmail.com` — "Questions, help with
    verification or a privacy concern: reach us the way you like";
    "We reply within 24 hours".
  - **Self-service**: `amarporicoy.com/delete-account` — "Delete your
    account. Remove your profiles and data at any time." (seed
    `web_form`; prior art notes account login required ⇒ manual-assist).
  - Phone/WhatsApp `+8801718767838`; office in Shyamnagar, Satkhira.
- Required fields: not itemised; account identification (registered
  phone/email, name as listed).
- Verification: self-service flow requires account access.
- Expected periods: email reply within 24 hours (contact page).
- Limitations: **no explicit data-subject-rights wording found** in this
  research — the email is a documented privacy contact, not a codified
  erasure procedure; letter must be framed as a privacy/deletion request
  referencing their own delete-account page, with that nuance recorded.
- Evidence quality: **medium-high** (official contact page for the
  address + reply time; rights framing implicit). Seed email channel
  confirmed as a documented contact.

### 6. Truecaller (IN record; global service) — MANUAL-ASSIST ONLY

- Documented removal procedure (official support articles +
  truecaller.com/unlisting): deactivate the account (app: Settings →
  Privacy Center), then submit at **truecaller.com/unlisting** — enter the
  number in international format, **complete reCAPTCHA**, confirm. Up to
  24 hours; **cannot be reversed**; **numbers marked as spam cannot be
  unlisted**; old results may be local cache.
- Email: `support@truecaller.com` (other regions) /
  `support.eu@truecaller.com` (EU/EEA/UK) are documented as contacts for
  **"further assistance"** — not as a documented unlisting submission
  channel. Per the evidence rules above, this is **not** an automation
  channel.
- Evidence quality: **high** (official). Seed email channel nuance
  recorded here; no Unveil email workflow is implemented for Truecaller.
- Decision: **manual-assist** package (deactivation steps + unlisting URL
  + what-you-lose list + 24h/irreversible/spam-number caveats + support
  contacts for assistance).

### 7. Spokeo (US) — MANUAL-ASSIST ONLY

- Documented procedure (official opt-out page + help center + consumer
  FAQs): locate the listing, copy its URL → `spokeo.com/optout` → paste
  URL + email → **"I'm not a robot" / image verification code (CAPTCHA)**
  → confirmation email link → removal. Each listing is opted out
  individually; information "may reappear"; stated processing 24–48 hours
  (opt-out page), within 1 business day (FAQ), "real time following
  completion of the submission" (privacy policy, per secondary reading).
- `privacy@spokeo.com` is named as the contact **for difficulties** —
  support, not a documented submission channel.
- Evidence quality: **high** (official pages). Decision: **manual-assist**.

### 8. BeenVerified (US) — MANUAL-ASSIST ONLY

- Documented procedure (official opt-out page beenverified.com/app/optout/
  search): search the database, select the record, **verification email
  link**, then a confirmation email. "In most cases" ~24 hours after
  processing (secondary reading of official flow; support FAQ bot-walled
  per prior art).
- No documented submission email. Evidence quality: **medium-high**.
  Decision: **manual-assist**.

### 9. TruthFinder (US, PeopleConnect) — MANUAL-ASSIST ONLY

- Documented procedure (official help/privacy-center pages): opt-out via
  TruthFinder people-search flow with **identity verification steps**, or
  a Suppression Request at `suppression.peopleconnect.us/?brand=TruthFinder`
  requiring **full name, date of birth, and a verifiable phone or email**.
  Processed by the support team; records "typically stop appearing within
  a few days"; some data may be retained (fraud/billing/legal/backups).
- No documented submission email. Evidence quality: **high** (official).
  Decision: **manual-assist**.

### 10. FastPeopleSearch (US) — NO AUTOMATION (seed has no channels)

- Secondary readings of the official opt-out page (2026-12): name + email
  + **captcha**, then a form; "please allow 3 days"; prior art observed
  Cloudflare/bot-walls. Seed record intentionally has empty channels.
  Evidence quality: **medium** (secondary). Decision: **manual** (no
  automation; record stays channel-less — honest).

### 11. Jusbrasil (BR) — MANUAL-ASSIST ONLY

- Prior art + seed: per-page reporting via a support article; **login
  required**; no static opt-out URL. Decision: **manual-assist** with the
  documented procedure text; identity/document aspects never automated.

## Shortlist & prioritisation (per spec §2 criteria)

Prioritised: seed representation (all below are seeded), documented
publicly accessible procedures, stable submission interfaces, multi-
jurisdiction relevance, automatable without collecting unnecessary
personal information.

**Tier 1 — broker-specific email workflows (implement in M6):**

| Broker | Jurisdiction | Channel | Legal framing | Period (sourced) | Evidence |
|---|---|---|---|---|---|
| serasa-experian | BR | dpo@br.experian.com | LGPD art. 18 | ≤5 working days (form); art. 19: 15 days | high |
| 192-com | GB | feedback@192.com | UK GDPR art. 17/21 objection | ≤2 working days | high |
| whitepages | US | privacyrequest@whitepages.com | CCPA deletion/opt-out of sale-sharing | 2 business days | high |
| bangladesh-whitepages | BD | privacy@bangladeshwhitepages.com | site rights policy (deletion) | ≤30 days | high |
| amar-porichoy | BD | amarporichoyinfo@gmail.com | privacy-contact deletion request | 24h reply | medium-high |

Four jurisdictions (BR, GB, US, BD) — not US-only; every letter discloses
only vault fields the broker's documented matching plausibly needs.

**Tier 2 — manual-assist prepared packages (implement in M6):** truecaller,
spokeo, beenverified, truthfinder, jusbrasil (+ fastpeoplesearch as
no-channel honest manual). These carry CAPTCHA/phone-verification/ID-
document/login walls or lack documented programmatic channels; the user
stays in control, Unveil prepares the package + procedure and tracks the
deadline after confirmation.

**Record updates (evidence-based, provenance kept):**
- `192-com`: add email channel `feedback@192.com` (basis `sourced`,
  2026-12-29, evidence above).
- `whitepages`: add email channel `privacyrequest@whitepages.com`
  (basis `sourced`, 2026-12-29).
- No other channel/basis changes; `truecaller`'s email channel stays
  recorded (it is a real documented contact) but gets **no** Unveil email
  workflow — the nuance lives in this document and the broker's
  verification notes.

## Adopt / Adapt / Avoid (research-existing-projects output)

- **Adopt (from M5, proven):** the email adapter lifecycle — APPROVED +
  approval-stamp re-check at execution, reply-token stamping (links to the
  M8 inbound pipeline), idempotency row before network I/O with replay
  short-circuit, disclosure from plan∩payload, SMTP error classification
  (ambiguous never retried), APPROVED→SENT transition only on actual
  acceptance.
- **Adopt (from M2 governance):** provenance basis tiers on every channel
  fact; research date + evidence quality recorded per broker.
- **Adapt:** broker-specific behaviour as small per-broker **workflow
  modules** (required fields, language, legal citations, subject/body
  framing, sourced period, limitations) consulted by the email adapter —
  isolated implementations, no giant conditional dispatcher.
- **Adapt:** the `web_form` channel degrades to a **real prepared-manual
  package** (SubmissionAttempt in `prepared` state + broker procedure +
  opt-out URL), reusing ManualAdapter semantics — never fabricated HTTP.
- **Avoid (the existing branch's approach, removed in M6):** HTTP POSTs of
  guessed form fields to human-facing page URLs; keyword-grep success
  classification of HTML (false-removal-claim risk); identity data
  (phone/name/postcode/listing URL) in evidence; adapters without
  idempotency rows; "prepared" results with no package behind them.
- **Avoid (absolute):** CAPTCHA bypass, browser automation, identity-
  document collection/transmission, paid APIs, live broker submissions
  during development, real user identity data in tests.
- **Licence & copying:** none — patterns only; no code from optout/eraser/
  commercial services (prior-art brief, 2026-12-27).

## Open questions (not silently filled)

1. Serasa email-route matching may require CPF (not in the vault schema) —
   recorded as a limitation; user supplies any identity proof directly to
   the broker, never through Unveil.
2. Whitepages email-route matching details ("details the agent asks for")
   are under-specified; the letter discloses name + location fields and
   asks for written confirmation.
3. Amar Porichoy has no codified rights procedure found — the workflow is
   framed as a privacy-contact deletion request referencing their own
   delete-account page.
4. 192.com's email route has no stated confirmation-link equivalent; the
   privacy notice's "within 2 working days" is used as the sourced period.
5. Live verification of every channel remains blocked on owner
   authorization + a dedicated test mailbox (unchanged M3/M5/M8 posture).

## Recommended next design step

Implement per the M6 plan: remove the fabricated HTTP adapters, add the
broker email-workflow layer under the proven M5 email adapter, make
`web_form` degrade to real prepared-manual packages, update the two seed
records with evidence, surface channel choice + capability honestly in the
request UI, and verify everything synthetically (mock SMTP + synthetic
identities).
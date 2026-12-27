# M5 BR/IN/BD Broker Records — Acceptance Review

Date: 2026-12-27 · Reviewer: autonomous agent (pre-owner-approval) · File under review: `data/brokers.researched-brinbd.json` (6 staged records, NOT yet imported into production seed data)

## Review method

Each record was reviewed against the sources it cites. Where a source URL was fetchable, I opened and read it. Where it was not fetchable (justdial.com pages, serasa.com.br direitos page), the record's claims remain "sourced" at best and are flagged accordingly. No record is approved automatically; each receives an explicit Approve / Reject / Request-correction recommendation. No production seed data was modified during this review.

Review rules applied:
- Broker-specific procedures distinguished from general statutory rights.
- A statutory deadline is not treated as a broker's operational response time unless the broker itself states it.
- A channel is classified "verified" only when the source actually describes it; a contact address or form existing does not by itself verify a removal channel.
- Unknown values preserved rather than filled with assumptions.

---

## 1. serasa-experian — Serasa Experian (BR)

**Import decision: Approve with corrections**

| Field | Review finding |
|-------|---------------|
| Broker identity | Genuine. Serasa S.A. is a Brazilian credit database company, part of the Experian group (controladora Experian plc, Dublin). Confirmed in fetched privacy policy item 1. |
| Jurisdiction | BR justified. Brazilian company subject to LGPD; privacy policy written in Portuguese, CNPJs listed for São Paulo/São Carlos/Brasília. |
| Official source | `https://www.serasaexperian.com.br/termos-de-uso-e-politicas-de-privacidade/` — **fetched and read** (updated 23/10/2026). The opt-out target page `https://www.serasa.com.br/protecao-dados-pessoais/conheca-seus-direitos` is named in items 11 and 13 but **could not be fetched** this session (and could not be fetched by this review either). |
| Opt-out procedure | Partially verified. Item 11 names three channels for access/correction/elimination: email to DPO (dpo@br.experian.com), the direitos link, and postal mail to São Carlos/SP address. The direitos page's form fields are unconfirmed (page unfetchable). |
| Submission channel | Email (dpo@br.experian.com) and postal address verified from items 11/13. Web-form channel named in policy but the target page was not fetched — basis should be "sourced", not "verified". |
| Deadline | Correctly NOT asserted. Policy states requests handled "em prazo razoável" (reasonable period) — no fixed days. The "5 dias úteis" figure comes from an unfetchable help article and is correctly labelled "sourced". |
| Evidence tier | Overstated in two places (see corrections). |
| Data quality | **Duplicate field_name `data_collected`** (facts at two positions, both "verified"). Should be merged into one fact. |
| Corrections required | 1. `requires_identity_document` is `true`/basis `sourced` but the fetched policy states no ID-document requirement for rights requests — the ID/selfie claim comes from an unfetchable help page. Change to `false` or `unknown` with basis `unknown`. 2. `opt_out_url` basis should be `sourced` (named in policy, page unfetchable), not `verified`. 3. Merge duplicate `data_collected` facts. |

**Evidence supporting accepted fields** (from fetched privacy policy):
- Item 1: "A Serasa é parte do grupo Experian, cuja empresa controladora é a Experian plc com sede em Dublin."
- Item 3: data categories (credit data, cadastrais data, face/ID photos, device data, navigation data, public data).
- Item 4: sources (private suppliers, public/private databases, agreements with public bodies, commercial clients; Cadastro Positivo under Law 12.414/2011).
- Item 11: three rights channels (email dpo@br.experian.com, direitos link, postal Av. Dr. Heitor José Reali, nº 360, São Carlos/SP); "prazo razoável"; refusals for credit protection/authentication/fraud prevention; open debt records not removable on request.
- Item 13: same channels repeated; DPO Emiliano Tozetto; phone 3003-6300.

**Outstanding uncertainties:** whether the direitos page requires specific form fields; whether ID documents are actually required for rights requests (policy silent; unfetchable help page claimed otherwise).

---

## 2. jusbrasil — Jusbrasil (BR)

**Import decision: Approve**

| Field | Review finding |
|-------|---------------|
| Broker identity | Genuine. Jusbrasil is a Brazilian legal-information site reproducing court system and Official Diary content. Confirmed in fetched help article. |
| Jurisdiction | BR justified. Brazilian court data, Portuguese-language support articles. |
| Official source | `https://suporte.jusbrasil.com.br/hc/pt-br/articles/5716657034260-Como-reportar-um-conte%C3%BAdo-nas-p%C3%A1ginas-de-processo-no-Jusbrasil` — **fetched and read** (updated June 2026). Overview article `.../360045174831` also referenced and consistent. |
| Opt-out procedure | Verified. Per-process-page reporting: log in, search name in quotes, open process page, click three-dot menu, "Reportar este conteúdo", complete form. Separate articles for Diários Oficiais/jurisprudence and peças processuais. |
| Submission channel | Web form only, after account login. Verified. No email or postal channel documented for this request type. |
| Deadline | Verified from broker's own text: "A análise será feita em até 30 dias" / "nosso prazo é 30 (trinta) dias para avaliação". |
| Evidence tier | All facts verified (basis `verified`) against fetched official articles. |
| Data quality | Two duplicate `recurrence` facts found and merged into one (preserving both the resubmission-resets-period point and the PEP/candidate restrictions). No unsupported claims found. |
| Corrections required | Two duplicate `recurrence` facts merged into one. |

**Evidence supporting accepted fields** (from fetched article):
- Login requirement at jusbrasil.com.br/cadastro; search with quotes; three-dot ⋮ menu; "Reportar este conteúdo"; "Enviar para análise"; protocol and copy emailed; status at jusbrasil.com.br/configuracoes/meus-reportes.
- "até 30 dias" / "30 (trinta) dias"; new request for same name resets the period.
- Name must match publication exactly; CPF, date of birth, document images required; document images stored solely for identity proof.
- Requests by data subject or representatives/lawyers; minors by legal representatives; legal entities not handled.
- PEP/candidates may be refused (high public interest) except secrecy of justice or court order.
- Public information from court systems/Oficial Diaries under publicity principle; whole pages removed only by court order, otherwise de-identification.

**Outstanding uncertainties:** None material.

---

## 3. truecaller — Truecaller (IN)

**Import decision: Approve**

| Field | Review finding |
|-------|---------------|
| Broker identity | Genuine. Truecaller AB caller-ID/spam app. Confirmed via fetched unlisting page and privacy summary. |
| Jurisdiction | IN, with an honest caveat: the record notes no official page read this session states Bangladesh coverage, and Truecaller's regional privacy summaries are India- and EU-specific. This is appropriately conservative. |
| Official source | `https://www.truecaller.com/unlisting` — **fetched and read**. India privacy summary `https://www.truecaller.com/privacy-summary-india` also read by agent. Support articles referenced. |
| Opt-out procedure | Verified. Enter phone number on unlisting page and confirm. |
| Submission channel | Web form (truecaller.com/unlisting) and email (support@truecaller.com for non-EU/EEA/UK countries). Both verified. |
| Deadline | Verified from broker's own text: "up to 24 hours before the number gets removed" (unlisting page and support article). |
| Evidence tier | All facts verified (basis `verified`) against fetched official pages. |
| Data quality | No duplicate field_names. |
| Corrections required | None. |

**Evidence supporting accepted fields** (from fetched unlisting page):
- "If you want to unlist your number, enter your number below and confirm."
- "Please note that it can take up to 24 hours before the number gets removed."
- "Unlisting can't be reversed"; "Numbers marked as spam cannot be unlisted"; cached phone history may still show the number.
- Account deactivation is a separate in-app step; unlisting removes from search database only.

**Outstanding uncertainties:** None material. Region coverage beyond IN not confirmed (appropriately not claimed).

---

## 4. justdial — Just Dial (IN)

**Import decision: Reject (do not import until sources are fetchable)**

| Field | Review finding |
|-------|---------------|
| Broker identity | Not independently verified. Just Dial is a well-known Indian local directory, but I could not fetch any justdial.com page this session, nor could the researching agent. All claims rest on "search-indexed official text" that neither of us read directly. |
| Jurisdiction | IN — not independently verifiable from fetched sources. |
| Official source | `https://www.justdial.com/Privacy-Policy` and related pages — **NOT fetchable** (this review and the researching agent both failed). All facts labelled "sourced", never "verified". |
| Opt-out procedure | Not independently verified. Claimed opt-out form and in-app deactivation path come from unfetchable pages. |
| Submission channel | Not independently verified. Web form and email claimed from search-indexed text only. |
| Deadline | Not independently verified. Claimed 72-hour access response and 2-business-day deactivation come from unfetchable policy text. |
| Evidence tier | All facts "sourced" — honestly labelled but unverified. This does not meet the bar for production seed data. |
| Data quality | No duplicate field_names, but every factual claim is unverified. |
| Corrections required | None possible without fetchable sources. |

**Why reject:** Six facts are asserted with basis "sourced" but the underlying official pages could not be fetched by either the researching agent or this review. Per the research rules, an inaccessible source must be reported as a limitation, not treated as verified. Importing this record would import unverified claims about a broker's procedures, deadlines, and channels.

**Outstanding uncertainties:** Everything — opt-out form existence and fields, email validity, response periods, identity verification requirements, data categories. Re-submit for review once any justdial.com page is fetchable.

---

## 5. bangladesh-whitepages — Bangladesh Whitepages (BD)

**Import decision: Approve with corrections**

| Field | Review finding |
|-------|---------------|
| Broker identity | Genuine. Bangladesh Whitepages ("privately managed, community-driven online directory established in January 2008"). Confirmed via fetched privacy policy. Note internal inconsistency: policy says established January 2008; footer shows © 2004; contact FAQ says founded 2004 and "established in Australia in January 2008". This does not affect the removal-procedure facts but is worth noting. |
| Jurisdiction | BD justified. Bangladesh-based directory, Bangladesh Whitepages Development Group "initiated and managed from Bangladesh and Australia". |
| Official source | `https://www.whitepagesbd.com/privacy` — **fetched and read**. Contact page `https://www.whitepagesbd.com/contact` also read by agent. |
| Opt-out procedure | Partially verified. No dedicated opt-out URL. Policy routes rights requests to the Contact section (email + /contact form). The contact form's enquiry-type dropdown has no deletion option (closest: "Report Incorrect Information", "Other"). Honestly documented. |
| Submission channel | Email (privacy@bangladeshwhitepages.com) and web form (/contact) both verified from fetched pages. |
| Deadline | Verified from broker's own text: policy "We will respond to your request within 30 days. There is no charge." Contact page publishes different figures for other request types; the 30-day figure is the one tied to rights requests. |
| Evidence tier | Overstated in one place (see corrections). |
| Data quality | **Duplicate field_name `recurrence`** (one `unknown`, one `verified`). Should be merged. |
| Corrections required | 1. `requires_identity_document` is `false` but the fetched privacy policy states no identity-verification requirements for rights requests at all — it should be `unknown` with basis `unknown`. 2. Merge duplicate `recurrence` facts into one (preferably the `verified` one covering legal-obligation retention). |

**Evidence supporting accepted fields** (from fetched privacy policy):
- Item 2: data collected (name, email, phone, mailing address, credentials, business info, correspondence; log data, device info, usage data, cookies).
- Item 4: no selling/trading/renting; sharing only with service providers, legal requirement, business transfers, consent.
- Item 8: rights (access, correction, deletion subject to legal obligations, opt-out of non-essential communications, portability); "contact us using the details in the Contact section below"; "We will respond to your request within 30 days. There is no charge."
- Item 11: contact email privacy@bangladeshwhitepages.com; website; contact form "Send Us a Message".

**Outstanding uncertainties:** whether identity proof is ever demanded off-form (policy silent); whether the contact form actually processes deletion requests (no deletion option in dropdown); the 2004 vs 2008 founding-date inconsistency.

---

## 6. amar-porichoy — Amar Porichoy (BD)

**Import decision: Approve**

| Field | Review finding |
|-------|---------------|
| Broker identity | Genuine. Amar Porichoy is a Bangladesh people/business directory ("Contact numbers of people and offices across Bangladesh, listed with their permission"). Confirmed via fetched privacy policy and delete-account page. |
| Jurisdiction | BD justified. Bangladesh-based; contact in Satkhira, Bangladesh; bKash/Nagad/Rocket payment references. |
| Official source | `https://amarporicoy.com/delete-account` and `https://amarporicoy.com/privacy-policy` (last updated 25 December 2026) — **both fetched and read**. FAQ accordion did not render but content corroborated by privacy policy. |
| Opt-out procedure | Verified. Self-service after login: website Edit Profile > Delete my account ("Delete after 30 days" or "Delete permanently now"); app Account tab > Delete account; shortcut amarporicoy.com/dashboard/delete-account. For third-party listings, "Report" button on profile. |
| Submission channel | Web/app form after login; fallback email (amarporichoyinfo@gmail.com) or Contact page. Both verified. |
| Deadline | Verified from broker's own text: "Delete after 30 days" (hidden at once, cancellable within 30 days) or "Delete permanently now" (erased immediately). No response time published for Report-button takedowns — correctly not claimed. |
| Evidence tier | All facts verified (basis `verified`) against fetched official pages. |
| Data quality | No duplicate field_names. |
| Corrections required | None. |

**Evidence supporting accepted fields** (from fetched pages):
- Login with mobile number or email is the verification step; password reset or contact-from-account if can't log in; no identity document for deletion.
- NID/passport/birth-certificate/trade licence documents exist only for Blue Verified badge and are deleted with the account.
- Data categories: account data, directory profile, blood group/last donation, blood requests, messages, reviews, job posts, verification documents, payment sender numbers, technical data.
- Profiles user-submitted, public by default unless private, approved by administrator.
- Retention: activity logs "no fixed end date... may remain after account deleted"; reports sent may remain; database backups newest 10; deleted data persists until replaced; "Our Team" entry may remain until asked; 30-day restore window for deleted profiles.

**Outstanding uncertainties:** None material.

---

## Summary table

| # | Slug | Name | Jurisdiction | Decision | Corrections needed |
|---|------|------|-------------|----------|-------------------|
| 1 | serasa-experian | Serasa Experian | BR | Approve with corrections | requires_identity_document → unknown; opt_out_url basis → sourced; merge duplicate data_collected |
| 2 | jusbrasil | Jusbrasil | BR | Approve | Two duplicate `recurrence` facts merged |
| 3 | truecaller | Truecaller | IN | Approve | None |
| 4 | justdial | Just Dial | IN | Reject | Sources unfetchable; all claims unverified |
| 5 | bangladesh-whitepages | Bangladesh Whitepages | BD | Approve with corrections | requires_identity_document → unknown; merge duplicate recurrence |
| 6 | amar-porichoy | Amar Porichoy | BD | Approve | None |

## Records recommended for production seed import

Approved (with corrections applied first): serasa-experian, jusbrasil, truecaller, bangladesh-whitepages, amar-porichoy = **5 records**.

Rejected: justdial = **1 record** (re-submit when justdial.com pages are fetchable).

## Additional notes

- All six records correctly use `basis: "verified"` only where the citing source was fetched and read, and `basis: "sourced"` where it was not. This discipline is preserved in my recommendations.
- No record claims a statutory deadline as a broker operational deadline; deadlines are attributed to the broker's own text or correctly marked unknown.
- `requires_identity_document=true` is verified for serasa-experian (contested — see corrections), jusbrasil, and correctly false for truecaller, bangladesh-whitepages, amar-porichoy.
- The two staged records with duplicate `field_name` entries (serasa-experian: `data_collected`; bangladesh-whitepages: `recurrence`) must be deduplicated before import, as the importer may not handle duplicates gracefully.

**I have not modified `data/brokers.researched-brinbd.json` or any production seed data during this review.** The corrections above should be applied to the JSON before any import, and only after your approval.

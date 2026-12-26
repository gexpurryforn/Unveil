# Prior-Art Brief — Unveil

Compiled 2026-12-26 by following the `research-existing-projects` skill.
Labels: **Observed** = seen in source code or official docs this session.
**Advertised** = vendor claim, not independently verified by us.
**Corroborated** = third-party assessment exists (not re-performed by us).

## Inspirations inspected

Commercial (closed source, no code access — behavior from official pages/help and reviews):
Incogni, DeleteMe, Optery, Kanary.

Open source (repos read on GitHub this session):
`digisamroc/eraser`, `Doaky/optout`, `ElarizT/invisibilia`, `rlnunez/OpenOptOut`,
`optery/optery-data-brokers-directory` (announcement only), Publik HQ publishing docs.

## Sources

- Incogni: https://incogni.com/ , https://support.incogni.com/ , assurance blog posts
- DeleteMe: https://joindeleteme.com/how-we-work/ , https://help.joindeleteme.com/
- Optery: https://www.optery.com/pricing/ , https://help.optery.com/ (scan cadence, custom scans)
- Kanary: https://kanary.com/how-it-works , https://kanary.com/blog/kanary-api-guide-scan-identity-match-and-verify-removal-across-data-brokers-search-engines-social-media-and-ai-models
- eraser: https://github.com/digisamroc/eraser (Go, MIT, README + tree observed)
- optout: https://github.com/Doaky/optout (Python, AGPL-3.0, README + COMPLIANCE.md/LICENSING observed)
- invisibilia: https://github.com/ElarizT/invisibilia (Python/FastAPI, MIT, README + docs index observed)
- OpenOptOut: https://github.com/rlnunez/OpenOptOut (AGPL-3.0, README observed)
- Optery directory announcement: https://www.optery.com/opterys-open-source-data-broker-directory-is-now-live-on-github/ → repo https://github.com/optery/optery-data-brokers-directory
- California Data Broker Registry / DROP (referenced by optout + invisibilia): https://cppa.ca.gov/data_broker_registry/ , https://consumer.drop.privacy.ca.gov/
- Publik HQ: https://publikhq.com/skills/publish.md , https://publikhq.com/submit
- Law timelines: California AG CCPA page https://oag.ca.gov/privacy/ccpa ; GDPR/CCPA comparison literature (secondary) — see Jurisdictions note below.

## How it works (per project)

### Incogni — Advertised + Corroborated
- Advertised: automated removals from 420+ brokers incl. private-database brokers; resubmits every 60/90 days; 245M+ requests processed. Corroborated claim: Deloitte independent assessment / KPMG limited assurance over removal practices (vendor-published).
- No source access; private-database (non-public) broker handling cannot be verified by us.

### DeleteMe — Advertised
- Advertised: user submits data sheet; internal team + proprietary tech file opt-outs; core network listed as 85+ major brokers on its help site (larger totals appear elsewhere — discrepancy unresolved); first report within 7 days; repeat removal on re-listing.
- Model is staff-heavy; "verified" semantics not publicly specified.

### Optery — Advertised (official help observed)
- Advertised: 390+ automated sites, 965+ incl. unlimited custom removals; full exposure scan at least every 30 days for paid tiers (help.optery.com); re-scans during each monthly cycle to confirm removals; free exposure report funnel.
- Open-sourced a 640+ broker directory with opt-out links/guides/contacts (repo license not yet verified — see Open questions).

### Kanary — Advertised (official blog observed)
- Advertised: attacker-style search across brokers, search engines, social, AI sources; verify actual exposure before requesting; request includes only data the site already holds (disclosure minimization); initial removals ~2 weeks; also brokers rebranding/domains changing are re-tracked.
- The disclosure-minimization rule is the transferable lesson, independent of their implementation.

### eraser (MIT) — Observed in README/tree
- Go CLI + localhost web UI; YAML config at `~/.eraser/config.yaml` holds the full profile; SQLite history; `data/brokers.yaml` 750+ entries (id, email, opt_out_url, region, category).
- Sends via user's own SMTP (Gmail app password, ~250/day chunking); templates GDPR/CCPA/generic; tracks confirmation links as pending manual tasks; monthly GitHub Actions automation documented.
- Weakness observed: plaintext profile in YAML config (file permissions only). Honest caveat: 20–30% of brokers need manual steps (README).

### optout (AGPL-3.0) — Observed in README
- Python, single-user local app; dashboard bound to 127.0.0.1 behind one-time link; settings in `~/.config/optout/config.yml`, SMTP password in a separate owner-only file; IMAP read-only reply reading/classification; nothing sent without explicit Send click.
- Broker plan grouped by effort (people-search, email-only, email+confirm-link, replied-needs-more, web-form, form+code, asks-too-much). Alabama-style legal accuracy: `COMPLIANCE.md` cites per-state law text, deadlines, official sources; only checked states get statutory wording.
- Verified-removal only after re-search shows listing gone; "broker says done" kept distinct. Resend after 180 days. Encrypted backups (AES-256). Brokers demanding ID/face photo off by default with reasons. Per-broker alias reply addresses to detect data sellers. Optional Playwright form replay with human CAPTCHA handling.

### invisibilia (MIT) — Observed in README
- Python/FastAPI, Docker-first, loopback default; ships California registry (625 brokers) with broker-filed privacy contacts.
- Law chosen by user residence (GDPR, UK GDPR, CCPA/CPRA, 18 US state laws, PIPEDA, LGPD; plain request elsewhere). SMTP send + IMAP reply classification (deleted / no-data / needs-info / use-form / refused / bounced; unclear flagged, not guessed).
- Deadline reminders ×2 then regulator-complaint draft; repeat every 90 days; multiple profiles (household, by permission); profiles/emails/mail passwords encrypted at rest with separate key file; no outbound connections except configured mail server; no analytics/CDN/fonts.
- Explicit gaps: no web-form filling, no broker-site scanning. US-centred bundled list acknowledged.

### OpenOptOut (AGPL-3.0) — Observed in README (claims Advertised)
- Advertised: zero-knowledge vault (Fernet field encryption + SQLCipher), pluggable broker modules (declarative specs + sandboxed gRPC plugins), parent-company batching, Redis workers + PostgreSQL, OIDC/SAML/SSO, family + institution modes, WCAG 2.2 AAA, 17 languages, Playwright Firefox automation.
- 648 commits but very large scope. Treat advanced claims as advertised until source-audited. Architectural lesson (scope): this is the complexity ceiling to avoid for a solo-maintainable core.

## Adopt / Adapt / Avoid

Adopt:
- optout: legal-deadline tracking per jurisdiction with cited sources; uncited ⇒ plain wording. "Broker says done" ≠ verified; verification only by re-check. Never send without explicit user approval. Brokers demanding ID/face excluded by default. Encrypted backups.
- invisibilia: law-by-residence letters; encrypted-at-rest profiles with separate key; loopback-safe defaults; no telemetry/CDN; honest gap disclosure; repeat cadence (90d).
- Kanary: verify exposure first; disclose to each broker only data it already holds.
- eraser: broker record shape (email, opt-out URL, region, category) — factual fields; rate-limited sending; manual-task queue instead of pretending full automation.
- Optery/California registry:inspiration for a community broker directory with provenance per record.

Adapt:
- Single-user CLI tools (optout/invisibilia/eraser) → multi-user hosted + self-hosted app: per-user data isolation, server-side encrypted vault, background jobs instead of "leave terminal open".
- Parent-company batching (OpenOptOut idea) → broker `parent_company` field used for grouping, no plugin runtime in M1.
- Web-form automation (Playwright) → later milestone, human-in-loop for CAPTCHA/identity steps; email channel first (stdlib SMTP, no paid APIs).

Avoid:
- Plaintext profile storage (eraser YAML) — unacceptable for Unveil's threat model.
- DIY over-scoping (OpenOptOut-scale plugin/distributed architecture) before core loop works.
- Claiming broker counts or removal success we have not verified; marketing numbers from closed competitors are not benchmarks to copy.
- Any copying of proprietary code/branding/designs from Incogni/DeleteMe/Optery/Kanary (closed; facts like broker names/opt-out URLs are public data, expression is not).

## License & copying limits

- Commercial four: all rights reserved. Use only factual public information (names, publicly listed opt-out contacts); no code/design copy.
- eraser: MIT — reuse allowed with notice; Unveil is AGPL-3.0, MIT code is compatible to include with attribution.
- invisibilia: MIT (code); broker list derived from California CPPA public record.
- optout: AGPL-3.0 — code reuse possible under AGPL terms with source disclosure; its `NOTICE` credits eraser (MIT), BADBOOL list, and others. Prefer clean-room patterns over copying where feasible, attribute where reused.
- OpenOptOut: AGPL-3.0 (commercial reuse constraints apply; `CREDITS.md` exists).
- Optery directory repo: **license unverified** — do not import until checked (M2 provenance task).
- California registry/DROP: public-sector records; record provenance per broker row regardless.

## Global requirements findings (summary)

- GDPR erasure: respond without undue delay, generally 1 month, extendable +2 months for complexity (secondary sources consistent).
- CCPA/CPRA deletion: 45 days, +45 extension with notice (California AG page: https://oag.ca.gov/privacy/ccpa).
- India DPDP Act 2023; Rules notified Nov 2025 (PIB) — phased applicability; rights/deadlines must be modeled per-rule, not assumed.
- Bangladesh: comprehensive law still at draft stage in sources found (Atlantic Council issue brief on the 2023 draft) — model jurisdiction exists, deadline/rights unverified; do not advertise coverage.
- PIPEDA (Canada), LGPD (Brazil, access requests commonly 15 days — unverified this session), UK GDPR: rows created with `deadline_days = null` until sourced; letters fall back to plain requests. Deadline is data, never a hardcoded US assumption.

## Open questions

1. Optery directory repo license + data provenance — verify before any reuse.
2. DeleteMe coverage discrepancy (85+ core vs larger marketing totals) — unresolved; immaterial if Unveil publishes only its own verified counts.
3. Kanary/Incogni private-database broker mechanics — not publicly inspectable; design must not assume them.
4. OpenOptOut zero-knowledge claims — unaudited; Unveil M1 uses server-side envelope encryption and will not claim zero-knowledge.
5. Per-jurisdiction verification requirements (ID documents, notarization, forms) — research per broker during registry growth (M2+).
6. Publik HQ "Sign in with publik" module security model — read https://publikhq.com/skills/api.md + setup.md and threat-model it before any integration (M-release).
7. Bangladesh enacted-law status + LGPD/PIPEDA deadline sourcing — legal research task, tracked in jurisdictions seed as unverified.

## Recommended next design step

Build the M1 foundation on the adopted patterns: encrypted per-user identity vault, jurisdiction-driven deadlines (data, not code), broker registry with provenance, removal-request lifecycle that separates broker-claimed from verified, email-first channels with explicit approval. See `docs/architecture.md` and `docs/roadmap.md`.

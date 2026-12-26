# Unveil — Roadmap

Principle: working loop before breadth. Each milestone ends with tests
green and only implemented capabilities advertised.

## M1 — Foundation (current)

Django skeleton, encrypted identity vault, broker/jurisdiction registry
with provenance, removal-request lifecycle, dashboard + directory pages,
governance docs, Docker self-host scaffold.
Exit: full test suite passes offline on SQLite; no real personal data
anywhere; docs in PROJECT.md current.

## M2 — Registry & legal sourcing

Populate brokers from public/legal sources with per-record provenance
and license checks (California registry, Optery directory if licensed,
BADBOOL-style public lists). Source deadlines/citations for GB, CA,
BR, IN, BD, JP, KR, AU, NZ jurisdictions; keep unverified deadlines
null. Contribute import tooling + review process for community records.
Exit: every shipped record has source_url + verified date.

## M3 — Email removal loop

Compose jurisdiction-aware letters (statutory wording only where
verified), explicit-approve sending via user SMTP, IMAP reply
classification (deleted/no-data/needs-info/use-form/refused/bounced),
deadline reminders and escalation drafts, repeat cadence.
Exit: synthetic-mailbox end-to-end test; sent ≠ deleted enforced.

## M4 — Exposure discovery & verification

Broker-site search adapters for supported public people-search sites,
confirmed vs possible match confidence, re-check verification, reappearance
detection feeding new requests.
Exit: verified-removal requires a recorded re-check; confidence tested.

## M5 — Assisted web forms

Playwright runners per broker with human-in-loop CAPTCHA/identity
steps, drift detection when forms change, community plugin review.
Exit: form runner cannot submit identity documents without explicit
per-broker user opt-in.

## M6 — Monitoring & dashboard maturity

Scheduled monitoring cycles, digests, household/multi-profile management
with permission proofs, accessibility pass (WCAG 2.2 AA target).

## M7 — Hardening & release

Rate limiting, MFA options, backup/retention automation, i18n locales
with real translations, security review, Publik HQ listing preparation
(public repo + release; sign-in module only after its own threat
review), v0.1.0 release.
Exit: release checklist in PROJECT.md complete; no unverified claims
in listing or README.

# Unveil — Architecture

## Decision summary

| Area | Choice | Why |
|---|---|---|
| Language/framework | Python 3.11 + Django 5.2 LTS monolith | Secure defaults (auth, sessions, CSRF), i18n framework, migrations, admin; prior art (optout/invisibilia) validates Python |
| Frontend | Server-rendered templates, inline CSS, no CDN | Offline/self-host friendly, accessible, zero third-party leakage; progressive enhancement later |
| Database | SQLite (default/self-host) → PostgreSQL (hosted) via `DATABASE_URL` | One-binary install vs scale without code changes |
| Encryption | AES-256-GCM field encryption, owner-bound (AAD), `v1:` format prefix (`cryptography`) | Profiles unreadable from a DB copy alone and non-transplantable between users; key rotation not yet implemented (prefix reserves it) |
| Email | Stdlib `smtplib`/`imaplib` | brokers reached from user's own mailbox; no paid API |
| Jobs | Management-command tick loop (M3+); queue (RQ) only when proven | Avoids Redis on day one (invisibilia pattern) |
| Browser automation | Playwright (deferred to web-form milestone) | Human-in-loop for CAPTCHA/identity steps |
| Deployment | Docker Compose (app + optional Postgres) + bare-metal Python | Hosted and self-hosted run the same codebase |
| License | AGPL-3.0 | Network-use disclosure keeps hosted forks open |

Alternatives rejected: FastAPI+SPA and Next.js (DIY auth/i18n security
surface, heavier ops), Go binary (thinner i18n/automation ecosystem),
microservices (premature). Full rationale: `docs/superpowers/specs/2026-12-26-unveil-foundation-design.md`.

## Components (M1)

```
Browser ──HTTPS── Django (web) ── SQLite/PostgreSQL
                      │
                      ├─ core.crypto      AES-GCM vault (versioned keys)
                      ├─ core.lifecycle   request state machine + deadlines
                      ├─ core.registry    JSON broker/jurisdiction import
                      ├─ views            dashboard, broker directory, auth
                      └─ AuditEvent       metadata-only, redacted
Future: tick worker (send/reply/recheck), Playwright form runner
```

## Data model

- `Broker`: slug, name, category, regions, privacy_email, opt_out_url,
  channels, verification notes, `requires_identity_document` flag,
  parent_company, provenance (`source_url`, `source_license`),
  `last_verified_at`, status.
- `BrokerFact` (M2): per-claim provenance — field, basis
  (verified/sourced/inferred/unknown), summary, source, checked date.
  Registration facts never imply a tested removal procedure.
- `Jurisdiction`: code, name, law_name, `deadline_days` (nullable until
  sourced) + `deadline_unit` (calendar/working), `extension_days`,
  citation URL, notes, verified date, `next_review_at` freshness date.
- `IdentityProfile`: owner FK, label, encrypted payload (names/aliases,
  emails, phones, addresses, DOB) bound to the owner via AAD.
  Plaintext never stored or logged. (No key-version field: the `v1:`
  ciphertext prefix reserves rotation, which is not yet implemented.)
- `Exposure`: profile + broker, confidence (possible/confirmed),
  source URL, found/checked timestamps.
- `RemovalRequest`: profile + broker + optional exposure + jurisdiction,
  channel, lifecycle state, sent/deadline/next-action timestamps.
  `VERIFIED_REMOVED` is reachable only via an explicit re-check.
- `AuditEvent`: actor, action, target ids, timestamp, metadata JSON
  passed through a redactor (sensitive keys stripped).

## Global readiness

Jurisdiction, deadline, address/phone/date formatting are data/config,
not constants. Django i18n is wired from day one (English UI first;
locales added as translated, never faked). Country-specific identity
fields stay free-form strings inside the encrypted payload so name
order, scripts, and address formats are not US-shaped.

## Hosting model

Hosted service and self-hosted installs run identical code. Self-host
quickstart targets a single Compose file; hosted adds PostgreSQL,
TLS termination, backups of encrypted DB + separate key custody.
Publik HQ is a distribution channel only (public repo + releases),
never a runtime dependency; its sign-in module requires a dedicated
security review before any integration.

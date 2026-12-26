# PROJECT.md — Unveil persistent context

Last updated: 2026-12-26 (M1 implemented; final-review fix pass applied).
Read this first in any new session; update after every meaningful change.

## Mission

Free, open-source, global-first, self-hostable personal data removal:
discover exposures, file broker opt-out/deletion requests, track
progress against legal deadlines, independently verify removals, and
re-check for reappearance — essential parity with paid services
(Incogni/DeleteMe/Optery/Kanary) without subscriptions, paywalls, or
becoming another data broker.

## Product requirements (essentials)

- Identity vault: minimal, encrypted, per-user isolated profiles.
- Exposure discovery: confirmed vs possible matches distinguished.
- Broker directory: community-maintained, provenance per record.
- Removal channels in order: documented APIs/email → assisted web
  forms → manual. Nothing sent without explicit user approval.
- Lifecycle: submission ≠ acknowledgment ≠ processing ≠ broker-claimed
  ≠ independently verified. Reappearance reopens the loop.
- Global-first: jurisdiction/deadline/format are data; no hardcoded US
  assumptions; advertise only implemented+validated capability.

## Architecture & technology decisions

- Python 3.11 + Django 5.2 LTS monolith, server-rendered templates,
  inline CSS, no CDN (see `docs/architecture.md` for trade-offs vs
  FastAPI+SPA, Next.js, Go binary).
- SQLite default / PostgreSQL via `DATABASE_URL`; AES-256-GCM field
  encryption with versioned keys; stdlib SMTP/IMAP; tick-loop jobs
  before any queue; Playwright deferred to M5.
- License: AGPL-3.0 (`LICENSE`). Publik HQ = distribution only,
  sign-in module deferred pending security review.

## Research findings (summary)

Full brief: `docs/research/prior-art-brief.md`. Adopt: optout's
verified-deadline tracking + broker-claimed≠verified, invisibilia's
encrypted profiles + law-by-residence, Kanary's disclose-only-what-they-
hold, eraser's broker record shape + manual-task honesty. Avoid:
plaintext profiles, DIY-scope explosion (OpenOptOut scale), unverified
counts/claims. India DPDP Rules notified Nov 2025; Bangladesh law still
draft-stage in sources — both modeled as unverified deadlines.

## Security requirements

See `docs/security/threat-model.md`. Headlines: synthetic data only,
never log sensitive payloads, encryption at rest with separate key,
per-user isolation, explicit approval before sends,
identity-document brokers excluded by default. Not production-ready;
no audit performed.

## Completed features

- M1 foundation (branch `m1-foundation`): Django scaffold + `/healthz/`;
  AES-256-GCM vault (`core/crypto.py`); Broker/Jurisdiction registry
  with idempotent JSON import (11 jurisdictions — deadlines only where
  sourced: GDPR 30d, CCPA 45d; 3 fictional example brokers);
  encrypted identity profiles + exposures + redacted audit trail;
  removal-request lifecycle (VERIFIED_REMOVED requires re-check;
  deadlines are jurisdiction data); login-gated dashboard (owner-scoped
  counts), broker directory/detail, signup/login; Docker self-host
  scaffold; AGPL-3.0 governance docs. 32 tests passing offline on
  SQLite; seed import verified idempotent (see git log).

## Outstanding tasks

Roadmap (`docs/roadmap.md`): M2 registry/legal sourcing → M3 email
removal loop → M4 discovery/verification → M5 assisted web forms →
M6 monitoring → M7 hardening/release (incl. Publik listing prep).

## Known issues

- No Docker on this dev machine: Compose/Dockerfile authored but not
  yet validated with a real `docker compose up` — validate in CI or on
  a Docker host before advertising one-command install.
- Optery directory license unverified — do not import yet.
- Jurisdiction deadlines for GB/CA/BR/JP/KR/AU/NZ unsourced (null)
  pending M2 legal research; IN/BD modeled from 2026-12-26 sources.
- Dockerfile uses Django dev server (dev-grade scaffold); gunicorn +
  TLS hardening tracked for M7.

## Current milestone

M1 — Foundation complete, pending final whole-branch review.
Environment: Windows, Python 3.11 venv at `.venv`, Django 5.2.20,
cryptography 51.0.1, dj-database-url 3.2.0.

## Recommended next actions

1. Address final-review findings if any (ledger:
   `.superpowers/sdd/2026-12-26-unveil-m1-foundation/progress.md`).
2. Owner decision: merge `m1-foundation`, publish repo publicly,
   cut first release (Publik HQ prep — no sign-in module without its
   own security review).
3. Start M2 provenance-first registry sourcing.

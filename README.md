# Unveil

Free, open-source, global-first personal data removal — discover where
your information is exposed, submit broker opt-out/deletion requests,
track them against legal deadlines, verify removals, and catch
reappearances. Self-hostable; no subscriptions, no paywalled privacy.

**Status: public pre-release `0.1.0a1`.** For evaluation and self-host
testing only. The encrypted vault, registry, request lifecycle,
discovery, tick-loop scheduler, rate limiting, mailbox integration, and
broker email workflows exist with a passing test suite. Live broker
submissions and live
mailbox/OAuth connections are **not live-verified** (synthetic testing
only; live testing requires your own authorization) — see
`docs/roadmap.md`. **Not production security ready; no security audit
has been performed.** Read the limitations in
`docs/security/threat-model.md` before exposing any instance; do not
enter real identity documents.

## Mailbox integration (M8)

Connect a mailbox so Unveil can check broker replies and track removal
progress — under `/mailbox/`:

- **Providers:** Gmail (OAuth2 or app password), Outlook (OAuth2 only —
  Microsoft rejects passwords over IMAP), generic IMAP (app password,
  TLS required).
- **Privacy by construction:** forward-only (mail already in the inbox
  when you connect is never processed); read-only (never changes flags
  or moves mail); header-first (message bodies are downloaded only for
  mail that replies to *your* removal requests); unlinkable mail is
  dropped, never stored; stored snippets are redacted (emails and
  phone-like numbers scrubbed), ≤500 chars; no attachments.
- **Credentials:** stored encrypted (AES-256-GCM, bound to your account
  and connection); disconnect erases them. For Google, disconnect also
  attempts provider-side revocation (best effort). Microsoft exposes no
  app-callable revocation for personal accounts — to remove the grant
  itself, use account.live.com/consent/Manage.
- **Honesty:** OAuth2 and app-password paths are implemented and
  synthetically tested, not live-verified. Gmail OAuth requires a
  per-deployment Google client ID (`UNVEIL_OAUTH_GOOGLE_CLIENT_ID` /
  `_SECRET` in `.env`); Outlook likewise (`UNVEIL_OAUTH_MICROSOFT_*`).
  Details: `docs/research/m8-imap-research.md`.

## Broker integration (M6)

Unveil files removal requests with data brokers through two honest
channels:

- **Email workflows:** for brokers whose own documentation documents an
  email submission channel, Unveil prepares and — with your explicit
  approval — sends a minimized, broker-specific deletion-request letter.
  Implemented for five brokers: Serasa Experian (Brazil, LGPD art. 18,
  Portuguese letter), 192.com (UK, UK GDPR art. 17/21 objection),
  Whitepages (US, CCPA §1798.105 deletion + §1798.120 sale/sharing
  opt-out), Bangladesh Whitepages, and Amar Porichoy (Bangladesh). Each
  letter discloses only the identity fields that broker's documented
  matching requires, and only those you explicitly approve.
- **Guided manual:** for brokers behind CAPTCHA, phone-verification,
  account-login, or identity-document walls, Unveil prepares the
  disclosure package plus the broker's documented opt-out procedure and
  URL. You complete the submission at the broker's own site, then
  confirm in Unveil (which starts the response deadline). Unveil never
  bypasses CAPTCHAs or access controls, and never collects or transmits
  identity documents.

**Honesty:** these integrations are implemented, synthetically tested
(mock SMTP + synthetic identities), and verified against official broker
documentation (`docs/research/m6-broker-procedures.md`, 2026-12-29) —
but **not live-verified**. No live broker submission has been made; live
smoke tests remain blocked on owner authorization. An accepted submission
is not a removal: only independent re-verification establishes
VERIFIED_REMOVED.

## Rate limiting & abuse prevention (M7)

All abuse limits are **database-backed** (`RateLimitEntry` table —
SQLite in development, PostgreSQL in production), so every worker and
process enforces the same counters, and enforcement **fails closed** if
the rate-limit table is unreachable (requests are blocked, never
silently unthrottled). No Redis, no paid infrastructure, no third-party
service.

- **Endpoints:** signup, login (per-IP + per-account failures),
  password reset + confirm, password change, account deletion, discovery
  scans, removal requests, submissions, mailbox connect + OAuth
  callback — each with a per-user or per-IP hourly budget.
- **Resources:** mailbox polling (24 polls/hour per user — over-budget
  polls are deferred to the next window, never dropped) and outbound
  email (20/hour per user + 100/hour global) checked before any SMTP I/O
  by both send paths.
- **Defaults and tuning:** every limit is an environment variable with a
  documented default — see the `.env.example` rate-limit block and the
  comment block in `unveil/settings.py`. Per-IP limits trust
  `X-Forwarded-For` only when `UNVEIL_USE_X_FORWARDED_FOR=1` (set it only
  behind a proxy that overwrites the header).
- **Honest limits:** fixed-window counters allow up to 2× the configured
  limit across a window boundary; sharing is per single database (no
  cross-deployment reputation by design); no permanent lockouts. Threat
  model: `docs/security/rate-limiting-threat-model.md`.

## Quickstart (local, SQLite)

Python 3.11+ required.

```bash
export UNVEIL_ENV=dev   # Windows PowerShell: $env:UNVEIL_ENV='dev'
python -m venv .venv
# Windows: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py import_seed
python manage.py runserver
```

Open http://localhost:8000 — create an account, browse the broker
directory (seeded with three clearly fictional example brokers;
the real registry is milestone M2). Tests: `python manage.py test`.

Set `UNVEIL_MASTER_KEY` (base64-encoded 32 bytes) for anything beyond
throwaway local dev; outside `UNVEIL_ENV=dev` the app refuses to run
without `UNVEIL_SECRET_KEY` and `UNVEIL_MASTER_KEY`. See `.env.example`.

## Self-hosting (Docker)

```bash
cp .env.example .env   # fill in both secrets
docker compose up --build
```

Defaults bind to `127.0.0.1:8000` and SQLite in a named volume; an
optional PostgreSQL profile is included. Put TLS in front (reverse
proxy) before exposing beyond localhost — checklist in
`docs/architecture.md` / `docs/security/threat-model.md`.

The compose stack runs two services sharing one database: **app**
(gunicorn, non-root, `UNVEIL_WEB_WORKERS` workers, default 2) and
**scheduler** (`manage.py tick --interval 60` — deadline reminders,
mailbox polls, submission sends, discovery re-checks). Multi-worker is
safe by design: rate-limit counters are database-backed (M7) and job
claims are atomic (M5). Rate-limit headers and `/healthz` behave the
same across workers. For a PostgreSQL install, point the shared
`DATABASE_URL` at the `db` service (see the compose comment); backup
and restore procedures are in `docs/production-readiness.md`.

## How it works (target design)

Identity profile (encrypted) → exposure discovery → jurisdiction-aware
request (deadline from cited law data) → broker reply classification →
broker-claimed vs independently verified removal kept distinct →
scheduled re-checks for reappearance. Nothing is sent without your
explicit approval. Prior-art findings behind these choices:
`docs/research/prior-art-brief.md`.

## Project docs

- `PROJECT.md` — persistent project context (read first)
- `docs/architecture.md`, `docs/security/threat-model.md`, `docs/roadmap.md`
- `CONTRIBUTING.md`, `SECURITY.md`

## License

AGPL-3.0-or-later (`LICENSE`). The Unveil name/branding are not
licensed by the code license; forks should use their own name.
Broker records must carry provenance and respect their source licenses.

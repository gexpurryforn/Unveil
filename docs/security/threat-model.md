# Unveil — Threat Model (living document)

Status: public pre-release `0.1.0a1` (M1 foundation + fresh-review
hardening, 2026-12-26). **Not production security ready.** No independent
security audit has been performed; claims stay limited to controls
implemented and tested in-tree. Read the limitations section below
before exposing any instance.

## Assets

Identity profiles (names, aliases, emails, phones, addresses, DOB),
mailbox credentials for sending/reply-reading, session cookies,
encryption keys, broker correspondence metadata, account credentials.

## Actors

The user themselves; other registered users (isolation boundary);
hosting operator / DB thief (gets ciphertext only); network attacker;
malicious or compromised broker-side forms; abusive hosted-service
users (spam removal-request volume); future plugin/form automation.

## Principal threats and controls

| Threat | Control |
|---|---|
| DB/backup theft exposes profiles | AES-256-GCM field encryption, separate master key custody; ciphertext bound to the owning user (AAD); format prefixed `v1:` — key rotation is NOT implemented yet (rotating the master key orphans ciphertext; re-encryption tooling is required before real payloads) |
| Cross-user data access | Owner-scoped helpers (`profiles_for`/`exposures_for`/`requests_for`) + actor checks on transitions; views login-required; isolation tests. Broker directory is shared reference data, intentionally unscoped |
| Session theft / CSRF | Django sessions, CSRF middleware, secure/HttpOnly cookie flags in prod settings |
| Weak passwords / credential stuffing | Django PBKDF2 hashing; per-IP + per-account failed-login rate limiting implemented (M7, see `rate-limiting-threat-model.md`); MFA still not implemented |
| Sensitive data in logs | Audit metadata allowlist redactor (ids/slugs/states/counts only, any nesting); events emitted on lifecycle transitions (with actor) and logins; rule: never log profile payloads, email bodies, passwords; log review in PRs |
| Request sent without consent | Explicit approval state (`APPROVED`) before any send; `send_removal`
  requires `--confirm`; no auto-send defaults; single live effort per
  (profile, broker) enforced at application and database level |
| Malicious removal requests / hosted abuse | Per-user rate limits on request creation and on submissions/authorizations, plus a per-user pending-job cap (M7); account suspension path still deferred (documented limitation below) |
| Disclosure over-reach in letters | Letter builder discloses only caller-selected fields; legal periods
  cited only when the jurisdiction row sources them |
| Identity-document over-collection | Brokers flagged `requires_identity_document`; excluded by default (optout lesson); never ask SSN/ID beyond broker's own process |
| Crypto misuse | AESGCM with fresh random nonce per value and owner-bound AAD; tamper/transplant ⇒ opaque decrypt failure. `v1:` prefix reserves rotation; a keyring is not implemented (see DB-theft row) |
| Dependency compromise | Pinned requirements, minimal deps, `pip-audit` in CI roadmap |

## Non-negotiable rules

1. Synthetic identities only in development and tests.
2. Never log raw profiles, request payloads, or mailbox passwords.
3. Never sell/monetize identity information; no analytics/telemetry.
4. Self-service account deletion removes the account and all profiles/
   ciphertext (audit rows remain detached: actor nulled, ids/timestamps
   only); key destruction makes backups unreadable (documented at
   deletion time).
5. No production-readiness claims without testing + review evidence.

## Pre-release limitations (accurate as of 0.1.0a1)

Verified against the implementation during the 2026-12-26 fresh review:

- Login/signup/password-reset throttling and per-user scan/removal/
  submission rate limiting are implemented (M7, `rate_limit.py`). MFA is
  not implemented. The limiter is in-memory and single-instance only; for
  multi-instance deployments or higher assurance, keep a reverse proxy in
  front and consider a shared limiter backend (interface reserved, not
  built).
- Password-reset mail is only delivered when SMTP is configured via
  `UNVEIL_EMAIL_*` settings; otherwise the console/localhost default
  silently goes nowhere.
- Sessions use Django's sliding expiry (2 weeks); there is no absolute
  session timeout or device list.
- `lifecycle.transition(actor=None)` skips the ownership check and
  audit emission — internal/test use only; future views MUST pass the
  requesting user as actor (no transition views exist yet).
- Audit values stored under allowlisted keys are trusted-internal
  (email-shaped strings are scrubbed as defense in depth).
  Profile-payload reads are not audit-logged (no read views exist in M1).
- Weak-pattern secrets: prod rejects short/low-diversity keys, but an
  operator-supplied predictable-yet-diverse secret is still possible —
  always generate with `secrets.token_urlsafe`/token_bytes (`.env.example`).
- The Docker image runs Django's dev server as root on a mutable base
  tag (documented dev-grade scaffold; gunicorn/non-root/digest pinning
  tracked for M7 with CI).
- `/admin/` is reachable with user credentials; no staff accounts exist
  by default — create none unless needed and restrict at the proxy.
- `Jurisdiction.extension_days` is informational; overdue reminders
  judge at `deadline_days` (a lawful broker extension reads as due).
- CLI sends (`send_removal`) record audit events with actor NULL
  (operator not individually identified); per-operator authentication
  for the CLI is deferred.
- Per-user rate limiting (scans, removal requests, submissions/
  authorizations) and a per-user pending-job cap are implemented (M7). A
  strict per-user *daily* send budget is still not a separate mechanism —
  hourly sliding windows approximate it, so a determined operator could
  still send many letters within the hourly caps. MFA and account
  suspension remain deferred.
- M5 tick-loop scheduler: no distributed locking beyond the conditional
  UPDATE; concurrent tick processes serialize per job but a long-running
  job blocks that job only (not the whole queue). Job leases (15 min)
  bound stale-job recovery delay.
- M5 submission adapters: external delivery (SMTP/API) cannot be atomic
  with DB commits; ambiguous outcomes are recorded as FAILED and never
  auto-retried. Duplicate sends are prevented by dedupe_key +
  idempotency_key, but an operator who re-approves a request can trigger
  a new send — this is by design (fresh approval required).
- M5 email pipeline: inbound mail is parsed as untrusted (size caps, no
  HTML rendering, attachments ignored, no raw body stored). Classification
  alone never establishes independent removal verification —
  removal_confirmed maps to BROKER_CLAIMS_REMOVED only.
- M5 discovery: encrypted identifiers are AAD-bound to the owning user;
  cross-user ciphertext transplant fails safely. Pre-M5 hash-only scans
  cannot be rechecked (recheck_unsupported).
- Per-user submission/authorization limits and a per-user pending-job cap
  are enforced (M7). A strict per-user *daily* send budget is still not a
  separate mechanism (hourly sliding windows approximate it); the
  architecture reserves the mechanism for a future daily counter.

## Residual risks (accepted/open)

Master-key custody is a single point of failure (mitigate: operator
runbook, encrypted offline backup); hosted TLS termination is the
deployer's duty (Compose documents it); email metadata (who was
contacted when) is visible to mailbox providers by design; form
automation future risk requires its own review (M5).

## Reporting

See `SECURITY.md` for disclosure process.

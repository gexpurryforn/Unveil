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
| Mailbox credential theft at rest (M8) | Mailbox secrets (app passwords, OAuth token bundles) encrypted AES-256-GCM with AAD bound to user+connection (transplant fails closed, pinned); never logged, never in job payloads; stored errors are fixed text or exception class names; disconnect deletes the ciphertext. Key rotation carries the same not-implemented caveat as profiles |
| Malicious / phishing broker mail (M8) | All inbound mail untrusted: linking requires an owner-scoped subject token or `delivery_ref` threading match (sender address or subject prose alone never links); unlinkable mail is dropped and never persisted (both mailbox paths); classification never reaches `VERIFIED_REMOVED`; auto-transitions fire only at high confidence; snippets redacted (emails + phone-like digits); attachments never collected; bodies fetched only for linked mail |
| Mailbox over-collection / oracle use (M8) | Forward-only: mail already in the inbox at connect is never processed; header-first: bodies only for linked mail; read-only `EXAMINE`/`BODY.PEEK` (flags never changed, STORE impossible); bounded polls (50 messages, 256 KB per-body cap); mailbox contents are never used for profiling/analytics (no such code path) |
| OAuth consent-flow abuse (M8) | Authorization-code + PKCE (S256); single-use session state (popped before validation outcomes) ⇒ replay, code-reuse, provider-mismatch, and cross-user callbacks all rejected without an exchange; start route is POST-only (mailbox address never rides in a URL); connect attempts per-user rate-limited |
| Provider-side revocation over-claiming (M8) | Google: best-effort RFC 7009 revoke on disconnect (documented endpoint; failures never block local deletion). Microsoft: no app-callable revocation exists for personal accounts (research §3) — disconnect is local-only and the UI points at account.live.com/consent/Manage. UI/docs always distinguish local deletion from provider-side revocation |
| Fabricated broker channels / false removal claims (M6) | No fabricated HTTP channels: research (`docs/research/m6-broker-procedures.md`, 2026-12-29) found no broker documents a machine-submittable removal interface; the integration branch's earlier fabricated web-form HTTP adapters were removed before merge. Email workflows exist only for brokers whose own documentation documents an email channel; the `web_form` channel degrades to an honest prepared-manual package. An accepted submission never establishes VERIFIED_REMOVED (independent re-verification required) |
| Broker letter disclosure over-reach & evidence hygiene (M6) | Workflow letters minimize disclosure (match fields ∩ approved plan ∩ payload; aliases and non-match fields never sent). Attempt evidence + audit keep only provenance-governed broker-record text (broker_slug/opt_out_url/procedure) — never identity data. Manual-assist walls (CAPTCHA/phone/login/identity documents) are recorded as limitations, never bypassed; identity documents are never collected or transmitted. Channel facts carry basis + source_url + checked_at (M2 provenance governance) |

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
  not implemented. Since M7 round 2 (2026-12-30) enforcement is
  **database-backed** (`RateLimitEntry` table — SQLite dev / PostgreSQL
  prod): every worker and process shares the same counters, and a
  rate-limit database failure **fails closed** (requests are blocked,
  never silently unthrottled). The in-memory limiter remains an explicit
  single-instance opt-in only. Honest limits: fixed-window counters
  allow up to 2× the configured limit across a window boundary, sharing
  is per single database (no cross-deployment reputation — deliberately
  no third-party service), and there is no live multi-worker deployment
  test.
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
  authorizations, password change, account deletion, mailbox connect +
  OAuth callback) and a per-user pending-job cap are implemented (M7).
  Outbound email is budgeted per-user (20/hr) and globally (100/hr)
  before any SMTP I/O (M7 round 2), and mailbox polls are budgeted
  24/hr per user (over-budget polls defer to the next window, never
  drop). A strict per-user *daily* send budget is still not a separate
  mechanism — hourly windows approximate it, so within one hour an
  operator can still send up to the configured caps. MFA and account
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
- M8 mailbox integration: OAuth2, app-password, and IMAP paths are
  implemented and **synthetically tested** (protocol-level fake IMAP
  server, fake OAuth endpoint) — not live-verified. The live smoke test
  requires a dedicated test mailbox + owner authorization and remains
  blocked. Generic IMAP hosts are user-supplied (login-gated,
  per-user rate-limited, TLS-only) — operators are responsible for the
  targets they add. Mailbox-secret key rotation behaves like profile
  ciphertext rotation: not implemented; rotating `UNVEIL_MASTER_KEY`
  orphans secrets. Microsoft personal accounts offer no app-callable
  token revocation (research §3) — disconnect erases local credentials
  only, and the UI says so.
- M6 broker integrations: email workflows and prepared-manual packages are
  implemented, synthetically tested (mock SMTP + synthetic identities), and
  verified against official broker documentation
  (`docs/research/m6-broker-procedures.md`, 2026-12-29) — not live-verified;
  no live broker submission has been made and the live smoke test remains
  blocked on owner authorization. Letters are generated from the encrypted
  vault payload at send time; broker matching may require identity proof
  (e.g. CPF for Serasa Experian) that Unveil does not collect — the user
  supplies any such proof directly to the broker. The `web_form` channel
  prepares a package only; it never bypasses CAPTCHA/phone-verification/
  login walls.
- M6 ruling — the `send_removal` operator CLI is explicitly OUT of the
  M6 minimized/idempotent path (deferred by ruling, not omitted): it
  builds the generic letter over the full standard field set (no
  per-broker workflow minimization), records no `SubmissionAttempt` /
  idempotency row, and its due-set includes SENT/ACKNOWLEDGED/PROCESSING
  requests, so a follow-up-due already-sent request can be re-sent (the
  subsequent SENT→SENT transition then raises). This is inherited M5
  operator tooling; the web UI + scheduler (adapters/workflows) is the
  minimized, idempotent, replay-safe route and is what M6 ships. CLI use
  must be deliberate; a future milestone should delegate it to the
  adapter.

## Residual risks (accepted/open)

Master-key custody is a single point of failure (mitigate: operator
runbook, encrypted offline backup); hosted TLS termination is the
deployer's duty (Compose documents it); email metadata (who was
contacted when) is visible to mailbox providers by design; form
automation future risk requires its own review (M5).

## Reporting

See `SECURITY.md` for disclosure process.

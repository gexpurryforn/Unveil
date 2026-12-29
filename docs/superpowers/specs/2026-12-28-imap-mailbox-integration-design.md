# M8 Design — Real IMAP Mailbox Integration

Date: 2026-12-28
Status: **approved** (owner operating rules, 2026-12-28: proceed
end-to-end without further approval gates). Post-approval corrections
folded in: UID bootstrap semantics (§5.7.1, §8, §9) and provider
revocation reality (§4.6, §7.2, §10).
Branch: `m8-imap-integration` (from `main` @ `5a03f59`)

## 1. Intent & why

M5 shipped the *shape* of the inbound-mail pipeline — an `ImapClient`
abstraction with a `FakeImap` double, a pure rule-based `classify()`,
token/threading linking, and an `email_poll` job — but the only "real"
path is a thin operator-level client driven by `UNVEIL_IMAP_*` env vars
(one shared mailbox, sequence numbers, no timeouts, silent error
swallowing, `\Seen` side effects, and every fetched message persisted).

The owner wants a production-capable, **per-user** mailbox integration:
users connect their own mailbox (Gmail, Outlook, generic IMAP), Unveil
polls it safely, and only removal-request-relevant mail is processed —
with raw bodies, unrelated correspondence, and attachments never
persisted, credentials encrypted with documented key management and
revocation, and an honest label on what is and is not live-tested.

## 2. Goals / non-goals / anti-goals

**Goals**

- Per-user `MailboxConnection` with provider-specific auth adapters
  (app passwords where providers allow; full OAuth2 authorization-code
  + PKCE for Gmail and Outlook — owner picked this scope, option B).
- Production IMAP client on the preserved `ImapClient` abstraction:
  TLS certificate validation, socket timeouts, UID-based sync with
  UIDVALIDITY epochs, bounded retrieval, safe MIME parsing,
  reconnection/failure handling. Read-only mailbox semantics.
- Header-first processing: message bodies are downloaded **only** for
  messages that link to an owner-scoped removal request.
- Privacy pipeline: unlinkable mail is dropped without persistence;
  snippets redacted; no attachments; no credentials/tokens in logs.
- Classification hardening tests: phishing, malformed, duplicates,
  forged threading headers — on the preserved 8 classes.
- Website: mailbox connection page in the frozen M4e design system
  (provider selection, instructions, status, permission explanation,
  disconnect/revoke, last-sync status, clear errors), plus a read-only
  "Inbound responses" section on removal-request detail pages
  (owner ruling, §5.7).
- Synthetic-only testing: a protocol-level fake IMAP server and a fake
  OAuth token endpoint. No live mailbox or provider access.

**Non-goals**

- Live testing against real providers or real mailboxes (blocked on
  owner authorization + a dedicated synthetic test mailbox; remains a
  documented blocker, exactly as in M5).
- IDLE / push: rejected (see §4.4). Polling only.
- Sending mail from the connected mailbox (inbound only).
- OAuth for arbitrary providers beyond Gmail/Outlook (generic IMAP is
  app-password/TLS only, honestly labeled).
- Mailbox-wide search, labels, folders other than INBOX.
- Key rotation (still unimplemented project-wide; `v1:` prefix reserved).

**Anti-goals**

- Never ask for a user's primary email password (Outlook does not accept
  one anyway; Gmail app passwords are a 2FA-gated scoped credential).
- Never let an inbound message drive an action outside the fixed
  classification→state whitelist.
- Never silently re-poll a connection in an error state.
- Never claim a provider's OAuth works "for real" until live-tested;
  until then the label is *implemented, synthetically tested, not
  live-verified* (same honesty convention as M6 adapters).

## 3. Constraints

- Stdlib + existing deps only: `imaplib`, `ssl`, `email`, `urllib`,
  `secrets`, `hashlib`; `cryptography` (already present, for the vault).
  No new pip packages. No Redis/queues/daemons — the tick-loop
  scheduler is the only runtime.
- Preserve `ImapClient` ABC and `FakeImap` (existing tests and the M5
  pipeline keep working).
- Preserve the 8 classification classes and the rule
  `removal_confirmed ⇒ BROKER_CLAIMS_REMOVED` only (never
  `VERIFIED_REMOVED` from email).
- Credentials encrypted with `core/crypto.py` AES-256-GCM
  (`encrypt_text`/`decrypt_text`), AAD-bound to the owning user and
  connection, mirroring the discovery-identifier pattern.
- Frozen M4e visual design: new page uses existing design-system
  classes only (`card`, `btn`, `text-ink`, `text-muted`, spacing).
- M7 rate limiting applies to new mutating endpoints.
- No secrets in logs or job payloads; job payloads carry only ids.

## 4. Research findings (summary)

Full write-up ships as `docs/research/m8-imap-research.md` during
implementation. Key facts that constrain the design (verified
2026-12-28):

### 4.1 Provider authentication reality

| Provider | App password over IMAP | OAuth2 (XOAUTH2) | Notes |
|---|---|---|---|
| Gmail (personal) | ✅ works (requires 2-Step Verification) | ✅ recommended | IMAP always on since Jan 2025 |
| Google Workspace | ⚠️ legacy passwords dead since 2025-03-14; app passwords remain the exception | ✅ required in practice | admins can further restrict |
| Outlook.com / Hotmail / Live / MSN | ❌ **dead since 2024-09-16** — Microsoft rejects any password (incl. app passwords) over IMAP | ✅ **only** way in | POP/IMAP disabled by default; user must enable in settings |
| Generic IMAP (self-hosted, Fastmail, etc.) | ✅ typical | varies | TLS required by policy here |

Consequences: Outlook support **requires** OAuth2; Gmail can ship on
app passwords immediately with OAuth2 as the preferred path; the UI must
never present "enter your email password" for Outlook.

### 4.2 XOAUTH2 mechanics

`imaplib.IMAP4_SSL.authenticate("XOAUTH2", authenticator)` where the
authenticator returns `b"user=<addr>\x01auth=Bearer <token>\x01\x01"`.
Google: authorize `https://accounts.google.com/o/oauth2/v2/auth`, token
`https://oauth2.googleapis.com/token`, scope
`https://www.googleapis.com/auth/gmail.readonly` (sufficient — Unveil
only reads; readonly also constrains IMAP to read operations).
**Post-review correction (2026-12-28):** the Google consent URL must
also carry `access_type=offline` (and `prompt=consent`) — Google's
mechanism for issuing a refresh token is a *parameter*, not a scope;
without it Gmail OAuth connections die at first access-token expiry
(adversarial review, Important #1). Implemented as
`ProviderAdapter.extra_auth_params`.
Microsoft: `https://login.microsoftonline.com/common/oauth2/v2.0/...`,
scope `https://outlook.office.com/IMAP.AccessAsUser.All offline_access`
(`offline_access` required for refresh tokens). Authorization-code +
PKCE (S256) for both. Per-deployment client id/secret via env vars;
if unset, that provider's OAuth option is hidden with an operator note.

### 4.3 IMAP sync semantics

Sequence numbers shift when mail is deleted/moved — unusable as a
cursor. UIDs are stable **within a UIDVALIDITY epoch**; a validity
change means UIDs were reissued and the cursor must reset. `STATUS
INBOX (UIDVALIDITY UIDNEXT)` exposes both. Fetching `RFC822` sets
`\Seen` as a side effect; `BODY.PEEK[...]` and `EXAMINE` (read-only
select) avoid mutating the user's mailbox. Unveil must never modify
mailbox state.

### 4.4 IDLE vs polling

IDLE requires a long-lived connection per mailbox and a resident worker
— incompatible with the tick-loop scheduler (claim → run → exit, no
daemons, portable to cron/Task Scheduler). Polling at a configurable
interval (default 15 min) with UID cursors is the right fit; IDLE is
documented as a possible future addition behind the same client
interface.

### 4.5 Threading & forgery

`Message-ID` / `In-Reply-To` / `References` are attacker-controllable.
Threading is a **linking signal, never a trust signal**: a forged
thread reference can only attach a message to a request the sender could
not otherwise affect, and classification of linked mail is already
treated as untrusted (broker claims ≠ verification). The subject reply
token `[UVR-<token>]` is the primary link (unforgeable without knowing
the token); threading is the fallback. Tests cover forged headers.

### 4.6 Token revocation reality (verified 2026-12-28, authoritative sources)

- **Google: official revocation endpoint exists.** `POST
  https://oauth2.googleapis.com/revoke` with form parameter `token`
  (access or refresh). Published in Google's OAuth server discovery
  metadata (`revocation_endpoint`) and documented at
  developers.google.com (Google Identity / OAuth web-server flow).
  HTTP 200 on success (and on already-invalid tokens); revoking an
  access token that has a corresponding refresh token also revokes the
  refresh token. Implementation: best-effort call on disconnect
  (10 s timeout, failures ignored, logged without content). Cannot be
  live-verified without credentials ⇒ carries the standard
  *implemented + synthetically tested, not live-verified* label.
- **Microsoft: no app-callable revocation endpoint for personal
  accounts.** Verified via Microsoft Learn + Microsoft Q&A (2025):
  there is no Graph API to revoke consent programmatically for MSA
  (@outlook.com/@hotmail.com) accounts; `revokeSignInSessions` is
  admin-only, does not support personal accounts, and would revoke
  *all* of a user's sessions, not one app's grant; M365 access tokens
  are not revocable by design (they expire). Users remove app access
  manually at `account.live.com/consent/Manage`. Consequence: Unveil
  **must not claim provider-side revocation for Outlook** — disconnect
  is local credential deletion only, and the UI shows static guidance
  pointing users to the Microsoft consent-management page.
- **Design rule:** local credential deletion is always performed and
  is the guarantee; provider-side revocation is offered only where a
  provider documents an app-callable endpoint (Google only), is
  best-effort, and is labeled as such in UI and docs. UI and docs
  always distinguish "removed Unveil's stored credentials" from
  "revoked access at the provider".

## 5. Approaches considered

### 5.1 OAuth2 scope (owner's decision)

- **A. App passwords only.** Smallest; Outlook cannot work at all;
  conflicts with "prioritize secure OAuth2 where practical".
- **B. App passwords where allowed + full OAuth2 (authorization-code +
  PKCE) for Gmail & Outlook.** ✅ **Chosen by the owner.** Only option
  where Outlook works and nobody is asked for a primary password. Costs:
  consent callback endpoints, token storage/refresh/revocation,
  per-deployment client registration env vars.
- **C. OAuth2 without a consent flow (operator pastes tokens).** Less
  code, awkward UX, still needs token lifecycle.

### 5.2 Client architecture (builder call — mine)

Upgrade `RealImapClient` **in place** (same class name and legacy
constructor signature `host, port, user, password, use_ssl`, extended
with optional auth-adapter/token parameters) rather than adding a
parallel production class. Rationale: one real client to audit; the
operator env-var path and per-user connections share it; `ImapClient`
ABC and `FakeImap` untouched. The old client's weaknesses (no timeout,
sequence numbers, `\Seen` side effects, RFC822-everything) are exactly
what gets fixed.

### 5.3 Sync strategy (builder call — mine)

**UID cursor + UIDVALIDITY epochs**, not `\Seen` flags. The production
client opens INBOX with `EXAMINE` (read-only) and never issues `STORE`;
polls fetch `UID cursor+1:*`. Rationale: never mutates the user's
mailbox (privacy + safety), stable across other mail clients, and gives
natural duplicate detection. `FakeImap.mark_seen` stays for the legacy
operator path and existing tests.

### 5.4 Body-retrieval strategy (builder call — mine)

**Header-first.** Each candidate UID is fetched header-only
(`BODY.PEEK[HEADER.FIELDS (...)]` for Subject/From/Message-ID/
In-Reply-To/References/Auto-Submitted/Precedence/Status/X-DSN-Action);
linking is attempted; **only linked messages** get a size check
(`RFC822.SIZE`) and body fetch. Rationale: unrelated mail bodies are
never downloaded — the strongest available privacy property, and it
bounds bandwidth. Linked-but-oversized mail is persisted as a marker
row (classification `ambiguous`, snippet noting the limit) because it
*is* relevant.

### 5.5 Unlinkable mail (accepted with owner)

Current M5 behavior persists an `InboundMessage` for every fetched
message. New rule per the task's privacy constraints: **unlinkable
messages are classified in memory, counted in the job log line, and
dropped — never persisted.** This is a product-wide rule from the task
spec ("do not store unrelated correspondence") and therefore applies
to **both** the per-user and the operator env-var branch: the operator
branch keeps its client/config path but runs the same pipeline, so its
persistence behavior changes (existing tests pinning M5
persist-everything for unlinked mail get updated — called out in the
commit). Trade-off accepted by the owner: a broker that strips both the
subject token and threading refs produces a missed reply. Mitigation
documented: the token is embedded in the outbound subject and the
Message-ID is stored on `SubmissionAttempt.delivery_ref` at send time,
so well-behaved brokers link fine.

### 5.6 Confidence gating (builder call — mine; fixes an M5 inconsistency)

The M5 spec (§8.2) says low-confidence classifications are recorded
without automatic transitions, but `email_poll_handler` transitions on
any confidence. This design implements the spec's intent: **only
`confidence == "high"` triggers automatic state transitions**;
medium/low are recorded and surface for user review. This slightly
changes M5 behavior (medium-confidence `processing`/`removal_confirmed`
no longer auto-transition) — owner-confirmed 2026-12-28 (§5.7).

### 5.7 Owner rulings on review questions (2026-12-28)

The owner ruled on the builder review's three owner-facing questions
and accepted five builder decisions. These are binding on the design:

1. **Initial sync is forward-only; the cursor stores `UIDNEXT`.** At
   bootstrap (trial login, or the first poll when connect couldn't
   capture it — unverified/timeout, OAuth callback) the connection
   stores the server's `UIDNEXT` as its cursor, with the explicit
   semantics: *the next UID the server will assign*. Sync searches
   **inclusively from the cursor** (`UID SEARCH UID <cursor>:*`), and
   after processing a message up to UID U the cursor becomes U+1.
   Because `UIDNEXT` is one above every existing UID, all pre-existing
   mail is skipped, while the first message arriving after connect
   (whose UID equals the stored cursor) **is** fetched. This resolves
   the off-by-one in the ruling's original wording: storing `UIDNEXT`
   and searching from `cursor+1` would skip the first post-connect
   message, contradicting the acceptance requirement that
   post-connect mail is processed; the inclusive search starting at
   "last existing UID + 1" is the coherent semantics. No historical
   backfill, no inbox sweep, no header scan of existing mail; broker
   replies that arrived before connect are documented as not
   processed. Consequence for UIDVALIDITY changes: the cursor is
   re-bootstrapped to the *new* epoch's `UIDNEXT` (forward-only from
   detection), never a resweep from 0 — mail re-uploaded during a
   rebuild gap is skipped and the reset is logged.
2. **Minimal review surface.** A read-only "Inbound responses" section
   on each removal-request detail page: classification, confidence,
   received timestamp, redacted snippet. Medium/low confidence never
   auto-transitions request state (§5.6, now owner-confirmed). No
   user-driven transitions from inbound mail — mail stays
   non-actionable beyond the fixed whitelist.
3. **Trial login at connect.** App-password connections are validated
   synchronously at connect time with a short (~10 s) timeout:
   auth failure ⇒ inline error, nothing saved; success ⇒ saved
   `active` + first poll enqueued; timeout/network uncertainty ⇒
   saved `unverified` ("couldn't verify yet; first poll will retry") +
   first poll enqueued. OAuth connections are validated by the consent
   redirect itself (successful token exchange ⇒ `active`).
4. **Accepted builder decisions:** first-poll enqueue + pending-job
   guard + collision-safe dedupe keys (§9); phone-like digit-sequence
   redaction in snippets (§9); unlinkable-message discard applied to
   both per-user and operator mailboxes (§5.5); `medium` formalized in
   confidence choices (§6.2); stray duplicate `@register_handler`
   cleanup (§14).

## 6. Data model

### 6.1 New: `MailboxConnection`

| Field | Type | Notes |
|---|---|---|
| `user` | FK User, CASCADE, related_name=`mailbox_connections` | isolation boundary |
| `provider` | CharField(16) choices `gmail`/`outlook`/`generic` | drives adapter + host defaults |
| `email_address` | EmailField | shown masked-ish in UI; not encrypted (needed for LOGIN/XOAUTH2 user=) |
| `auth_method` | CharField(16) choices `app_password`/`oauth2` | |
| `secret` | TextField | `v1:` ciphertext: app password, or JSON token bundle `{access_token, refresh_token, expires_at, scope}` for oauth2. AAD = `b"mailbox:<user_id>:<conn_id>"` |
| `imap_host`, `imap_port` | CharField(255)/int null | overrides for `generic`; else from provider adapter |
| `status` | CharField(16) `active`/`unverified`/`error` | error ⇒ polling stops until user reconnects; unverified ⇒ polls proceed and promote to `active` on first successful sync (§5.7) |
| `consecutive_auth_failures` | PositiveSmallInt default 0 | ≥3 ⇒ status=error |
| `uid_validity` | CharField(64) default "" | epoch of last sync |
| `last_uid` | BigIntegerField default 0 | UID cursor, explicit semantics: **the next UID eligible for processing** — `UIDNEXT` at bootstrap, `max processed + 1` after sync (§5.7); searches are inclusive from this value |
| `last_sync_at` | DateTime null | |
| `last_sync_status` | CharField(16) `never`/`ok`/`error` | |
| `last_error` | CharField(500) default "" | **redacted** message only, never exceptions with credentials |
| `created_at`/`updated_at` | auto | |

`Meta`: `unique_together (user, email_address)`; ordering `-created_at`.
Account deletion cascades (ciphertext gone).

### 6.2 `InboundMessage` additions

- Formalize `"medium"` in `CONFIDENCE_CHOICES` via the same migration:
  `classify()` has returned `medium` since M5 while the choices list
  only offers `high`/`low`; §5.6 makes medium a first-class gating
  tier, so the model must admit it.
- `mailbox_connection` FK null SET_NULL related_name=`inbound_messages`
  (history survives disconnect; unlinkable mail never created rows anyway).
- `source_uid` CharField(32) default "" and `uid_validity` CharField(64)
  default "" — provenance for dedupe/audit.
- Duplicate detection: (a) UID cursor makes same-UID refetch impossible
  within an epoch; (b) before persisting a linked message with a
  non-empty `Message-ID`, check for an existing row with the same
  `(mailbox_connection, message_id)` and skip. App-level check is
  sufficient because per-connection polls are serialized by dedupe keys
  (concurrent same-window overlap is tolerated and harmless).

### 6.3 Migration

One migration adding the model + fields (+ the `medium` confidence
choice, §6.2). No backfill. The operator env-var path
(`UNVEIL_IMAP_*`) continues to work as a system mailbox with the same
client/config, but adopts the §5.5 pipeline privacy rules.

## 7. Authentication & provider adapters

### 7.1 `core/mail/providers.py`

Declarative `ProviderAdapter` registry (small dict, no plugin system):

- `gmail`: host `imap.gmail.com:993`, auth methods
  `app_password` + `oauth2`, scopes/ endpoints per §4.2, instruction
  text (app password requires 2-Step Verification; link to Google
  account app-passwords page as text, no live fetch).
- `outlook`: host `outlook.office365.com:993`, auth method `oauth2`
  **only**; instructions explain IMAP must be enabled in Microsoft
  account settings and that passwords/app passwords are not accepted.
- `generic`: user-supplied host/port (TLS-only, port ≥ 993 default),
  auth method `app_password` (labeled "password or app password —
  never your primary account password if the provider offers app
  passwords").

If OAuth client env vars are unset for a provider, the website hides
that provider's OAuth button and shows an operator note ("this
deployment has no Google/Microsoft OAuth configured").

### 7.2 `core/mail/oauth.py`

- Consent start: build authorize URL (authorization_code + PKCE S256 +
  `state` + `offline_access` where required); PKCE verifier, state,
  user id, and redirect URI stored in the **user's session**
  (double-submit: state param must match session value). No state in
  DB, no secrets in URLs beyond the standard code flow.
- Callback: validate state, exchange code at the token endpoint
  (`urllib`, POST, 15 s timeout, response size-capped), extract tokens,
  store encrypted (§6.1), create/refresh the `MailboxConnection` as
  `active` (consent + successful token exchange is the validation,
  §5.7), redirect to `/mailbox/` with a generic success/error
  message. The sync cursor is not fetched during the callback; the
  first poll adopts the server epoch forward-only (§9 step 4).
- Refresh: before a poll, if `expires_at` ≤ now + 120 s, refresh via
  the token endpoint; on `invalid_grant` (user revoked / token
  rotated-away) ⇒ `status=error`, `last_error="reauthorization
  required"` — this is the revocation-detection path.
- Revocation on disconnect (§4.6): **Google** — best-effort `POST
  https://oauth2.googleapis.com/revoke` with the stored refresh token
  (10 s timeout; HTTP 200 = success; failures ignored, logged without
  content). **Microsoft/Outlook — no provider-side revocation call is
  made**: Microsoft exposes no app-callable revocation endpoint for
  personal accounts (§4.6); disconnect is local deletion only, and the
  UI shows static manual guidance (account.live.com/consent/Manage).
  **Local ciphertext deletion is always the guarantee**, performed
  first for every provider; UI and docs distinguish "removed stored
  credentials" from "revoked at the provider".
- Tokens are never logged, never placed in job payloads, and error
  paths redact provider responses: only the HTTP status and the
  provider's machine `error` code are stored; free-text
  `error_description` is never persisted.

### 7.3 Key management & revocation behavior (documented)

- Master key: `UNVEIL_MASTER_KEY` (existing vault; prod-enforced
  strength). Ciphertext AAD binds to user+connection: transplanting a
  `secret` to another row/user fails decryption (test pins this).
- Key rotation remains unimplemented project-wide (`v1:` prefix
  reserved); rotating the master key orphans mailbox secrets exactly as
  it orphans profile ciphertext — documented in the same place.
- User-visible revocation: **Disconnect** deletes the row (ciphertext
  unrecoverable) + best-effort provider-side revoke. Provider-side
  revocation by the user (Google account permissions / Microsoft
  account apps) is detected on next refresh/poll (`invalid_grant` /
  `AUTHENTICATIONFAILED`) and surfaces as `status=error` with a
  reconnect prompt.

## 8. Production IMAP client (`RealImapClient`, upgraded)

Constructor (legacy-compatible): `RealImapClient(host, port, user,
password, use_ssl=True, *, timeout=30, oauth2_token=None,
ssl_context=None)`. `ssl_context=None` ⇒ `ssl.create_default_context()`
(certificate + hostname validation ON; **no code path disables
verification** — the `ssl_context` parameter exists solely for tests
against the synthetic CA and is documented as such).

Behavior:

- Connect with socket timeout (default 30 s, env
  `UNVEIL_IMAP_TIMEOUT_SECONDS`); login via `LOGIN` (app password) or
  `AUTHENTICATE XOAUTH2` (§4.2 bearer string).
- `EXAMINE INBOX` (read-only). Never `STORE`, never `EXPUNGE`.
- `STATUS INBOX (UIDVALIDITY UIDNEXT)` for epoch + highest UID;
  `UIDNEXT` initializes the forward-only cursor at connect /
  trial-login time (§5.7).
- New method `fetch_since(cursor_uid, max_messages=50)` returning
  `[(uid, headers_dict)]` via `UID SEARCH UID <cursor_uid>:*`
  (**inclusive** — the cursor is "the next UID eligible for
  processing", §5.7; bounded, ascending) + per-UID header-only
  `BODY.PEEK[HEADER.FIELDS (...)]`.
- New method `fetch_body(uid, max_size_bytes)` — caller checks
  `UID FETCH <uid> (RFC822.SIZE)` first; over-limit UIDs are skipped
  before any body download; otherwise `BODY.PEEK[]`, parsed with
  `email.message_from_bytes(policy=default)` inside try/except
  (malformed ⇒ caller treats as ambiguous).
- `close()` idempotent logout; every poll uses a fresh connection
  (stateless polling); on transient socket errors the *job* retries
  (bounded, existing backoff), the client itself does not infinitely
  reconnect.
- Legacy `fetch_unseen`/`mark_seen` kept (delegating to the new
  internals where sensible) so the operator path and `FakeImap`-based
  tests keep working.

## 9. Polling pipeline (per-user)

`email_poll_handler` grows a per-user branch; payload
`{"connection_id": <pk>}` (ids only — no secrets). The operator
env-var branch keeps its config/client path but runs the **same
pipeline and privacy rules** (§5.5), so unlinked system-mailbox mail is
no longer persisted there either.

Per poll, for connection `c` owned by user `u`:

1. If `c.status == "error"` ⇒ complete job immediately (no silent
   re-polling; UI shows the reconnect prompt). `unverified`
   connections poll normally and promote to `active` on the first
   successful sync (§5.7).
2. Decrypt `c.secret` (AAD `mailbox:<u.id>:<c.id>`); `VaultError` ⇒
   `status=error`, `last_error="credential decryption failed"`,
   complete (operator-domain problem, retrying won't help).
3. OAuth2: refresh if near expiry (§7.2); refresh failure ⇒
   `status=error`.
4. Connect + EXAMINE + STATUS. A stored `uid_validity` of "" or a
   mismatch ⇒ adopt the server epoch and set the cursor to the new
   `UIDNEXT` (forward-only from detection; never resweep from 0 —
   owner ruling §5.7); log the adoption/reset. Match ⇒ continue from
   `last_uid`.
5. `fetch_since(c.last_uid, max_messages=50)`.
6. Per message: link (subject token → `Message-ID`/`References` →
   `SubmissionAttempt.delivery_ref`; owner-scoped exactly as today).
   **Unlinkable ⇒ drop** (counted, not persisted, body never fetched).
   Linked ⇒ size-check + body fetch ⇒ `classify()` ⇒ dedupe check ⇒
   persist `InboundMessage` (connection FK, uid, validity, message_id,
   classification, confidence, redacted snippet ≤500) ⇒ if
   `confidence == "high"` and a state mapping exists and
   `can_transition` ⇒ `transition(actor=None)` + audit event (existing
   pattern). `removal_confirmed` ⇒ `BROKER_CLAIMS_REMOVED` only.
7. Advance `c.last_uid` to `max processed UID + 1` (next eligible
   UID; unchanged when nothing was processed); update
   `last_sync_at`/`last_sync_status`/`last_error` (redacted); reset
   `consecutive_auth_failures` on success.
8. Failure mapping: `AUTHENTICATIONFAILED`/`LOGIN` failure ⇒
   `consecutive_auth_failures += 1`; ≥3 ⇒ `status=error`
   (`last_error="authentication failed — reconnect required"`).
   Socket/timeout/temporary ⇒ `job.fail("transient", ...)` (scheduler
   backoff handles retries). Anything else ⇒ transient unless
   deterministic. **Exception text is redacted before storage**
   (no credentials/tokens in `last_error` or `job.last_error`).
9. Self-reschedule: `create_dedupe(job_type="email_poll",
   payload={"connection_id": c.pk},
   dedupe_key=f"mailpoll:{c.pk}:{run_at:%Y%m%d%H%M}",
   run_at=now+interval, owner=c.user)` with interval
   `UNVEIL_MAIL_POLL_INTERVAL_MINUTES` (default 15), guarded by the
   pending-job check described below (bootstrap & pile-up
   prevention).
10. `poll_mailbox` command gains `--connection <pk>` / `--all` modes
    that enqueue per-user jobs (existing no-arg behavior preserved).

**No arbitrary actions from message content:** the only side effects are
the fixed classification→state whitelist, audit rows, and redacted
InboundMessage rows. No URLs in mail are fetched, no templates render
mail content, header values are sanitized (CR/LF stripped) before any
logging, attachments are ignored entirely (not parsed, not counted
toward storage).

**Bootstrap & pile-up prevention (builder call, resolves review Q2):**
the *first* `email_poll` job for a connection is enqueued by the
connect endpoint / OAuth callback itself (`run_at = now`,
`owner = connection.user`). The self-reschedule (step 9) uses a unique
dedupe key derived from the successor's `run_at`
(`mailpoll:{pk}:{run_at:%Y%m%d%H%M}`), and before enqueuing a
successor the handler checks whether a pending/running `email_poll`
job with `payload__connection_id == c.pk` already exists — if so it
skips. A transient-failed job retries the *same row* via scheduler
backoff, so the guard prevents double-scheduling alongside it, and the
unique key prevents the stall-collision a coarse time bucket would
cause.

**Snippet redaction (builder call, resolves review Q4):** `_snippet`
currently scrubs email addresses only, while the permission card
promises phone scrubbing. M8 extends redaction to phone-like digit
sequences (conservative pattern: optional `+`, 7+ digits with common
separators) so the promise matches the code; over-redaction of digit
runs (reference/order numbers) is acceptable for a privacy-first
product. `core/mail/classify.py` + its tests are in scope (§13).

## 10. Website — `/mailbox/`

Routes (all login-required except the OAuth callback, which validates
session state + CSRF via the existing middleware):

- `GET /mailbox/` — connection list (provider, masked address, status,
  last sync time + result, last error) + "Connect a mailbox" form +
  permission explanation card + link back from settings page.
- `POST /mailbox/connect/` — provider select, email, app password (or
  redirect to OAuth start). App-password connections are validated by
  **trial login** (owner ruling §5.7): ~10 s timeout; auth failure ⇒
  inline error, nothing saved; success ⇒ saved `active` + first poll
  enqueued; timeout/network uncertainty ⇒ saved `unverified`
  ("couldn't verify yet; first poll will retry") + first poll
  enqueued. OAuth connections are created `active` by the callback on
  successful token exchange. Rate-limited per user
  (`UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR`, default 10).
- `GET /mailbox/oauth/<provider>/start/` — build consent URL, stash
  PKCE/state in session, redirect to provider.
- `GET /mailbox/oauth/<provider>/callback/` — validate state, exchange
  code, persist connection, redirect with generic status.
- `POST /mailbox/<pk>/disconnect/` — deletes the row first (local
  credential erasure is the guarantee, every provider), then
  best-effort Google-side revocation for Google OAuth connections
  only (§4.6); Outlook connections get static manual guidance instead
  (no provider-side claim). Pending `email_poll` jobs for the deleted
  connection are cancelled (guarded UPDATE); a job already running
  re-checks the connection and completes as a no-op. Confirm via the
  existing confirm-button pattern. UI copy always distinguishes
  "removed Unveil's stored credentials" from "revoked at the
  provider".
- Removal-request detail page (`/removal-requests/<pk>/`) gains a
  read-only **Inbound responses** section (owner ruling §5.7):
  classification, confidence, received time, redacted snippet, from
  owner-scoped `InboundMessage` rows. No controls — inbound mail is
  never actionable beyond the fixed whitelist.

Permission explanation (plain language, shown on the page): Unveil
checks the inbox read-only at a fixed interval; mail that was already
in the inbox when you connect is **not** processed — only new mail;
it downloads message headers for every new message and the **body only
of messages that reply to a removal request you submitted**; it stores
the classification and a redacted snippet (emails and phone-like
numbers scrubbed), never the raw message or attachments; it never
changes mail flags or moves/deletes mail; you can disconnect and erase
stored credentials at any time — for Google, disconnecting also
attempts to revoke Unveil's access at Google (best effort); Microsoft
requires removing the app from your Microsoft account manually, and
the disconnect screen says so.

Design: existing design-system classes only (`card`, `btn btn-accent`,
`btn btn-danger`, `text-ink`, `text-muted`, `space-y-3`, ...),
sentence-case copy, no emoji — matches `settings.html`. Provider
instructions are static template text per provider (no live fetching).

## 11. Testing strategy (synthetic only)

### 11.1 Protocol-level fake IMAP server

`core/tests/imap_test_server.py`: in-process threaded server speaking
the minimal IMAP4rev1 subset the client uses — `CAPABILITY`, `LOGIN`,
`AUTHENTICATE XOAUTH2` (validates bearer format + expected token),
`EXAMINE`, `STATUS (UIDVALIDITY UIDNEXT)`, `UID SEARCH`, `UID FETCH`
(`RFC822.SIZE`, `BODY.PEEK[HEADER...]`, `BODY.PEEK[]`), `LOGOUT`,
`NOOP` — over a loopback socket wrapped in TLS with a self-signed cert
generated in-test via `cryptography`; the client under test receives an
`ssl_context` trusting that cert (production path keeps default
validation; a test asserts the default context verifies and rejects
unknown CAs). The server records every command per connection so tests
can assert **no body fetch for unlinkable mail**, **no STORE/EXPUNGE
ever**, and bounded fetch counts. Deterministic: fixed mailboxes,
fixed UIDs, injectable delays for timeout tests, injectable
`AUTHENTICATIONFAILED` responses.

### 11.2 Fake OAuth provider

`core/tests/oauth_test_server.py`-style loopback HTTP server (or
`unittest.mock` on the urllib layer — builder's choice, must be
deterministic): authorize-URL construction, PKCE S256 correctness,
state mismatch rejection, code exchange, token refresh, `invalid_grant`
⇒ error status, revocation call, size-capped/timeout token responses.
**Never** real Google/Microsoft endpoints in tests (assert by
monkeypatching endpoint constants).

### 11.3 Test matrix

- Client: connect/auth (both methods), TLS context defaults, timeouts,
  bounded max_messages/size, malformed MIME, header-only fetch for
  linking, body fetch only when linked, logout/close idempotence,
  transient-error retry via job.
- **Forward-only bootstrap suite (owner list, server-asserted):**
  empty mailbox; mailbox with several existing messages (all skipped);
  messages arriving after connection (fetched inclusively from the
  stored `UIDNEXT` cursor); UID gaps (pre-existing gaps never fetched);
  repeated bootstrap and reconnect (cursor idempotent, no double
  fetch, UIDVALIDITY re-bootstrap forward-only); **no accidental
  historical backfill** (server asserts the searched UID range starts
  at the stored cursor).
- Pipeline: all 8 classes via synthetic mail; **phishing** (spoofed
  From + removal claim, unlinked ⇒ dropped; linked ⇒ broker-claim only),
  **malformed**, **duplicates** (same UID; same Message-ID new UID),
  **forged tokens** (wrong/absent subject token ⇒ no link), **forged
  threading headers + cross-user association attempts** (References /
  In-Reply-To pointing at another user's delivery_ref ⇒ owner-scope
  rejects; sender address or subject alone never links),
  **unlinkable-dropped in BOTH per-user and operator branches**
  (server-asserted: no body fetch, no row), first-poll bootstrap via
  connect/callback, pending-job guard prevents duplicates, transient
  failure retries a single successor, low/medium confidence ⇒ no
  auto-transition, high ⇒ transition; `removal_confirmed` never
  `VERIFIED_REMOVED` (pinned).
- Security: no credential/token/secret substring in captured logs
  (`assertLogs` + job `last_error` + audit rows), no message bodies or
  unrelated correspondence in logs, AAD transplant fails, rate limit on
  connect, OAuth callback state validation, **callback replay /
  authorization-code reuse** (single-use state; second callback
  rejected), CSRF on POSTs, **disconnect semantics** (local ciphertext
  deletion always; Google ⇒ best-effort revocation call to the
  synthetic endpoint with the correct token; Microsoft ⇒ **asserted no
  revocation call is made**; pending jobs cancelled; polling stops),
  error-connection stops polling, **account deletion cascades**
  (connections + ciphertext + InboundMessage references).
- Web: page renders with design-system classes, provider selection,
  instructions per provider, OAuth button hidden when env unset,
  disconnect flow, last-sync display, **trial-login connect paths
  (auth failure ⇒ inline error + no row; success ⇒ `active` + first
  poll enqueued; timeout ⇒ `unverified` + first poll enqueued)**,
  **Inbound responses section renders classification/confidence/time/
  redacted snippet, owner-scoped, with no controls**.
- `FakeImap` + existing M5 mail tests keep passing unchanged (except
  the confidence-gating change in §5.6 and the operator-branch
  persistence change in §5.5, which existing tests may pin — builder
  must check and update those assertions deliberately).

### 11.4 Live testing (blocked, documented)

No live IMAP server, no real provider endpoints, no owner or user
mailboxes. The dedicated-synthetic-test-mailbox smoke test remains an
owner-authorization blocker, documented in the research doc and
CHANGELOG exactly as M5 did.

## 12. Configuration (env vars)

| Var | Default | Purpose |
|---|---|---|
| `UNVEIL_OAUTH_GOOGLE_CLIENT_ID` / `_SECRET` | unset | enables Gmail OAuth (hidden if unset) |
| `UNVEIL_OAUTH_MICROSOFT_CLIENT_ID` / `_SECRET` | unset | enables Outlook OAuth (hidden if unset) |
| `UNVEIL_MAIL_POLL_INTERVAL_MINUTES` | 15 | per-connection reschedule interval |
| `UNVEIL_IMAP_TIMEOUT_SECONDS` | 30 | socket timeout |
| `UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR` | 10 | connect-endpoint limit (M7 layer) |
| `UNVEIL_IMAP_HOST/PORT/USER/PASSWORD/SSL` | unset | unchanged operator/system-mailbox path |

`.env.example` and settings comment block updated accordingly. No
secrets committed; example file uses placeholders.

## 13. Deliverables & docs

- Code: `core/mail/{client,providers,oauth,pipeline}.py` (pipeline split
  out of `core/jobs.py` handler at builder's discretion),
  `core/mail/classify.py` (phone-redaction extension, §9), models +
  migration, views/urls/templates (mailbox page **and the removal-
  request detail template + view context for the Inbound responses
  section, §5.7**), management-command updates.
- Tests: §11 matrix.
- Docs: `docs/research/m8-imap-research.md` (full §4 research with
  sources + dates); `docs/security/threat-model.md` rows for mailbox
  threats (credential theft at rest, malicious broker mail, forged
  threading, mailbox-as-oracle); CHANGELOG; PROJECT.md/roadmap sync;
  `.env.example`.
- Honesty labels: OAuth2 + app-password paths marked *implemented,
  synthetically tested, not live-verified* everywhere they appear
  (docs, UI tooltips for the OAuth note, CHANGELOG).

## 14. Left to the builder

- Exact instruction-text wording per provider (must not link-fetch;
  static copy only).
- Error-message strings (must stay redaction-safe).
- Whether the pipeline lives in `core/mail/pipeline.py` or stays in
  `core/jobs.py` (keep `email_poll_handler` as the registered entry).
- Fake-IMAP-server granularity (command-level vs mailbox-level
  fixtures), and whether the OAuth fake is a socket server or a urllib
  mock.
- Migration numbering/naming per repo convention.
- Any incidental test-assertion updates required by §5.6 confidence
  gating and §5.5 operator-branch persistence (must be called out in
  the commit message).
- Cleanup: remove the stray duplicate `@register_handler("email_poll")`
  above `_get_imap_client` in `core/jobs.py` (currently masked by
  last-wins registration; found during design review).

## 15. Out of scope / future

IDLE push, key rotation + re-encryption tooling, mailbox-wide features
(folders, labels, search), sending from the connected mailbox, OAuth
for more providers, live smoke test (owner blocker), anomaly detection
on mailbox behavior.
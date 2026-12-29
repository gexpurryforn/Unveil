# M8 Research — Real IMAP Mailbox Integration

Date: 2026-12-28 (web sources accessed this date). Companion to
`docs/superpowers/specs/2026-12-28-imap-mailbox-integration-design.md`.

Purpose: record the provider/protocol facts that shaped the M8 design,
with sources, so future changes don't re-litigate them from memory.

## 1. Provider authentication reality

| Provider | App password over IMAP | OAuth2 (XOAUTH2) | Notes |
|---|---|---|---|
| Gmail (personal) | ✅ works — requires 2-Step Verification on the account | ✅ recommended by Google | IMAP always enabled since Jan 2025 (no toggle) |
| Google Workspace | ⚠️ legacy/basic passwords dead; app passwords remain the exception | ✅ required in practice | Admins can further restrict IMAP |
| Outlook.com / Hotmail / Live / MSN | ❌ **dead since 2024-09-16** — Microsoft rejects any password (including app passwords) over IMAP | ✅ **only** way in | POP/IMAP disabled by default; user must enable in account settings |
| Generic IMAP (self-hosted, Fastmail, …) | ✅ typical | varies | Unveil policy: TLS required, port 993 default |

Sources:

- Microsoft, "Settings for IMAP4 access to Microsoft personal email
  accounts" (support.microsoft.com, page current 2026-12): "Outlook.com
  requires OAuth2/Modern Authentication for IMAP connections. Basic
  Authentication is no longer supported." Server:
  `outlook.office365.com:993`, SSL/TLS.
- Microsoft Tech Community, "Keeping our Outlook Personal Email Users
  Safe" (2024-06-11): Basic Auth deprecation for personal accounts
  effective 2024-09-16.
- Third-party verification (mailtag.app, 2026-10-26): app passwords
  still *creatable* for MSA but IMAP treats them as basic auth and
  rejects them; only OAuth works.
- Google Support, "Sign in with app passwords" (support.google.com/mail/
  answer/185833): app passwords are 16-digit codes, **only usable with
  2-Step Verification enabled**; Google recommends OAuth where possible.
- Google Support, "Add Gmail to another email client"
  (support.google.com/mail/answer/110318): starting January 2025 the
  "Enable IMAP" toggle is gone — IMAP access is always on.
- Google Workspace Admin Help, "About IMAP and POP clients" +
  "Transition from less secure apps to OAuth": from 2025-03-14 third-
  party password access is off for Google accounts; app passwords are
  the stated exception to OAuth.

**Consequences for Unveil:**

- Outlook support **requires** OAuth2. The UI must never present
  "enter your email password" for Outlook (it would be rejected anyway
  — and asking would violate the "never ask for a primary mailbox
  password" rule).
- Gmail can connect via app password today (2FA-gated, scoped,
  revocable at the account level) or via OAuth2 (preferred).
- Generic IMAP: app password / password, TLS-only.

## 2. OAuth2 mechanics (authorization code + PKCE)

- **Google**: authorize `https://accounts.google.com/o/oauth2/v2/auth`,
  token `https://oauth2.googleapis.com/token`, revoke
  `https://oauth2.googleapis.com/revoke` (also published in Google's
  OAuth server discovery metadata at
  `https://accounts.google.com/.well-known/oauth-authorization-server`
  as `revocation_endpoint`). Unveil requests scope
  `https://www.googleapis.com/auth/gmail.readonly` — read-only is
  sufficient (Unveil never writes mail) and also constrains IMAP to
  read operations.
- **Microsoft**: `https://login.microsoftonline.com/common/oauth2/v2/authorize`
  and `.../oauth2/v2.0/token`. Scope
  `https://outlook.office.com/IMAP.AccessAsUser.All offline_access`
  (`offline_access` is required to receive a refresh token).
- **PKCE (S256)** is used for both flows: verifier 43 chars from
  `secrets.token_urlsafe(32)`, challenge = unpadded base64url of
  SHA-256(verifier). Unveil is a confidential client (server-side web
  app), so the client secret is sent at the token endpoint; PKCE still
  protects the authorization-code exchange.
- **Refresh-token issuance differs by provider (correction found in
  adversarial review, 2026-12-28):** Google issues a refresh token
  only when the consent URL carries `access_type=offline` (a
  *parameter* — its scope list has no `offline_access`);
  `prompt=consent` forces re-consent so the refresh token is
  (re)issued instead of Google silently reusing a prior grant.
  Microsoft's mechanism is the `offline_access` **scope**. Unveil
  models this as `ProviderAdapter.extra_auth_params` (gmail:
  `access_type=offline`, `prompt=consent`; outlook: none) and pins
  both shapes with tests on the real adapters.
- **State**: random 128-bit token, single-use, bound to the user's
  session (verifier, email, user id, redirect URI). The session blob is
  popped before validation outcomes — replays die without a network
  call.
- **XOAUTH2 over IMAP**: `imaplib.authenticate("XOAUTH2", authenticator)`;
  wire format `user=<addr>\x01auth=Bearer <token>\x01\x01`, base64-encoded
  by imaplib itself (verified against CPython 3.11 `_Authenticator`:
  the authenticator returns raw bytes; imaplib base64-encodes in
  48-byte chunks, which concatenate to standard base64 because 48 is
  divisible by 3; the server challenge is base64-decoded before the
  authenticator sees it).

## 3. Token revocation reality (design rule: never promise what can't be done)

- **Google: app-callable revocation exists and is documented.**
  `POST https://oauth2.googleapis.com/revoke` with form parameter
  `token` (access or refresh). HTTP 200 on success (and on
  already-invalid tokens); revoking an access token that has a
  corresponding refresh token also revokes the refresh token.
  RFC 7009 posture. Unveil implements it as **best effort** on
  disconnect (10 s timeout; failures ignored; outcome logged without
  content). *Not live-verified* (no credentials in this environment) —
  labeled accordingly.
- **Microsoft: no app-callable revocation endpoint for personal
  accounts.** Verified via:
  - Microsoft Q&A (2025-09): "For Microsoft personal accounts (MSA,
    e.g. @outlook.com, @hotmail.com), the `servicePrincipals` API is
    not supported. … There is currently no Graph API to revoke consent
    programmatically for MSA accounts. Users must manually revoke access
    at https://account.live.com/consent/Manage."
  - Microsoft Learn, "Refresh tokens in the Microsoft identity
    platform": revocation happens through credential changes, user
    action, or admin action — there is no per-app token-revocation API
    for MSA.
  - Microsoft Learn / Q&A: `revokeSignInSessions` (Graph) is
    admin-only, **does not support personal accounts**, and revokes
    *all* of a user's sessions, not one app's grant — unusable here.
  - CISA BC-AD guidance: M365 access tokens are not revocable by
    design; they expire (~1 h).
  - Microsoft rotates refresh tokens on each refresh and does not
    immediately revoke the replaced token — Unveil persists the newest
    refresh token on every refresh (pinned by test).
  **Consequence:** for Outlook, disconnect is local credential
  deletion only; the UI shows static guidance pointing users at
  account.live.com/consent/Manage to remove the grant themselves.
- **Design rule (implemented):** local ciphertext deletion is always
  the guarantee; provider-side revocation is attempted only where a
  provider documents an app-callable endpoint (Google), labeled
  best-effort; UI and docs always distinguish "removed Unveil's stored
  credentials" from "revoked at the provider".

## 4. IMAP protocol semantics that shaped the client

- **UIDs vs sequence numbers:** sequence numbers shift when mail is
  deleted/moved; UIDs are stable within a UIDVALIDITY epoch. Cursors
  must be UID-based (RFC 3501 §2.3.1.1, §2.4.4).
- **UIDVALIDITY epochs:** a change means UIDs were reissued; the old
  cursor is meaningless. M8 adopts the new epoch and re-bootstraps the
  cursor to the new `UIDNEXT` (forward-only from detection; never a
  resweep — owner ruling).
- **Forward-only bootstrap (owner ruling):** the cursor stores
  `UIDNEXT` ("the next UID the server will assign"); sync searches
  **inclusively** from the cursor (`UID SEARCH UID <cursor>:*`), and
  after processing up to UID U the cursor becomes U+1. All pre-existing
  UIDs (< UIDNEXT) are skipped; the first message arriving after
  connect (UID == stored cursor) is fetched. Storing `UIDNEXT` while
  searching from `cursor+1` would skip the first post-connect message —
  the inclusive form is the coherent semantics.
- **Read-only mailbox:** `EXAMINE` (read-only select) + `BODY.PEEK[]`
  fetches never set `\Seen` and never permit `STORE`/`EXPUNGE`. The
  legacy operator env-var path keeps M5's `\Seen` workflow
  (`fetch_unseen`/`mark_seen` via read-write `SELECT`) — it is the
  operator's own system mailbox; per-user connections are strictly
  read-only.
- **STATUS:** `STATUS INBOX (UIDVALIDITY UIDNEXT)` provides epoch +
  next UID in one round trip; unreadable status degrades to a transient
  retry rather than guessing a sweep point.
- **Literal framing:** an IMAP literal is exactly `{n}` bytes followed
  by the continuation of the response; an extra CRLF before the closing
  `)` desynchronizes imaplib's trailer parsing (hit and fixed during
  M8 test-infrastructure development — the fake server documents it).
- **imaplib specifics (CPython 3.11):** `IMAP4`/`IMAP4_SSL` accept
  `timeout` (since 3.9); `login()` quotes the password on the wire;
  `IMAP4.abort` subclasses `IMAP4.error` (except-clause order matters:
  transient classes first); imaplib issues `CAPABILITY` during init.

## 5. IDLE vs polling

IDLE (RFC 2177) needs a long-lived connection per mailbox and a
resident worker pushing updates — incompatible with Unveil's tick-loop
scheduler (claim → run → exit; portable to cron/Task Scheduler; no
daemons, no Redis). **Decision: polling** at
`UNVEIL_MAIL_POLL_INTERVAL_MINUTES` (default 15) with UID cursors.
Cost: up to one interval of latency on broker replies — acceptable for
a workflow measured in days. IDLE remains a possible future addition
behind the same `ImapClient` interface.

## 6. Threading & forgery

`Message-ID`, `In-Reply-To`, and `References` are attacker-controllable.
M8 treats threading as a **linking signal, never a trust signal**:

- Primary link: the outbound subject carries `[UVR-<token>]`
  (`RemovalRequest.reply_token`, 12 chars from `token_urlsafe(8)`);
  the token is unguessable, so a subject-token hit is strong evidence.
- Fallback: `In-Reply-To`/`References` tokens matched against
  `SubmissionAttempt.delivery_ref`. **Both stored and stripped forms
  are matched** — Django's `make_msgid` stores bracketed Message-IDs
  while inbound refs arrive bracketed; M5 stripped inbound tokens but
  compared them against bracketed storage, so threading could never
  match its own storage (latent, untested, fixed in M8; pinned by
  `test_mail_pipeline`).
- Owner scope: a link only succeeds when the matched request belongs to
  the polling user; forged refs pointing at another user's
  `delivery_ref` are rejected (pinned).
- Sender address or subject prose alone never links (pinned).
- Classification of linked mail is already untrusted: a removal claim
  maps to `removal_confirmed` at medium/low confidence, which by the
  owner-confirmed gate never auto-transitions, and the transition map
  has no path to `VERIFIED_REMOVED` (pinned end-to-end with a
  spoofed-From phishing message that links via a stolen token).

## 7. Provider restrictions & operational notes

- Outlook.com: POP/IMAP **disabled by default**; users must enable it
  in Microsoft account settings before connecting (instructions say so).
- Gmail: no IMAP toggle since Jan 2025 (always on); app passwords need
  2-Step Verification; Google may flag "less secure app" usage — the
  OAuth path avoids that class of friction.
- Provider rate limits: Unveil polls read-only at a fixed interval with
  bounded batches (50 messages/poll, header-first) — far below any
  documented provider limit; OAuth tokens are refreshed proactively at
  ≤120 s before expiry to avoid stampedes.
- Generic IMAP: TLS required (no plaintext code path for user
  connections; pinned at construction level). User-supplied hosts are
  login-gated and rate-limited (`UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_
  HOUR`, default 10); the operator remains responsible for the targets
  they add (documented in the threat model).

## 8. Privacy design decisions (from the task spec, as implemented)

- **Header-first:** only linked messages get a body download; the fake
  IMAP server records every FETCH so tests prove unrelated bodies never
  cross the wire.
- **Unlinkable ⇒ dropped:** classified in memory, counted, never
  persisted — on BOTH the per-user and the legacy operator path.
- **No raw bodies, no attachments:** only the classification,
  confidence, redacted snippet (≤500 chars; emails and phone-like
  digit sequences scrubbed), Message-ID, and UID provenance are stored.
- **Credentials:** app passwords / OAuth bundles encrypted with
  AES-256-GCM, AAD-bound to user+connection (transplant fails closed);
  never logged, never in job payloads; stored errors are fixed text or
  exception class names.
- **Forward-only:** pre-connect mail is never processed (owner ruling);
  the permission card says so.
- **Never a primary password:** Outlook gets OAuth only; Gmail/generic
  get app passwords with copy that says so.

## 9. Live-testing status (blocked, documented)

No live IMAP server, real provider endpoint, owner mailbox, or user
mailbox was contacted during M8. OAuth2 consent/exchange/refresh/
revocation and IMAP auth/poll/sync are **implemented and synthetically
tested, not live-verified**. The dedicated-synthetic-test-mailbox smoke
test remains an owner-authorization blocker (same posture as M3 live
broker sends and M5 live mailbox).

## References (accessed 2026-12-28)

1. Microsoft — Settings for IMAP4 access to Microsoft personal email
   accounts. https://support.microsoft.com/en-us/outlook/settings-for-imap4-access-to-microsoft-personal-email-accounts
2. Microsoft Tech Community — Keeping our Outlook Personal Email Users
   Safe (Basic Auth deprecation timeline).
3. Microsoft Q&A — How to revoke consent through API after a third
   party app disconnects from an Outlook account (2025-09).
4. Microsoft Learn — Refresh tokens in the Microsoft identity platform.
5. CISA BC-AD — Revoke Microsoft 365 refresh tokens (CM0077).
6. Google — Sign in with app passwords.
   https://support.google.com/mail/answer/185833
7. Google — Add Gmail to another email client (IMAP always-on, Jan 2025).
   https://support.google.com/mail/answer/110318
8. Google Workspace Admin Help — About IMAP and POP clients; Transition
   from less secure apps to OAuth (2025-03-14).
9. Google Accounts OAuth discovery metadata (revocation_endpoint).
   https://accounts.google.com/.well-known/oauth-authorization-server
10. RFC 7009 — OAuth 2.0 Token Revocation. https://www.rfc-editor.org/rfc/rfc7009
11. RFC 3501 — IMAP4rev1 (UIDs, UIDVALIDITY, literals, EXAMINE/PEEK).
12. RFC 2177 — IMAP IDLE (evaluated, not adopted — §5).
13. CPython 3.11 `imaplib` source (timeout kwarg, `_Authenticator`
    base64 chunking, `login()` quoting, abort/error hierarchy).
14. RFC 6749 — The OAuth 2.0 Authorization Framework; RFC 7636 — PKCE.
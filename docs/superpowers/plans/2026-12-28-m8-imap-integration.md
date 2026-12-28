# M8 — Real IMAP Mailbox Integration: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let each user connect their own mailbox (Gmail/Outlook OAuth2 + PKCE, app passwords where providers allow, generic TLS IMAP), poll it read-only through the tick scheduler with forward-only UID cursors, and persist only removal-request-linked, redacted, confidence-gated response metadata — with a connection UI and an inbound-responses review section.

**Architecture:** Per-user `MailboxConnection` (AES-GCM-encrypted secrets, AAD-bound) drives a per-connection `email_poll` job; `RealImapClient` gains timeout/TLS-validated/XOAUTH2/UID-cursor primitives (`EXAMINE`, `BODY.PEEK`, `STATUS`); a shared `core/mail/pipeline.py` does link → drop-unlinkable → body-fetch-only-when-linked → classify → dedupe → persist → high-confidence-only transitions for both the per-user and legacy operator branches; `core/mail/oauth.py` + `core/mail/providers.py` carry provider adapters and the token lifecycle; views/templates add `/mailbox/` and the detail-page review section.

**Tech Stack:** Django 5.2 monolith, Python stdlib (`imaplib`, `ssl`, `email`, `urllib`, `secrets`, `hashlib`, `threading`, `http.server` in tests), AES-256-GCM via `core/crypto.py`, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-28-imap-mailbox-integration-design.md` — the plan argues from the spec; executors read both. Owner rulings in spec §5.7 are binding; UID bootstrap semantics are spec §5.7(1) as corrected (store `UIDNEXT`; inclusive search).

## Global Constraints

- Windows PowerShell: no `&&`; run all commands from `D:\Unveil`; set `$env:UNVEIL_ENV='dev'`; python is `.\.venv\Scripts\python`.
- Test command shape: `.\.venv\Scripts\python manage.py test core.tests.<module>` (full suite: `core.tests`).
- NO new pip packages. Stdlib + existing deps only.
- Synthetic only: tests and docs never touch real mailboxes, real provider endpoints, or real credentials. All OAuth/IMAP tests run against in-process fakes.
- Frozen M4e design system: only existing classes (`card`, `btn`, `text-ink`, `text-muted`, `space-y-3`, ...), sentence-case copy, no emoji, no decorative changes.
- Honesty: never describe OAuth or mailbox access as "live-tested". Label: *implemented, synthetically tested, not live-verified*.
- Never log/persist credentials, tokens, raw bodies, or unrelated correspondence. Stored snippets ≤500 chars, emails + phone-like digit sequences redacted.
- An email alone never establishes `VERIFIED_REMOVED` (pinned test).
- TDD: every task writes the failing test first, runs it, implements, re-runs, commits.
- Commit per task, conventional style: `feat(m8): ...`, `test(m8): ...`, `docs(m8): ...`.
- Existing tests stay green except where spec §5.5 (operator-branch unlinkable discard) and §5.6 (confidence gating) change pinned behavior — such assertion updates must be called out in the commit message.
- Migration number: next free is `0021`.

## Review Focus

Failure modes the spec implies but no single task's happy-path tests exercise; each is pinned by a named test in the owning task:

1. **Hostile/anomalous IMAP server** (BAD responses, truncated literals, missing STATUS items, garbage FETCH shapes): the client must raise or degrade cleanly and the job must map to transient/permanent — never hang or crash the worker. → Task 5/6 tests `test_malformed_server_responses_degrade`.
2. **RFC2047-encoded subjects**: a broker reply with an encoded-word subject still carrying `[UVR-<token>]` must link; a token that is merely *similar* must not. → Task 7 test `test_encoded_subject_token_links`.
3. **OAuth callback abuse**: replayed state, provider mismatch, cross-user session blob, and code reuse must all be rejected; the session blob is single-use. → Task 10 tests `test_callback_replay_rejected`, `test_callback_provider_mismatch_rejected`.
4. **Token expiry boundaries**: refresh triggers at `expires_at ≤ now + 120s`; a refresh that rotates the refresh token must persist the new one; `invalid_grant` must set `status=error` without retry storms. → Task 4/8 tests `test_refresh_threshold_boundary`, `test_rotated_refresh_token_persisted`, `test_invalid_grant_marks_error`.
5. **Connection deleted mid-flight**: disconnect cancels queued jobs; a job already running completes as a no-op; polling never resurrects a deleted connection. → Task 8/9 tests `test_running_job_noops_after_disconnect`, `test_disconnect_cancels_queued_jobs`.

---

### Task 1: Models & migration

**Files:**
- Modify: `core/models.py`
- Create: `core/migrations/0021_mailbox_connection.py`
- Test: `core/tests/test_mailbox_models.py`

**Interfaces:**
- Produces (used by Tasks 4, 7, 8, 9, 10):
  - `MailboxConnection` with nested classes `Provider` (`GMAIL="gmail"`, `OUTLOOK="outlook"`, `GENERIC="generic"`), `AuthMethod` (`APP_PASSWORD="app_password"`, `OAUTH2="oauth2"`), `Status` (`ACTIVE="active"`, `UNVERIFIED="unverified"`, `ERROR="error"`), `SyncStatus` (`NEVER="never"`, `OK="ok"`, `ERROR="error"`).
  - Fields exactly per spec §6.1: `user` FK CASCADE related_name=`mailbox_connections`; `provider` CharField(16) choices; `email_address` EmailField; `auth_method` CharField(16) choices; `secret` TextField default ""; `imap_host` CharField(255) null blank; `imap_port` IntegerField null blank; `status` CharField(16) choices default `ACTIVE`; `consecutive_auth_failures` PositiveSmallInteger default 0; `uid_validity` CharField(64) default ""; `last_uid` BigIntegerField default 0 (help_text: "next UID eligible for processing; UIDNEXT at bootstrap, max-processed+1 after sync"); `last_sync_at` DateTimeField null; `last_sync_status` CharField(16) choices default `never`; `last_error` CharField(500) default ""; `created_at`/`updated_at` auto.
  - `Meta`: `unique_together = [("user", "email_address")]`, `ordering = ["-created_at"]`.
  - Methods: `secret_aad() -> bytes` (`f"mailbox:{self.user_id}:{self.pk}".encode()`); `set_secret(plaintext: str) -> None` (encrypt via `core.crypto.encrypt_text` with that AAD); `get_secret() -> str` (decrypt, raises `VaultError`); `is_oauth2() -> bool`.
  - `InboundMessage`: add `mailbox_connection` FK null SET_NULL related_name=`inbound_messages`; `source_uid` CharField(32) default ""; `uid_validity` CharField(64) default ""; `CONFIDENCE_CHOICES` becomes `high`/`medium`/`low`.

- [ ] **Step 1: Write failing tests** — `test_mailbox_models.py`: create connection with encrypted secret round-trips (`set_secret`/`get_secret`); `secret_aad` binds owner+pk (ciphertext stored in DB never contains plaintext; `get_secret` with wrong-user AAD raises — simulate by swapping `user_id`); `unique_together` rejects duplicate (user, email); user delete cascades connection and its `secret` row disappears; `InboundMessage` accepts `medium` confidence and stores provenance fields; defaults (`status=active`, `last_uid=0`, `last_sync_status=never`).

- [ ] **Step 2: Run — expect FAIL** (`ImportError`/`TypeError` on missing model/fields).

- [ ] **Step 3: Implement** models + `makemigrations mailbox_connection` (single migration also altering `InboundMessage`). Save-then-encrypt pattern: rows are created with `secret=""`, then `set_secret` writes ciphertext (pk exists ⇒ AAD stable).

- [ ] **Step 4: Run — expect PASS.** Also run `core.tests.test_models` (existing model tests stay green).

- [ ] **Step 5: Commit** `feat(m8): MailboxConnection model + InboundMessage provenance fields`.

---

### Task 2: Phone-like redaction in snippets

**Files:**
- Modify: `core/mail/classify.py`
- Test: `core/tests/test_mail_classify.py` (extend; do not weaken existing tests)

**Interfaces:**
- Produces: `_snippet(body)` now redacts email addresses (as today) **and** phone-like digit sequences: conservative pattern — optional leading `+`, 7+ digits with common separators (spaces, dots, dashes, parentheses), replaced by `[redacted]`. Exported constant `PHONE_RE` for reuse/tests. Snippet limit stays 500.

- [ ] **Step 1: Write failing tests** — append to `test_mail_classify.py`: `test_snippet_redacts_phone_like_sequences` (inputs: `"+1 (555) 123-4567"`, `"call 555.123.4567 now"`, `"5551234567"` → all produce `[redacted]`, no digit run ≥7 survives); `test_snippet_keeps_short_numbers` (`"order 12345"`, `"2FA code 4321"` unchanged); `test_snippet_redacts_email_and_phone_together`; existing classification tests unchanged.

- [ ] **Step 2: Run — expect FAIL** on the new tests only.

- [ ] **Step 3: Implement** `PHONE_RE = re.compile(r"\+?\d[\d\-\.\s()]{5,}\d")`-class pattern (builder tunes to pass exactly the tests above; require ≥7 digits total, do not match inside longer alphanumerics like order codes with letters).

- [ ] **Step 4: Run — expect PASS**, including the whole `test_mail_classify.py`.

- [ ] **Step 5: Commit** `feat(m8): redact phone-like digit sequences in inbound snippets`.

---

### Task 3: Provider adapter registry

**Files:**
- Create: `core/mail/providers.py`
- Test: `core/tests/test_mail_providers.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) ProviderAdapter`: `slug: str`, `display_name: str`, `imap_host: str`, `imap_port: int`, `auth_methods: tuple[str, ...]`, `oauth_client_id_env: str`, `oauth_client_secret_env: str`, `authorize_url: str`, `token_url: str`, `revoke_url: str`, `scopes: str`, `instructions: str`.
  - `PROVIDERS: dict[str, ProviderAdapter]` keyed by slug with exactly:
    - `gmail`: `imap.gmail.com`, 993, `("app_password", "oauth2")`, envs `UNVEIL_OAUTH_GOOGLE_CLIENT_ID`/`_SECRET`, authorize `https://accounts.google.com/o/oauth2/v2/auth`, token `https://oauth2.googleapis.com/token`, revoke `https://oauth2.googleapis.com/revoke`, scopes `https://www.googleapis.com/auth/gmail.readonly`.
    - `outlook`: `outlook.office365.com`, 993, `("oauth2",)`, envs `UNVEIL_OAUTH_MICROSOFT_CLIENT_ID`/`_SECRET`, authorize `https://login.microsoftonline.com/common/oauth2/v2/authorize`, token `https://login.microsoftonline.com/common/oauth2/v2.0/token`, **revoke `""` (no app-callable revocation exists — spec §4.6)**, scopes `https://outlook.office.com/IMAP.AccessAsUser.All offline_access`.
    - `generic`: `imap_host=""` (user-supplied), 993, `("app_password",)`, all OAuth fields `""`.
  - `instructions`: static per-provider copy (Gmail: app password requires 2-Step Verification; Outlook: OAuth only, passwords/app passwords are not accepted, IMAP must be enabled in Microsoft account settings; Generic: TLS required, use an app password where offered — never a primary account password). Plain text, no fetched content.
  - `class OAuthNotConfigured(Exception)`; `get_provider(slug) -> ProviderAdapter` (raises `ValueError` on unknown slug); `oauth_configured(provider) -> bool` (both env vars non-empty); `oauth_settings(provider) -> tuple[str, str]` (raises `OAuthNotConfigured`).

- [ ] **Step 1: Write failing tests** — registry contents/values exactly as above (parametrized asserts on each provider's fields); `outlook.auth_methods == ("oauth2",)` and `outlook.revoke_url == ""`; `gmail.revoke_url` is the Google endpoint; `get_provider("nope")` raises `ValueError`; `oauth_configured` False when env unset, True when both set (use `mock.patch.dict(os.environ, ...)`); `oauth_settings` raises when unset.

- [ ] **Step 2: Run — expect FAIL.**

- [ ] **Step 3: Implement** the module.

- [ ] **Step 4: Run — expect PASS.**

- [ ] **Step 5: Commit** `feat(m8): provider adapter registry (gmail/outlook/generic)`.

---

### Task 4: OAuth core (PKCE, exchange, refresh, revocation) + fake OAuth server

**Files:**
- Create: `core/mail/oauth.py`
- Create: `core/tests/oauth_test_server.py` (test infra)
- Test: `core/tests/test_mail_oauth.py`

**Interfaces:**
- Consumes: `ProviderAdapter` (Task 3).
- Produces:
  - `class OAuthError(Exception)` with `.code: str` — machine codes only: `"timeout"`, `"http_error"`, `"invalid_response"`, `"invalid_grant"`, `"provider_error"` (never response free text).
  - `@dataclass(frozen=True) TokenBundle`: `access_token: str`, `refresh_token: str | None`, `expires_in: int`, `scope: str = ""`.
  - `generate_pkce() -> tuple[str, str]` — (verifier, S256 challenge). Verifier: 43–128 chars from `secrets.token_urlsafe(32)` trimmed to 43; challenge: `base64url(sha256(verifier))` unpadded.
  - `build_consent_url(provider, *, client_id, redirect_uri, state, code_challenge) -> str` — params: `response_type=code`, `client_id`, `redirect_uri`, `scope=provider.scopes`, `state`, `code_challenge`, `code_challenge_method=S256`.
  - `exchange_code(provider, *, client_id, client_secret, code, redirect_uri, code_verifier) -> TokenBundle` — POST form to `provider.token_url` (`grant_type=authorization_code`, client auth via POST body fields `client_id`/`client_secret` — public-client PKCE flows would omit secret; Unveil is confidential: always send both), 15 s timeout, response capped 64 KB, JSON required; missing `access_token` ⇒ `OAuthError("invalid_response")`; HTTP error with JSON `error=invalid_grant` ⇒ `OAuthError("invalid_grant")`; other errors ⇒ `OAuthError("provider_error")`/`"http_error"`; socket timeout ⇒ `OAuthError("timeout")`.
  - `refresh(provider, *, client_id, client_secret, refresh_token) -> TokenBundle` — `grant_type=refresh_token`; same error mapping.
  - `revoke_google(token, *, timeout=10) -> bool` — POST form `token=<token>` to `https://oauth2.googleapis.com/revoke` (module constant `GOOGLE_REVOKE_URL`, tests pass fake URLs via a `url=` kwarg defaulting to the constant: signature `revoke_google(token, *, url=GOOGLE_REVOKE_URL, timeout=10)`); returns True iff HTTP 200; all failures False, never raises.
  - **No Microsoft revocation function exists** (spec §4.6) — do not add one.
- Fake server (`core/tests/oauth_test_server.py`): `FakeOAuthServer` — `http.server.ThreadingHTTPServer` on `127.0.0.1:0`; routes `POST /token`, `POST /revoke`; programmable per-test via instance config: `token_responses` (list of (status, dict|bytes)), `revoke_status`, `delay_seconds`, `recorded` (list of parsed requests); `base_url` property; `start()`/`stop()`.

- [ ] **Step 1: Write failing tests** — `test_mail_oauth.py` (fake server + a test-local `ProviderAdapter` whose `token_url`/`revoke_url` point at `base_url`):
  - `test_pkce_s256_correct` — challenge == base64url(sha256(verifier)) unpadded; verifier length in [43,128]; two calls differ.
  - `test_consent_url_params` — contains response_type=code, client_id, redirect_uri, scope, state, code_challenge, code_challenge_method=S256 (parse with `urllib.parse`).
  - `test_exchange_success` — TokenBundle fields from canned JSON; `expires_in` int.
  - `test_exchange_invalid_grant` / `test_exchange_http_error` / `test_exchange_garbage_body` / `test_exchange_timeout` (delay > client timeout) — exact `OAuthError.code`s.
  - `test_refresh_success` and `test_refresh_invalid_grant`.
  - `test_revoke_google_success_true` / `test_revoke_google_failure_false` (400, timeout, garbage) — returns bool, never raises.
  - `test_error_messages_never_contain_response_body` — craft a token response with a marker string in `error_description`; assert the marker is absent from `str(OAuthError)`.
  - `test_no_microsoft_revocation` — `hasattr(oauth, "revoke_microsoft") is False` and outlook adapter's `revoke_url == ""`.

- [ ] **Step 2: Run — expect FAIL.**

- [ ] **Step 3: Implement** `core/mail/oauth.py` + `core/tests/oauth_test_server.py`.

- [ ] **Step 4: Run — expect PASS.**

- [ ] **Step 5: Commit** `feat(m8): OAuth2 core — PKCE, code exchange, refresh, Google best-effort revocation`.

---

### Task 5: Fake IMAP server (protocol level) + client connect/auth/status

**Files:**
- Create: `core/tests/imap_test_server.py` (test infra; extended in Task 6)
- Modify: `core/mail/client.py`
- Test: `core/tests/test_imap_client_connect.py`

**Interfaces:**
- Produces:
  - `generate_test_cert() -> (cert_path, key_path)` — self-signed cert via `cryptography` x509, CN=localhost, SAN iP=127.0.0.1, 1-day validity; written to a temp dir the caller cleans up.
  - `FakeImapServer(host="127.0.0.1", port=0, cert=..., key=..., mailbox=None, ...)`: threaded TLS server. `mailbox` = `MailboxFixture(uid_validity: str, messages: list[(uid:int, rfc822:str)])` (default: validity `"1"`, empty). Server state per connection; `server.commands` records `(connection_idx, command_line)` (secrets redacted: LOGIN/AUTHENTICATE args recorded as `<redacted>` plus a boolean `saw_expected_password`/`saw_expected_token` for assertions). Injectables: `auth_fail: bool` (LOGIN/AUTHENTICATE always BAD), `auth_expected_password: str|None`, `auth_expected_token: str|None`, `delay_before_greeting: float`, `delay_before_response: dict[str, float]` (command → seconds), `malformed_responses: set[str]` (commands answered with protocol garbage/BAD). `start()`/`stop()`; `port` property.
  - Protocol subset (exact dialogues): greeting `* OK fake ready\r\n`; `a001 CAPABILITY` → `* CAPABILITY IMAP4rev1` + OK; `LOGIN <user> <pass>` → OK (or BAD `LOGIN failed` when `auth_fail`); `AUTHENTICATE XOAUTH2` → `+ ` then base64 client blob → validate `user=<addr>\x01auth=Bearer <token>\x01\x01` shape and expected token → OK/BAD; `EXAMINE INBOX` → `* <n> EXISTS` + OK (record that SELECT was never issued); `STATUS INBOX (UIDVALIDITY UIDNEXT)` → `* STATUS INBOX (UIDVALIDITY <v> UIDNEXT <n>)` + OK; `UID SEARCH ...`, `UID FETCH ...`, `LOGOUT`, `NOOP` per Task 6 contract; unknown command → `BAD`; `malformed_responses` entries → truncated literal / missing tag line / `BAD`.
  - `RealImapClient(host, port, user, password, use_ssl=True, *, timeout=30, oauth2_token=None, ssl_context=None)` with methods: `connect() -> None` (socket+TLS via `imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=timeout)`; `ctx = ssl_context or ssl.create_default_context()`; auth = `AUTHENTICATE XOAUTH2` when `oauth2_token` else `LOGIN`; then `EXAMINE INBOX`; raises `imaplib.error` on auth failure), `mailbox_status() -> tuple[str, int]` (parse STATUS; missing items ⇒ `("", 0)` — do not raise), `close() -> None` (idempotent LOGOUT, swallows socket errors), plus legacy `fetch_unseen`/`mark_seen` kept working (they `connect()` lazily as today).
  - Module constant `LINK_HEADER_FIELDS = "SUBJECT FROM TO MESSAGE-ID IN-REPLY-TO REFERENCES AUTO-SUBMITTED PRECEDENCE STATUS X-DSN-Action"`.

- [ ] **Step 1: Write failing tests** — `test_imap_client_connect.py` (cert generated once per class via `setUpClass`):
  - `test_connect_login_examine` — server records LOGIN with expected password, EXAMINE issued, SELECT never issued; `close()` logs out.
  - `test_connect_auth_failure_raises` — `auth_fail=True` ⇒ `imaplib.error`; `close()` safe afterwards.
  - `test_connect_xoauth2_bearer_format` — `oauth2_token="tok123"`; server asserts bearer blob shape + expected token; OK.
  - `test_connect_timeout` — `delay_before_greeting=2.0`, client `timeout=1` ⇒ `TimeoutError`/`socket.timeout`/`OSError` raised (client does not swallow); `close()` safe.
  - `test_mailbox_status_parses` — validity/uid_next returned as `("1", 123)`.
  - `test_default_ssl_context_validates` — client built WITHOUT `ssl_context` against the fake server ⇒ connection fails cert verification (proves validation is on by default); with injected trusting context ⇒ succeeds.
  - `test_close_idempotent` — double `close()` no error.
  - `test_malformed_server_responses_degrade` (Review Focus #1, connect scope) — `malformed_responses={"STATUS ..."}` ⇒ `mailbox_status()` returns `("", 0)` without raising; `malformed_responses={"LOGIN"}` ⇒ raises cleanly.
  - `test_legacy_fetch_unseen_still_works` — FakeImap-based operator path untouched (regression guard).

- [ ] **Step 2: Run — expect FAIL.**

- [ ] **Step 3: Implement** server + client upgrade. Keep legacy methods delegating to existing behavior where sensible.

- [ ] **Step 4: Run — expect PASS**, plus `core.tests.test_mail_client` (FakeImap tests) green.

- [ ] **Step 5: Commit** `feat(m8): production IMAP client — TLS validation, timeouts, XOAUTH2, EXAMINE, STATUS + protocol-level fake server`.

---

### Task 6: Client sync primitives + forward-only bootstrap suite

**Files:**
- Modify: `core/tests/imap_test_server.py` (mailbox fixtures, UID SEARCH/FETCH, recording)
- Modify: `core/mail/client.py`
- Test: `core/tests/test_imap_client_sync.py`

**Interfaces:**
- Produces (client):
  - `fetch_since(cursor_uid: int, max_messages: int = 50) -> list[tuple[str, dict]]` — `UID SEARCH UID <cursor_uid>:*` (**inclusive** of cursor; ascending; take first `max_messages`), then per UID `UID FETCH <uid> (BODY.PEEK[HEADER.FIELDS (LINK_HEADER_FIELDS)])`; returns `[(uid_str, {lowercased_header: value})]`; UIDs whose header fetch fails are skipped (not fatal).
  - `fetch_body(uid: str, max_size_bytes: int = 256 * 1024) -> bytes | None` — `UID FETCH <uid> (RFC822.SIZE)` first; over limit ⇒ None (no body download); else `UID FETCH <uid> (BODY.PEEK[])` ⇒ raw bytes; fetch failure ⇒ raise (job maps transient).
  - Server additions: `UID SEARCH UID <start>:<end>` (`*` end = infinity) → `* SEARCH <space-separated uids>` + OK (only UIDs present in fixture; gaps respected); `UID FETCH <uid> (RFC822.SIZE)` → `* <seq> FETCH (RFC822.SIZE <n>)` + OK; `UID FETCH <uid> (BODY.PEEK[HEADER.FIELDS (...)] {len}` literal of the requested header subset + OK; `BODY.PEEK[]` literal of the full RFC822 + OK; unknown UID → `* <seq> FETCH (...)` with `nil`/no literal + OK (client skips). Server records every FETCH target so tests assert **no body was fetched for a UID**.
- Produces (tests) — the owner's bootstrap suite (spec §5.7(1), Review Focus pinned):
  - `test_bootstrap_empty_mailbox` — STATUS on empty fixture ⇒ `(validity, uid_next)`; cursor := uid_next; `fetch_since(cursor)` returns [].
  - `test_bootstrap_existing_messages_skipped` — fixture UIDs 1..5, uid_next 6; cursor=6; `fetch_since(6)` == [] and server recorded no FETCH for UIDs 1..5.
  - `test_message_arriving_after_connect_is_fetched` — append UID 6 (== stored cursor) after bootstrap; `fetch_since(6)` returns it (**inclusive** semantics: an exclusive `cursor+1` search would fail this test).
  - `test_uid_gaps_never_backfilled` — fixture UIDs 1,2,5,9 uid_next 10; cursor=10; append UID 10; only 10 fetched; gap UIDs never appear in any recorded FETCH.
  - `test_repeated_poll_no_double_fetch` — poll twice with no new mail ⇒ second returns []; poll after append ⇒ only new UID; cursor advancement is the handler's job (client is stateless).
  - `test_validity_change_reported` — server fixture validity flips ⇒ `mailbox_status()` shows new validity (handler re-bootstraps; asserted in Task 8).
  - `test_max_messages_bound` — fixture with 60 new UIDs; `fetch_since(..., max_messages=50)` ⇒ 50, ascending, lowest UIDs.
  - `test_size_cap_skips_body_download` — linked-flow prerequisite: fixture message 300 KB; `fetch_body` ⇒ None and server recorded a SIZE fetch but **no BODY.PEEK[] fetch** for that UID; a 1 KB message ⇒ bytes returned.
  - `test_malformed_server_responses_degrade` (sync scope) — malformed FETCH for one UID ⇒ skipped, others returned.

- [ ] **Step 1: Write failing tests** (list above).
- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement** server extensions + `fetch_since`/`fetch_body`.
- [ ] **Step 4: Run — expect PASS** + Tasks 5/6 files' earlier tests stay green.
- [ ] **Step 5: Commit** `feat(m8): UID-cursor sync primitives (inclusive, bounded, size-capped)`.

---

### Task 7: Shared inbound pipeline

**Files:**
- Create: `core/mail/pipeline.py`
- Modify: `core/jobs.py` (remove `_link_request`, `_TOKEN_RE` usage — import from pipeline; keep behavior identical for the operator branch until Task 8)
- Test: `core/tests/test_mail_pipeline.py`

**Interfaces:**
- Consumes: `classify` (Task 2 redaction), models (Task 1).
- Produces (`core/mail/pipeline.py`):
  - `link_message(message, owner=None) -> RemovalRequest | None` — moved verbatim from `core/jobs.py::_link_request`: (1) subject token `[UVR-<token>]` via `_TOKEN_RE` → `RemovalRequest.objects.get(reply_token=token)`; (2) `In-Reply-To`/`References` tokens → `SubmissionAttempt.objects.get(delivery_ref=token)`; owner-scoped (`req.profile.owner_id == owner.id` when owner given). Subject is read via `email.utils.decode_header`/`str(message.get(...))` so RFC2047-encoded subjects still match.
  - `TRANSITION_MAP = {"auto_ack": "ACKNOWLEDGED", "rejected": "DENIED", "identity_verification_required": "NEEDS_USER", "info_requested": "NEEDS_USER", "processing": "PROCESSING", "removal_confirmed": "BROKER_CLAIMS_REMOVED"}`.
  - `gate_transition(request, classification, confidence) -> str | None` — **None unless `confidence == "high"`** (spec §5.6); then map; then `can_transition(request.state, target)`; None if unmapped/illegal.
  - `persist_inbound(message, *, request, connection=None, uid="", uid_validity="") -> InboundMessage | None` — `classify(message)`; dedupe: if `message_id` non-empty and an `InboundMessage` exists with same `(mailbox_connection_id, message_id)` ⇒ return None; else create row (classification, confidence, snippet[:500], message_id[:255], provenance); then `gate_transition` ⇒ if a state: `transition(request, state, actor=None, now=timezone.now())` (existing M5 pattern incl. its logger.info); return the row.
  - `persist_oversized(*, request, connection=None, uid="", uid_validity="") -> InboundMessage` — marker row: classification `ambiguous`, confidence `low`, snippet `"Message exceeds retrieval size limit; not stored."`, same dedupe rules.
  - `enqueue_mailbox_poll(connection, *, run_at=None, dedupe_key=None) -> bool` — guarded: skip (return False) when any `ScheduledJob` exists with `job_type="email_poll"`, status in (pending, running), `payload__connection_id == connection.pk`; else `create_dedupe(job_type="email_poll", payload={"connection_id": connection.pk}, dedupe_key=dedupe_key or f"mailpoll:{connection.pk}:{uuid4().hex[:12]}", run_at=run_at or timezone.now(), owner=connection.user)`; returns True.
  - `@dataclass PollStats`: `fetched=0, linked=0, dropped_unlinked=0, persisted=0, transitions=0, oversized=0` (plain counters; handler fills them).
- `core/jobs.py::_link_request` becomes a thin re-export (`from core.mail.pipeline import link_message as _link_request`) so existing M5 tests importing it keep working.

- [ ] **Step 1: Write failing tests** — `test_mail_pipeline.py` (DB-backed; messages built as RFC822 strings like M5 fixtures):
  - `test_link_by_subject_token` / `test_link_by_message_id_threading` / `test_link_owner_scope_rejects_cross_user` (References containing another user's `delivery_ref` ⇒ None).
  - `test_sender_or_subject_alone_never_links` (From matching broker domain + removal-ish subject, no token/refs ⇒ None).
  - `test_encoded_subject_token_links` (Review Focus #2 — RFC2047 encoded-word subject carrying `[UVR-<token>]` links; a subject with a near-miss token does not).
  - `test_unlinkable_never_persisted` (`persist_inbound` is only called for linked mail; pipeline-level test in Task 8 asserts drop) + `test_persist_stores_redacted_snippet_only` (email + phone in body ⇒ snippet contains `[redacted]`, no raw body stored, no attachment content).
  - `test_duplicate_message_id_skipped` (same connection + message_id twice ⇒ second returns None, one row).
  - `test_gate_rules` — high+auto_ack ⇒ ACKNOWLEDGED; **medium ⇒ None**; **low ⇒ None**; unmapped class ⇒ None; illegal transition ⇒ None; `removal_confirmed` ⇒ `BROKER_CLAIMS_REMOVED` and **never** `VERIFIED_REMOVED` (assert `VERIFIED_REMOVED not in TRANSITION_MAP.values()` and a full-flow test).
  - `test_transition_applied_only_for_high` — full persist_inbound on a request in a transitive state ⇒ state changed; medium ⇒ unchanged.
  - `test_oversized_marker_row`.
  - `test_enqueue_mailbox_poll_guard` — first call True + job row exists; second call while pending ⇒ False, still one job; after job completes ⇒ True again.

- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement** `core/mail/pipeline.py`; slim `core/jobs.py`.
- [ ] **Step 4: Run — expect PASS** + `core.tests.test_mail_classify`, `core.tests.test_jobs` green (jobs behavior unchanged).
- [ ] **Step 5: Commit** `feat(m8): shared inbound pipeline — link, dedupe, redact, confidence-gated transitions`.

---

### Task 8: `email_poll` handler rewiring (per-user + operator branches)

**Files:**
- Modify: `core/jobs.py`
- Test: `core/tests/test_mail_poll_handler.py`

**Interfaces:**
- Consumes: Tasks 1, 5–7 (`RealImapClient`, pipeline, `MailboxConnection`).
- Produces:
  - `email_poll_handler(job)` dispatch: `job.payload.get("connection_id")` ⇒ `_poll_connection(job)`; else `_poll_operator(job)` (legacy `UNVEIL_IMAP_*` path, now via the same pipeline: unlinkable ⇒ dropped, not persisted).
  - Stray duplicate `@register_handler("email_poll")` above `_get_imap_client` removed (spec §14).
  - `_poll_connection(job)` — exact sequence (spec §9): connection missing ⇒ `job.complete()` no-op; `status == error` ⇒ complete; decrypt secret (`VaultError` ⇒ status=error + `last_error="credential decryption failed"` + complete); oauth2 near-expiry refresh (≤ now+120s; `OAuthError("invalid_grant")` ⇒ status=error `last_error="reauthorization required"`); client build (`oauth2_token=access_token` for oauth2); `connect()`; `mailbox_status()`; validity `""`/mismatch ⇒ `last_uid = uid_next` (clamp ≥1), `uid_validity` saved, log; `fetch_since(last_uid, 50)`; per message: header-parse ⇒ `link_message(m, owner=connection.user)` ⇒ None ⇒ `stats.dropped_unlinked += 1`, **no body fetch**; linked ⇒ `fetch_body(uid)` ⇒ None ⇒ `persist_oversized` ⇒ else parse ⇒ `persist_inbound(...)`; cursor := max processed UID + 1 (only when ≥1 processed); `last_sync_at/status=ok`, `last_error=""`, `consecutive_auth_failures=0`, `unverified ⇒ active` promotion; failure mapping: imaplib auth errors (`LOGIN failed`, `AUTHENTICATIONFAILED`) ⇒ `consecutive_auth_failures += 1`, ≥3 ⇒ `status=error` + `last_error="authentication failed — reconnect required"`; socket/timeout/imaplib abort ⇒ `job.fail("transient", redacted)`; anything else ⇒ transient unless deterministic; **exception text redacted** before storing (never echo server data containing credentials — store class name + fixed phrases); `finally: close()`; then `enqueue_mailbox_poll(connection, run_at=now+interval, dedupe_key=f"mailpoll:{pk}:{run_at:%Y%m%d%H%M}")` guarded; `job.complete()`. Interval: `UNVEIL_MAIL_POLL_INTERVAL_MINUTES` default 15 (env read at call time).
  - Client factory seam: module-level `_build_client(connection, secret_value) -> RealImapClient` so tests monkeypatch (no real sockets except via fake server).
  - `_poll_operator(job)` — legacy `_get_imap_client()` + `fetch_unseen()`; per message: `link_message` ⇒ unlinkable dropped (counted, not persisted); linked ⇒ `persist_inbound(message, request=req, owner-scope via job.owner)`; `mark_seen` retained for operator branch only.

- [ ] **Step 1: Write failing tests** — `test_mail_poll_handler.py` (fake IMAP server + real client through the `_build_client` seam pointed at it; DB-backed):
  - `test_per_user_poll_processes_linked_mail` — fixture with a token-subject message matching a request ⇒ row persisted, cursor advanced, `last_sync_status=ok`, successor job enqueued (guard ⇒ exactly one pending).
  - `test_unlinkable_dropped_per_user` — unrelated message ⇒ no row, server recorded **header fetch only** (no BODY.PEEK[]), `dropped_unlinked` counted (assert via job log or stats side effect: no InboundMessage row + no body fetch recorded).
  - `test_operator_branch_drops_unlinkable` (spec §5.5 — behavior change; update any existing operator-branch test that pinned persist-everything, call out in commit).
  - `test_bootstrap_adopts_uidnext_forward_only` — connection with `uid_validity=""`, `last_uid=0`; fixture uid_next=6 with messages 1..5 ⇒ after poll: `last_uid=6`, no rows for 1..5; append UID 6 ⇒ next poll processes it.
  - `test_validity_change_rebootstraps_forward` — flip fixture validity ⇒ cursor := new uid_next, no resweep.
  - `test_auth_failure_counting_and_error_status` — `auth_fail=True`: poll 1–2 ⇒ `consecutive_auth_failures` 1–2, job transient-retried; poll 3 ⇒ `status=error`; next job ⇒ completes without connecting (server records no new connections).
  - `test_unverified_promotes_to_active` — `status=unverified` + successful poll ⇒ `active`.
  - `test_invalid_grant_marks_error` — oauth2 connection, fake token server returns invalid_grant on refresh ⇒ `status=error`, `last_error="reauthorization required"`, no IMAP connection attempted.
  - `test_running_job_noops_after_disconnect` (Review Focus #5) — delete connection between enqueue and run ⇒ job completes, no exception.
  - `test_no_credentials_in_logs_or_job_errors` — `assertLogs` capture + `job.last_error` assertions: password/token marker strings never appear (server-side auth failures include a marker in the BAD text to prove redaction).
  - `test_transient_failure_retries_single_successor` — socket error ⇒ job fail("transient"); exactly one pending job for the connection afterward.

- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement** handler rewiring.
- [ ] **Step 4: Run — expect PASS** + full `core.tests.test_jobs`, `core.tests.test_mail_client`, `core.tests.test_tick_command` green.
- [ ] **Step 5: Commit** `feat(m8): per-user email_poll branch, failure mapping, guarded rescheduling`.

---

### Task 9: Mailbox connection UI (page, trial-login connect, disconnect)

**Files:**
- Create: `core/mailbox_views.py`
- Create: `core/templates/core/mailbox.html`
- Modify: `core/urls.py` (routes), `core/rate_limit.py` (`get_mailbox_connect_limit`), `core/templates/core/settings.html` (link), `core/mail/client.py` only if a seam is missing
- Test: `core/tests/test_mailbox_views.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 4 (`revoke_google`), 7 (`enqueue_mailbox_poll`), 8 (`_build_client` seam).
- Produces:
  - `rate_limit.get_mailbox_connect_limit() -> RateLimitConfig` — env `UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR` default 10, window 3600, prefix `rl:mailbox_connect`.
  - Views (all `@login_required` except where noted):
    - `mailbox(request)` GET `/mailbox/` name `mailbox` — lists `request.user.mailbox_connections` (provider, email, status badge incl. `unverified` copy "couldn't verify yet; first poll will retry", last sync time/status, redacted last_error), the connect form (provider select; email; app password for `gmail`/`generic`; host+port for `generic`; per-provider static instruction blocks; OAuth buttons only when `oauth_configured`), the permission-explanation card (spec §10 copy incl. forward-only + Google/Microsoft revocation distinction), and for `outlook` connections/selection a static note that Microsoft requires manual consent removal at account.live.com/consent/Manage (text only).
    - `mailbox_connect(request)` POST `/mailbox/connect/` name `mailbox-connect`, decorated `@rate_limit_view(get_mailbox_connect_limit)` — provider ∈ registry; email required (simple validation, stored as-is); **app-password path**: trial login via `TRIAL_LOGIN_TIMEOUT = 10` — build client (monkeypatch seam `_trial_client(provider_slug, host, port, email, secret, timeout)` in `core/mailbox_views.py`), `connect()` + `mailbox_status()`: success ⇒ create connection `status=active`, `uid_validity`/`last_uid=max(1, uid_next)` from STATUS, `set_secret(password)`, `enqueue_mailbox_poll(conn)`; `imaplib.error` auth failure ⇒ re-render page with inline error **"Authentication failed. Check the app password and try again."**, nothing saved; `TimeoutError`/socket errors ⇒ save `status=unverified`, `last_error="could not verify at connect time; first poll will retry"`, `uid_validity=""`, `last_uid=0`, `set_secret`, enqueue first poll; **generic provider**: host required (hostname only, no scheme), port int (default 993), TLS-only (no plaintext path exists in the client). Duplicate (user,email) ⇒ inline error "This mailbox address is already connected."
    - `mailbox_disconnect(request, pk)` POST `/mailbox/<pk>/disconnect/` name `mailbox-disconnect` — owner-scoped 404 otherwise; sequence: (1) cancel queued jobs `ScheduledJob.objects.filter(job_type="email_poll", status=PENDING, payload__connection_id=pk).update(status=CANCELLED)`; (2) for oauth2+google: best-effort `revoke_google(refresh_token or access_token)` inside try/except (result recorded only as a boolean in the log line, never the token); (3) delete row (ciphertext gone); (4) redirect to `mailbox` with `?disconnected=1`. Confirmation via existing confirm-button pattern (`confirm == "yes"` POST field, like manual confirm).
    - Templates: `mailbox.html` extends `core/base.html`, design-system classes only; settings.html gains a "Mailbox" card linking `{% url 'mailbox' %}`.
  - URLs wired in `core/urls.py`; provider OAuth buttons link to Task 10's start route (Task 9 renders them disabled-hidden when `oauth_configured` is False; when True they point at `mailbox-oauth-start` — Task 10 implements the route; Task 9 tests may monkeypatch the URL name away by keeping env unset in Task 9 tests).

- [ ] **Step 1: Write failing tests** — `test_mailbox_views.py`:
  - `test_page_requires_login`; `test_page_renders_design_system` (assertContains card/btn classes, permission copy fragments, forward-only sentence); `test_outlook_guidance_present` (static Microsoft consent text, and **no** provider-revocation promise for outlook).
  - `test_connect_app_password_success` (trial-login seam success ⇒ row active, secret encrypted in DB — raw password not a substring of `secret` field, cursor from uid_next, one pending poll job enqueued, redirect).
  - `test_connect_auth_failure_inline_error_no_row` (seam raises imaplib.error ⇒ 200 re-render with error text, `MailboxConnection.objects.count() == 0`).
  - `test_connect_timeout_saves_unverified` (seam raises TimeoutError ⇒ row `unverified`, `last_uid=0`, `uid_validity=""`, first poll enqueued, page/banner shows "couldn't verify yet").
  - `test_connect_generic_requires_host`; `test_connect_duplicate_email_rejected`.
  - `test_connect_rate_limited` (env override to 2; third POST ⇒ 429).
  - `test_connect_csrf_protected` (client without CSRF token ⇒ 403).
  - `test_disconnect_cancels_queued_jobs` (Review Focus #5; pending job ⇒ CANCELLED; row deleted; secret ciphertext gone from DB).
  - `test_disconnect_google_calls_revoke_best_effort` (oauth2 google connection + monkeypatched `revoke_google` recording calls ⇒ called once with the stored token, even when it returns False; row still deleted).
  - `test_disconnect_microsoft_makes_no_revocation_call` (monkeypatch a module-level tripwire; assert never called; UI/guidance text present on page).
  - `test_disconnect_requires_confirm_and_ownership` (other user's pk ⇒ 404; missing confirm ⇒ no deletion).

- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement** views/templates/urls/rate-limit.
- [ ] **Step 4: Run — expect PASS.**
- [ ] **Step 5: Commit** `feat(m8): mailbox connection page — trial login, disconnect, revocation distinction`.

---

### Task 10: OAuth web routes (start/callback)

**Files:**
- Modify: `core/mailbox_views.py`, `core/urls.py`, `core/templates/core/mailbox.html` (OAuth buttons wiring)
- Test: `core/tests/test_mailbox_oauth_views.py`

**Interfaces:**
- Consumes: Tasks 3, 4, 7, 9.
- Produces:
  - Session blob key `mailbox_oauth`: `{"provider": slug, "state": hex, "verifier": pkce, "email": address, "user_id": uid, "redirect_uri": absolute callback URL}` — set by `start`, **deleted on first callback use (single-use ⇒ replay-safe)**.
  - `mailbox_oauth_start(request, slug)` GET `/mailbox/oauth/<slug>/start/` name `mailbox-oauth-start` — login-required; provider must exist + `oauth_configured` (else 404/inline error); **email must have been supplied**: read from POST-or-session `mailbox_email_pending` set by the connect form's "Continue with Google/Microsoft" button (the connect form submits email + provider, then the button posts to start) — builder may implement as `start` accepting `?email=` validated against the same rules, but the email must be persisted in the session blob; unknown/empty email ⇒ redirect back with error. Generates PKCE + state (`secrets.token_urlsafe(16)`), stores blob, 302 to `build_consent_url(...)`.
  - `mailbox_oauth_callback(request, slug)` GET `/mailbox/oauth/<slug>/callback/` name `mailbox-oauth-callback` — login-required; validate: blob exists, `blob["provider"] == slug`, `blob["user_id"] == request.user.id`, `request.GET["state"] == blob["state"]`, `error` param absent (else redirect `?oauth=error`); delete blob **before** exchange (single use); `exchange_code(...)` ⇒ on success `get_or_create(user, email=blob["email"])` connection: `provider=slug`, `auth_method=oauth2`, `status=active`, token bundle JSON `{"access_token","refresh_token","expires_at"(=now+expires_in),"scope"}` via `set_secret`, cursor left uninitialized (`uid_validity=""`, `last_uid=0` — first poll bootstraps forward-only); `enqueue_mailbox_poll(conn)`; redirect `?oauth=connected`. On `OAuthError` ⇒ blob already consumed ⇒ redirect `?oauth=error` (generic copy; code logged without response body). `expires_at` stored as ISO string; refresh logic (Task 8) parses it.
  - Redirect status copy on `mailbox.html`: `?oauth=connected` / `?oauth=error` banners (design-system, sentence case).

- [ ] **Step 1: Write failing tests** — `test_mailbox_oauth_views.py` (fake OAuth server via provider-adapter monkeypatch — tests override `PROVIDERS["gmail"]` with a test adapter whose URLs point at `FakeOAuthServer`):
  - `test_start_requires_configured_oauth` (env unset ⇒ no button/redirect error; set ⇒ 302 to consent URL with state+challenge params parsed from the Location header).
  - `test_start_stores_single_use_blob` (session blob fields; verifier≠challenge; S256 relation holds).
  - `test_callback_success_creates_active_connection` (canned token response ⇒ connection `active`, `auth_method=oauth2`, secret encrypted — raw token not a substring of the DB field, `expires_at` ≈ now+expires_in, first poll enqueued, blob deleted).
  - `test_callback_state_mismatch_rejected` / `test_callback_replay_rejected` (Review Focus #3 — second callback with same state ⇒ `?oauth=error`, no second exchange: fake server records one request) / `test_callback_provider_mismatch_rejected` / `test_callback_cross_user_rejected` (blob user_id ≠ requester ⇒ error, no exchange).
  - `test_callback_authorization_code_reuse` (fake token endpoint returns invalid_grant on second exchange of same code ⇒ `?oauth=error`, connection status untouched).
  - `test_callback_error_param_rejected` (`?error=access_denied` ⇒ `?oauth=error`, no exchange).
  - `test_callback_oauth_error_generic_copy` (token endpoint 500 ⇒ `?oauth=error`; response body marker absent from page + logs).

- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run — expect PASS.**
- [ ] **Step 5: Commit** `feat(m8): OAuth consent routes — PKCE session state, single-use callback`.

---

### Task 11: Inbound responses review section

**Files:**
- Modify: `core/views.py` (`removal_request_detail` context), `core/templates/core/removal_request_detail.html`
- Test: `core/tests/test_inbound_responses.py`

**Interfaces:**
- Consumes: Task 1 (`InboundMessage.mailbox_connection`, `medium` choice).
- Produces: `removal_request_detail` context gains `inbound_messages` = owner-scoped `request.inbound_messages.select_related("mailbox_connection").order_by("-received_at")[:20]`; template renders a read-only **Inbound responses** card per row: classification (human label), confidence (`high`/`medium`/`low` — plain words), received timestamp (`M d, Y H:i`), redacted snippet; empty state "No inbound responses recorded."; **no controls of any kind** (no buttons/forms in the section).

- [ ] **Step 1: Write failing tests** — `test_inbound_responses.py`: rows render with classification/confidence/time/snippet; other user's request ⇒ 404 (existing isolation) and their messages never appear; message with `medium` confidence renders the word "medium"; a message whose snippet contains `[redacted]` renders as-is; section contains no `<form`/`<button`; unauthenticated ⇒ redirect.

- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement** view context + template section.
- [ ] **Step 4: Run — expect PASS.**
- [ ] **Step 5: Commit** `feat(m8): read-only inbound responses section on removal request detail`.

---

### Task 12: `poll_mailbox` command modes

**Files:**
- Modify: `core/management/commands/poll_mailbox.py`
- Test: `core/tests/test_poll_mailbox_command.py`

**Interfaces:**
- Consumes: Task 7 `enqueue_mailbox_poll`, Task 8 handler.
- Produces: `poll_mailbox [--connection PK | --all]`. `--connection PK`: enqueue (guarded) one job for that connection (404-style error text if missing/not owned by... operator command — no owner scope; exists check only), print result, **no inline run** (scheduler executes). `--all`: enqueue guarded jobs for every connection with `status != error`, print count. No args: existing behavior unchanged (operator env-var inline path; no-op warning when `UNVEIL_IMAP_HOST` unset).

- [ ] **Step 1: Write failing tests** — `--connection` enqueues exactly one guarded job (second call ⇒ still one); unknown pk ⇒ error message + exit; `--all` enqueues per non-error connection and skips error ones; no-args path unchanged (existing tests in `test_tick_command.py` stay green).

- [ ] **Step 2: Run — expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run — expect PASS.**
- [ ] **Step 5: Commit** `feat(m8): poll_mailbox --connection/--all enqueue modes`.

---

### Task 13: Security & privacy audit pass

**Files:**
- Create: `core/tests/test_mailbox_security.py`
- Modify: implementation files only where a test exposes a gap

**Interfaces:**
- Consumes: everything above.
- Produces: cross-cutting adversarial tests (owner's §5 list, items not yet pinned):
  - `test_no_credentials_in_any_log_across_stack` — run a full connect(trial)+poll+disconnect cycle against fakes with marker strings embedded in the app password and OAuth token; `assertLogs(level="DEBUG")` capture on `core`, `django` loggers + `job.last_error` + `connection.last_error` + audit rows ⇒ markers never appear.
  - `test_no_raw_body_or_unrelated_mail_in_db` — after polling a fixture mixing linked/unlinked/phishing mail: every `InboundMessage.snippet` ≤500 and redacted; no fixture body text appears in any DB text field for unlinked mail (assert row count == linked count).
  - `test_account_deletion_cascades` — user delete ⇒ connections + ciphertext rows + `InboundMessage.mailbox_connection` refs (SET_NULL, rows kept but detached) — assert exact post-delete state.
  - `test_token_refresh_rotation_persisted` (Review Focus #4) — fake token server returns a new refresh_token; after refresh the stored bundle carries the new one; old one never re-sent.
  - `test_refresh_threshold_boundary` — `expires_at = now + 119s` ⇒ refresh attempted; `now + 121s` ⇒ not (fake server request counts).
  - `test_xoauth2_never_falls_back_to_password` — oauth2 connection whose token is rejected ⇒ status error path; server recorded no LOGIN with the password.
  - `test_generic_host_tls_only` — client for generic connections always constructs with TLS (assert no code path builds `IMAP4(` plaintext for user connections; unit-level: `_build_client` result uses IMAP4_SSL).
  - `test_phishing_linked_mail_is_broker_claim_only` — spoofed-From removal-claim mail linked via stolen token ⇒ `BROKER_CLAIMS_REMOVED`, never `VERIFIED_REMOVED` (re-pin end-to-end).

- [ ] **Step 1: Write failing tests**; each failure ⇒ fix the implementation (redaction gaps, cascade gaps).
- [ ] **Step 2–4: Iterate red/green per test.**
- [ ] **Step 5: Commit** `test(m8): cross-cutting security & privacy audit tests + fixes`.

---

### Task 14: Documentation & configuration

**Files:**
- Create: `docs/research/m8-imap-research.md`
- Modify: `unveil/settings.py` (env doc block), `.env.example`, `README.md`, `PROJECT.md`, `CHANGELOG.md`, `docs/roadmap.md`, `docs/security/threat-model.md`, `docs/security/rate-limiting-threat-model.md` (new limit tier), Docker/self-hosting docs where env vars are listed (check `docs/RELEASE.md`, compose files)

**Interfaces:** none (docs only).

- [ ] **Step 1:** Write `docs/research/m8-imap-research.md`: provider auth reality table (spec §4.1), XOAUTH2 mechanics (§4.2), UID/UIDVALIDITY semantics (§4.3 + corrected bootstrap), IDLE-vs-polling decision (§4.4), threading/forgery (§4.5), **revocation findings with sources + dates** (Google endpoint from discovery metadata + developers.google.com; Microsoft Q&A/Learn findings for MSA; RFC 7009), app-password vs OAuth guidance, blocked live-test statement.
- [ ] **Step 2:** settings.py env block: add `UNVEIL_OAUTH_GOOGLE_CLIENT_ID/_SECRET`, `UNVEIL_OAUTH_MICROSOFT_CLIENT_ID/_SECRET`, `UNVEIL_MAIL_POLL_INTERVAL_MINUTES` (15), `UNVEIL_IMAP_TIMEOUT_SECONDS` (30), `UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR` (10); `.env.example` placeholders only.
- [ ] **Step 3:** threat-model.md rows: credential theft at rest (AES-GCM + AAD + no rotation yet), malicious broker mail (untrusted pipeline, drop-unlinkable, no body persistence), forged threading/tokens (owner scope, token primary), mailbox-as-oracle (forward-only, header-first, no history), provider revocation limits (Microsoft manual), generic-host IMAP target (login-required + rate-limited, TLS-only). rate-limiting doc: new tier line.
- [ ] **Step 4:** PROJECT.md (completed features + current milestone), CHANGELOG `[Unreleased]` (honesty labels: OAuth + mailbox **implemented, synthetically tested, not live-verified**; live smoke test remains owner-blocked), roadmap M8 line, README self-hosting env snippet, Docker/compose env passthrough if those files enumerate env vars.
- [ ] **Step 5:** Commit `docs(m8): research, threat model, config examples, changelog`.

---

### Task 15: Full verification, adversarial review, PR & merge

**Files:** none (verification + process).

- [ ] **Step 1:** Full suite: `.\.venv\Scripts\python manage.py test core.tests` ⇒ expect all green (baseline 281 + new; record count).
- [ ] **Step 2:** `manage.py check`, `manage.py makemigrations --check --dry-run` (expect "No changes detected"), seed import idempotency (`migrate --noinput` + `import_seed` twice).
- [ ] **Step 3:** Dependency sanity: `pip freeze` diff vs `main` ⇒ empty (no new deps).
- [ ] **Step 4:** Fresh adversarial review: dispatch a `general` subagent with the diff + spec §3/§5 privacy rules + owner's §5 test list; collect Critical/Important findings; fix each with a pinning test; re-run suite.
- [ ] **Step 5:** Push branch, open PR against `main` (`gh pr create`), watch CI (test + docker jobs), fix failures, merge after CI green (`gh pr merge --merge` or local merge+push per repo convention — repo convention is merge commits on main; use `--no-ff` locally and push, matching M5/M7 history).
- [ ] **Step 6:** Verify `origin/main` synchronized, working tree clean, no tags created, no deployment actions.
- [ ] **Step 7:** Commit any review-fix leftovers; final report to owner: what shipped, test counts, CI evidence, honesty labels, remaining blockers (live smoke test = owner authorization).

---

## Self-review notes (run after writing)

- Spec coverage: §4 research→Task 14; §5.1 scope→Tasks 3/4/9/10; §5.2 client→5/6; §5.3 sync→6/8; §5.4 header-first→6/7/8; §5.5 discard both branches→7/8/13; §5.6 gating→7/11/13; §5.7 rulings→1/6/8/9/10/11; §6 models→1; §7 auth→3/4/9/10/13; §8 client→5/6; §9 pipeline→7/8/12; §10 website→9/10/11; §11 testing→all; §12 config→9/14; §13 deliverables→14; §14 builder-left items distributed into owning tasks.
- Review Focus items 1–5 each map to named tests in Tasks 5/6, 7, 10, 4/8, 8/9.
- Type consistency: `ProviderAdapter` fields identical in Tasks 3/4/9/10; `TokenBundle` in 4/8/10; `enqueue_mailbox_poll` signature in 7/8/9/10/12; `MailboxConnection.status` values in 1/8/9; `LINK_HEADER_FIELDS` in 5/6; secret AAD pattern in 1/9/10/13.
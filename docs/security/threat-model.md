# Unveil — Threat Model (living document)

Status: M1 foundation. **Not production security ready.** No independent
security audit has been performed; claims stay limited to controls
implemented and tested in-tree.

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
| DB/backup theft exposes profiles | AES-256-GCM field encryption, separate master key custody; ciphertext format versioned (`v1:`) |
| Cross-user data access | Every query scoped by owner; views login-required; isolation tests |
| Session theft / CSRF | Django sessions, CSRF middleware, secure/HttpOnly cookie flags in prod settings |
| Weak passwords / credential stuffing | Django PBKDF2 hashing; hosted deployment adds rate limiting + MFA roadmap (M7) |
| Sensitive data in logs | Audit metadata redactor; rule: never log profile payloads, email bodies, passwords; log review in PRs |
| Request sent without consent | Explicit user approval state before any send; no auto-send defaults |
| Malicious removal requests / hosted abuse | Per-user send budgets, rate limits, account suspension path (M3/hosted ops) |
| Identity-document over-collection | Brokers flagged `requires_identity_document`; excluded by default (optout lesson); never ask SSN/ID beyond broker's own process |
| Crypto misuse | AESGCM with fresh random nonce per value; tamper ⇒ decrypt failure; key rotation by version prefix |
| Dependency compromise | Pinned requirements, minimal deps, `pip-audit` in CI roadmap |

## Non-negotiable rules

1. Synthetic identities only in development and tests.
2. Never log raw profiles, request payloads, or mailbox passwords.
3. Never sell/monetize identity information; no analytics/telemetry.
4. Account deletion removes profiles and ciphertext; key destruction
   makes backups unreadable (documented at deletion time).
5. No production-readiness claims without testing + review evidence.

## Residual risks (accepted/open)

Master-key custody is a single point of failure (mitigate: operator
runbook, encrypted offline backup); hosted TLS termination is the
deployer's duty (Compose documents it); email metadata (who was
contacted when) is visible to mailbox providers by design; form
automation future risk requires its own review (M5).

## Reporting

See `SECURITY.md` for disclosure process.

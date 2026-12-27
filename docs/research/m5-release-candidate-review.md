# M5 — Release Candidate Review Report

Date: 2026-12-27 · Branch: `m5-workflow` (commit `d8ce19d`) · Remote: origin, CI green

## 1. Repository state (verified)

| Check | Result |
|-------|--------|
| Branch | `m5-workflow`, tracking `origin/m5-workflow`, in sync |
| Working tree | Clean |
| Merge base with `main` | `6ba3fa3` (M4 merge) |
| Commits ahead of `main` | 13 (M5 implementation + fix + docs) |
| Remote tracking | `origin/m5-workflow` at `d8ce19d`, in sync |
| Latest CI (run 52106843195) | **success** — test + Docker jobs |
| Full test suite | **249 tests passing** (248 baseline + 1 regression test) |
| Django `manage.py check` | Clean (0 silenced) |
| `makemigrations --check --dry-run` | No drift |
| Tracked-secret scan | No matches |
| Docker build | Not available on dev machine (documented); CI Docker job passed |

## 2. Research acceptance status

Six staged BR/IN/BD broker records in `data/brokers.researched-brinbd.json` were reviewed against primary sources (5 of 6 sources fetched and read; justdial sources unfetchable). Full review in `docs/research/m5-brinbd-acceptance-review.md`.

**No production seed data was modified.** Import is pending owner approval.

## 3. Six individual broker decisions

| # | Slug | Name | Jurisdiction | Decision | Corrections required before import |
|---|------|------|-------------|----------|-----------------------------------|
| 1 | `serasa-experian` | Serasa Experian | BR | Approve with corrections | `requires_identity_document` → `unknown` (policy silent; claim from unfetchable page); `opt_out_url` basis → `sourced` (page unfetchable); merge duplicate `data_collected` fact |
| 2 | `jusbrasil` | Jusbrasil | BR | Approve | None — all facts verified against fetched official help article |
| 3 | `truecaller` | Truecaller | IN | Approve | None — all facts verified against fetched unlisting page + privacy summary |
| 4 | `justdial` | Just Dial | IN | **Reject** | All justdial.com pages unfetchable (by researching agent and this review); every claim is "sourced" but unverified. Do not import until sources are fetchable. |
| 5 | `bangladesh-whitepages` | Bangladesh Whitepages | BD | Approve with corrections | `requires_identity_document` → `unknown` (policy silent); merge duplicate `recurrence` facts |
| 6 | `amar-porichoy` | Amar Porichoy | BD | Approve | None — all facts verified against fetched delete-account page + privacy policy |

**Recommended for import (after corrections): 5 records.** Rejected: 1 (justdial).

## 4. Security review findings

A release-blocking defect was found and fixed during this review:

### Defect fixed (commit a6ad576)
**Manual submissions never reached `SENT`.** The `submission_send` job prepared a `SubmissionAttempt` (state=`prepared`) for manual-channel requests but never transitioned the `RemovalRequest` to `SENT`, and no view existed for the user to confirm the manual submission. The request was stuck in `APPROVED` forever, the response deadline never started, and the single-active-effort constraint blocked any future effort for the same (profile, broker).

**Fix:**
- `removal_request_detail` view now handles `POST confirm=yes` for APPROVED manual requests: confirms the prepared `SubmissionAttempt`, transitions `APPROVED → SENT` (setting `sent_at` and `deadline_at` via `compute_deadline`), records a `submission.confirmed` audit event.
- Template shows a confirmation form (with broker opt-out URL + procedure notes) and a submission-history table.
- Added regression test `test_manual_confirmation_transitions_to_sent_with_deadline`.

### Other security findings (no code change needed)
| Area | Finding | Disposition |
|------|---------|-------------|
| Scheduler claiming | Atomic conditional UPDATE prevents double-claiming; 15-min lease with stale-job recovery; exponential backoff capped at 1h; dedupe_key prevents duplicate enqueue | Verified by tests |
| Ambiguous delivery | AMBIGUOUS error class → FAILED terminal, never retried; handler calls `job.complete()` not `job.fail()` | Verified by tests |
| Job payload | Holds IDs/enum keys only; no identity data or free text | Verified by test |
| Encrypted identifiers | AES-GCM, user-bound AAD (`unveil-scan-owner:<user_id>`); cross-user transplant fails safely; plaintext never in responses/logs/audit | Verified by tests |
| Hash-only scans | Return `recheck_unsupported`; no adapter run | Verified by tests |
| Email pipeline | Inbound mail treated as untrusted; size caps; no HTML rendering; attachments ignored; no raw body stored; snippets redacted ≤500 chars; emails scrubbed | Verified by tests |
| Email classification | `removal_confirmed` → `BROKER_CLAIMS_REMOVED` only; never `VERIFIED_REMOVED` | Verified by test |
| Message threading | Reply token `[UVR-<token>]` and Message-ID linking; owner-scoped when job has owner | Verified by design |
| Account deletion | `ScheduledJob.owner` CASCADE-deletes jobs; `RemovalRequest.profile` CASCADE-deletes requests; `DiscoveryScan.user` CASCADE-deletes scans/findings | Verified by model design |
| Audit redaction | `attempt_id` dropped by `audit.redact()` (not in SAFE_KEYS) — no data leak, just less detail | Noted, not release-blocking |

## 5. Test and CI results

| Check | Result |
|-------|--------|
| Full test suite | **249 tests passing** (248 original preserved unmodified + 1 new regression test) |
| Original 182 tests | All passing, zero modifications |
| `manage.py check` | Clean |
| Migration consistency | No drift, no unapplied migrations |
| Remote CI (test + Docker) | Green on `d8ce19d` |

## 6. Outstanding risks (documented, not release-blocking)

- **Per-user daily send cap** not enforced (deferred; architecture reserves the mechanism). Restrict at reverse proxy until implemented.
- **Just Dial record** rejected — all claims unverified due to unfetchable sources. Re-submit when justdial.com is accessible.
- **6 staged BR/IN/BD records** (5 approved with minor corrections) not yet imported into production seed data — awaiting owner approval.
- **No Docker available on dev machine** — Docker build verified only in CI.
- **Pre-existing M5 limitations** (from architecture doc): no Playwright/browser automation, no live broker submissions without owner authorization, no live IMAP mailbox without dedicated test credentials, no per-user rate limiting (M7).

## 7. Merge readiness

**The branch is ready to merge, subject to owner approval of:**

1. The 5 approved broker records (with corrections applied to `data/brokers.researched-brinbd.json` before import)
2. The fix commit (manual confirmation → SENT with deadline)

**Do not merge until:**
- You approve which broker records enter production seed data
- You confirm the manual confirmation fix is acceptable

**Branch:** `m5-workflow` at `d8ce19d`, pushed to origin, CI green, 249 tests passing.

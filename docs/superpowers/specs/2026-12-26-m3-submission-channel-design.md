# M3 — Authorized Broker Submission Channel: Design

Date: 2026-12-26. Scope: move from populated directory to documented,
authorized removal workflows — without live submissions by the agent
(synthetic or misrepresented identities are prohibited by the brief;
live testing requires the user's own authorized identity, flagged below).

## Intent

Unveil should be able to compose a jurisdiction-aware deletion letter
and send it, once the user has explicitly approved, through a recorded
channel. "Submitted" never means "removed": the lifecycle already keeps
broker-claimed and independently verified distinct; this design keeps
that for email (and structures web-form/API for later).

## Approaches considered

**A. Email-first channel (chosen).** Settings for SMTP already exist
(`UNVEIL_EMAIL_*`, EMAIL_BACKEND fallbacks). One management command
`send_removal` reads APPROVED requests, composes the letter via
`core.letters.build_deletion_email`, sends, records the sent state +
deadline + audit event with actor. Nothing auto-sends; APPROVED is the
consent gate already implemented. Replay-safe: duplicate requests to the
same broker/profile are blocked by the uniqueness constraint (deferred
to the command itself checking pending/active requests).
Trade-off: email reach is limited for people-search sites that demand
web forms — but it is the verifiable, auditable first channel and
matches prior art (optout/invisibilia).

**B. Web-form + Playwright channel now.** Rejected for M3: Playwright
on a headless CI runner would hit CAPTCHAs/identity challenges we are
forbidden to bypass; proper human-in-loop form automation belongs to M5
with its own security review.

**C. Background queue (RQ/Redis).** Rejected for M3: tick-loop style
management command avoids new infra; queue introduced only when hosted
load proves the need (architecture decision stands).

## Parts decided

- `Broker.submission_channels`: JSON list of channel dicts
  `{"channel": "email"/"web_form"/"api"/"manual", "value": ..., "basis": ...}`.
  Replaces flat `removal_channels` for channel-level provenance.
- `RemovalRequest`: add `approved_at`, `approved_by` audit; uniqueness
  check `(profile, broker)` on active (non-terminal) requests inside
  `transition(APPROVED)`.
- Management command `send_removal [--approve-request <id> | --due]`:
  with `--approve-request`, marks APPROVED after user confirmation
  prompt (non-interactive: requires `--confirm`); without, previews
  what is due next_action_at. Sends via Django SMTP backend, records
  `SENT` + deadline + `request.transition` audit event.
- No unsourced deadlines ever materialize into letters (null deadline
  ⇒ plain request, never a fabricated legal period).
- Disclosure fields are caller-selected; default minimal set
  (legal_name + emails).

## Left to the builder (M3+)

- Web-form channel wiring (M5, human-in-loop), IMAP reply reading
  (classification skeleton), per-user send budgets/rate limiting (M3/
  hosted ops), broker batch testing by the user with their own identity
  (blocker — see open question).
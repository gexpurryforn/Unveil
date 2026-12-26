# Unveil M3 Submission Channel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (execution method pre-supplied by project brief: autonomous native execution, no permission gates for ordinary tasks). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Authorized, auditable email removal channel: explicit-approval send, jurisdiction-aware letter composition, deadline + audit recording, no auto-send.

**Architecture:** Add `submission_channels` to Broker, `approved_at`/`approved_by` and active-request uniqueness to RemovalRequest, one management command `send_removal` wired to the existing lifecycle + letter builder.

**Tech Stack:** Python 3.11, Django 5.2, stdlib smtplib/email via Django email backends already in settings.

**Spec:** `docs/superpowers/specs/2026-12-26-m3-submission-channel-design.md`

## Global Constraints

- Nothing auto-sends; APPROVED is the consent gate.
- Null-deadline jurisdictions ⇒ plain request, never a fabricated period.
- Disclosure fields caller-selected; ValueError on missing/empty lists.
- Synthetic identities only in tests; no live broker submissions by the
  agent (brief prohibition — live testing needs the user's own
  authorized identity).

## Review Focus

- Duplicate active requests to same (profile, broker) must be rejected.
- send_removal must not send without --confirm/approval flow.
- Null-deadline requests get next_action_at policy, not a fabricated deadline.
- Audit event emitted on every send with actor + states.

---

### Task 1: Broker submission_channels + RemovalRequest approval fields

**Files:**
- Create: `core/migrations/0007_*.py` via makemigrations
- Modify: `core/models.py`
- Test: extend `core/tests/test_registry.py`

**Interfaces:**
- Consumes: Task 1 produces `submission_channels` JSONField on Broker
  (list of `{channel, value, basis}`), `RemovalRequest.approved_at`
  (DateTimeField null), `RemovalRequest.approved_by` (FK user null).
- Produces: `transition("APPROVED")` rejects when an active
  (non-terminal) RemovalRequest already exists for (profile, broker).

- [ ] **Step 1: Write the failing test**

```python
def test_submission_channels_and_approval_uniqueness(self):
    ...
```

- [ ] **Step 2: Run test — expect FAIL** (fields missing)
- [ ] **Step 3: Implement** models + migration
- [ ] **Step 4: Run test — expect PASS**
- [ ] **Step 5: Commit**

### Task 2: Approval gate in lifecycle.transition

**Files:**
- Modify: `core/lifecycle.py`
- Test: extend `core/tests/test_lifecycle.py`

**Interfaces:**
- Consumes: Task 1 fields.
- Produces: `transition(request, "APPROVED", actor=user)` sets
  `approved_at`, `approved_by`; rejects when an active request for the
  same profile+broker already exists (InvalidTransition).

- [ ] Step 1: Write failing test for APPROVED uniqueness + approval stamps
- [ ] Step 2: Run — expect FAIL
- [ ] Step 3: Implement
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Commit

### Task 3: Letter builder tests green (`core/letters.py`)

**Files:** already created; tests in `core/tests/test_letters.py` — just verify green.
- [ ] Step 1: Run `core.tests.test_letters` — expect PASS
- [ ] Step 2: Commit

### Task 4: `send_removal` management command

**Files:**
- Create: `core/management/commands/send_removal.py`
- Test: `core/tests/test_send_removal.py` (fake SMTP via Django locmem backend)

**Interfaces:**
- Consumes: RemovalRequest APPROVED, broker submission_channels email
  value, letter builder output.
- Produces: sends via Django email backend; transitions to SENT with
  deadline_at/next_action_at; audit event `request.transition`.
- `--approve-request <id> --confirm` flow: validates APPROVED, sends.
- `--preview` mode: lists due requests without sending.

- [ ] Step 1: Write failing preview test (lists due, sends nothing)
- [ ] Step 2: Run — expect FAIL
- [ ] Step 3: Implement preview mode
- [ ] Step 4: Run — expect PASS
- [ ] Step 5: Write failing send test (locmem backend, outbox length)
- [ ] Step 6: Run — expect FAIL
- [ ] Step 7: Implement send path + audit
- [ ] Step 8: Run — expect PASS
- [ ] Step 9: Commit

### Task 5: Security review & deadline unit tests

- [ ] Step 1: Fresh adversarial review (crypto, keys, authz, isolation,
  secrets, Docker) — record findings
- [ ] Step 2: Fix confirmed issues TDD-style, full suite green
- [ ] Step 3: Commit

---

**Completion contract:** full suite green offline (SQLTIte), `manage.py check` clean, import_seed idempotent, send_removal preview/send verified with locmem backend, Dependabot merges landed upstream.

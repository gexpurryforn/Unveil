# M9 — Whole-System Security & Production Readiness: Design

Date: 2026-12-30
Status: approved-by-spec (operator pre-authorized full milestone through merge;
intermediate-approval questions explicitly opted out of)

## 1. Intent and why

M1–M7 merged incrementally, each with its own review. That establishes
per-milestone quality, **not** that the integrated application is secure:
cross-cutting interactions (auth × jobs × mailbox × submissions × infra) have
never been reviewed as one system, and no production-deployment verification
has ever been run. M9 is an implementation and verification milestone:
harden the integrated codebase, verify it in a production-like configuration,
and publish an honest readiness assessment. Deliverable: a hardened, fully
tested codebase merged into `main`, plus `docs/production-readiness.md`.

## 2. Goals / non-goals / anti-goals

**Goals**
- Whole-system threat model across the seven surfaces in the spec (auth/sessions,
  identity & sensitive data, mailbox, submissions, background jobs, web app,
  infrastructure).
- Independent dependency/supply-chain inspection (pip-audit, tracked-file/secrets
  scan, GitHub Actions permissions, Dependabot, Docker build practices).
- Adversarial testing with fresh-context reviews + targeted regression tests
  (cross-user access, OAuth hostility, forged mail headers, races, deletion
  during jobs, hostile configuration).
- **Fix** every Critical/Important finding with regression tests; ledger Minors
  with impact/mitigation/follow-up.
- Production configuration hardening (§6 list) without paid infrastructure.
- Reproducible production-like verification: prod settings with DEBUG off,
  PostgreSQL (not only SQLite), multi-worker shared rate limits, scheduler
  independent of web workers, migration from current schema, backup/restore,
  interrupted-job recovery, missing/invalid config behavior.
- `docs/production-readiness.md` with implemented / tested / reviewed /
  unverified / limitations / operator actions / blockers / suitability verdict.
- Documentation consistency (PROJECT, threat models, README, Docker/self-hosting,
  `.env.example`, CHANGELOG, roadmap).

**Non-goals**
- No release tag, no hosted deployment, no paid infrastructure.
- No new runtime dependencies without documented security/functional need.
- No Redis/Celery/managed-DB/managed-monitoring requirements.
- No live-provider verification (real Gmail/Outlook OAuth, real IMAP, real
  broker submissions, real identities) — permanently out of scope for the agent;
  these remain operator actions, labeled as such.
- No independent security certification or penetration-test claims.

**Anti-goals** (failure modes)
- Do not call prior milestone reviews proof of integrated security.
- Do not call a clean `pip-audit`/test suite proof of security.
- Do not weaken existing tests or relabel severities to hide findings.
- Do not stop at documentation/checklists — fixes must land.
- Do not silently skip untestable items — label them with the exact blocker.

## 3. Constraints

- Windows dev host; **no local Docker, no local PostgreSQL** (verified:
  `docker`/`psql` absent). CI has Docker (docker job in `ci.yml` green).
- Synthetic identities, local databases, fake providers only
  (`core/tests/oauth_test_server.py`, `imap_test_server.py` exist).
- Preserve the existing architecture (Django 5.2 monolith, SQLite dev /
  PostgreSQL prod via dj-database-url, DB-backed rate limiter, tick scheduler,
  frozen M4e UI) unless evidence forces a change.
- M6/M7/M8 invariants intact: AMBIGUOUS never auto-retried; at-most-one
  delivered message per approval epoch; fail-closed rate limiting; read-only
  IMAP; privacy pipeline.
- Operating rules: authorized through merge; preserve unrelated changes;
  honest labels everywhere.

## 4. Approaches considered

**A. Documentation-only audit** (write threat model + readiness doc, no code
changes unless trivially obvious). Rejected: the spec explicitly demands an
implementation milestone ("Fix findings, not just document them"), and prior
milestones show real cross-cutting defects survive per-milestone reviews.

**B. Full pipeline, local production-like environment.** Recon → threat model →
supply chain → adversarial review/fixes → prod config → local Docker/PG
verification → readiness doc → PR/merge. Rejected *variant*: installing
PostgreSQL/Docker on the host — intrusive, persistent system changes, and not
reproducible for other contributors.

**C. Full pipeline with CI-based production-like verification (SELECTED).**
Same as B, but §7's PostgreSQL/multi-worker verification runs through a new
GitHub Actions job using a `services: postgres` container (GitHub runners have
Docker; the repo already builds Docker images in CI). The job runs: prod
settings validation (`check --deploy` with prod env), `migrate` from the
current schema, the full test suite against PostgreSQL, and a multi-worker
shared-counter smoke check (two processes, one DB). Backup/restore and
interrupted-job recovery are scripted as reproducible commands and verified
against SQLite locally (PG equivalents exercised by the CI job where feasible).
Every locally-impossible item is labeled in `production-readiness.md` with the
exact blocker (no local Docker/PG on the dev host).

Why C wins: it satisfies "reproducible" and "PostgreSQL rather than only
SQLite" using infrastructure the project already has, adds no host mutations,
and keeps the verification in CI where future changes re-run it automatically.

## 5. Method (phases)

1. **Baseline recon** (spec §1): git/CI state, all docs, full-app inspection,
   sensitive-data lifecycle trace, deployment-dependent assumptions,
   doc-vs-behavior consistency. Parallel fresh-context explore agents per area;
   findings synthesized here. (In progress at design time.)
2. **Threat model** (spec §2): extend `docs/security/threat-model.md` (or add
   `docs/security/whole-system-threat-model.md` if the existing doc is
   milestone-shaped — decide from recon) covering all seven surfaces with
   assets, threats, existing controls, residual risk. Honest: reviewed, not
   audited.
3. **Supply chain** (spec §3): pip-audit (done: clean, 2026-12-30 — labeled as
   "no *known* vulnerabilities", not "no vulnerabilities"), tracked-file/secrets
   scan (done: `db.sqlite3`/logs ignored, nothing secret tracked),
   `.github/workflows/ci.yml` permissions/pinning review, `dependabot.yml`
   review, Dockerfile/`.dockerignore`/compose review, release-artifact hygiene
   (RELEASE.md checklist alignment).
4. **Adversarial testing** (spec §4): fresh-context adversarial subagent(s)
   over the integrated app (not per-milestone diffs) with the spec's test list;
   plus targeted regression tests written RED→GREEN for each confirmed finding.
   Hostile cases: cross-user object access, OAuth callback hostility, forged
   threading headers, malicious MIME, token replay, concurrent authorize/submit,
   rate-limit races, malformed broker responses, scheduler retry/duplicate
   delivery, DB failures, deletion during active jobs, error/log leakage,
   hostile/missing configuration.
5. **Fixes** (spec §5): classify Critical/Important/Minor; fix C+I with
   regression tests first; verify each fix independently (full suite + targeted);
   ledger Minors (impact, mitigation, follow-up). No speculative rewrites.
6. **Production configuration** (spec §6): production env validation (already
   strong: fail-closed env, SECRET_KEY strength, vault key check, ALLOWED_HOSTS
   no-`*`), close the `check --deploy` gap (SSL redirect / HSTS decision —
   built-in vs reverse-proxy responsibility, documented either way), secure
   cookies (verify), SMTP/OAuth/IMAP/rate-limit/scheduler config review,
   logging redaction audit, health checks, backup/restore instructions,
   account-deletion/retention behavior, Docker deployment defaults.
   Operator responsibilities explicitly documented.
7. **Deployment-readiness verification** (spec §7): the CI postgres job (see
   Approach C) + local reproducible scripts (`scripts/` or documented commands)
   for migrate-from-schema, backup/restore, interrupted-job recovery,
   missing/invalid config fail-fast. Distinguish tested configs from untested
   assumptions everywhere.
8. **Readiness assessment** (spec §8): `docs/production-readiness.md` —
   implemented / tested / reviewed-only / unverified / architectural
   limitations / required operator actions / blockers to public hosting /
   suitability verdict (private staging vs limited beta vs public production).
   Explicit distinctions: synthetic OAuth/IMAP vs live providers; synthetic
   broker workflows vs real submissions; single-DB concurrency vs multi-host;
   internal adversarial review vs external audit.
9. **Documentation** (spec §9): PROJECT.md, threat models, SECURITY.md, README,
   Docker/self-hosting docs, `.env.example`, CHANGELOG, roadmap — consistent
   status everywhere.
10. **Commit/PR/merge** (spec §10): branch `m9-security-readiness`, reconcile
    with `main` (`a990dc2`), commits, push, PR, diff inspection, CI green,
    **final fresh-context adversarial review of the M9 diff**, merge `--no-ff`,
    verify `main` == `origin/main`, clean tree. No tag, no deploy.

## 6. Builder-check rulings (2026-12-30, internal check; operator opted out of
## intermediate questions — rulings derived from the spec itself)

**R1 — Deferred limitations vs fixable findings.** Items deferred by prior
explicit rulings (MFA, master-key rotation/re-encryption tooling, account
suspension, absolute session timeout, Microsoft local-only revocation,
single-DB rate-limit sharing) are **ledgered** as known architectural
limitations / operator actions / blockers-to-public-hosting in
`production-readiness.md` and the threat model — they are not automatic fix
targets, and ledgering them is exactly what spec §8 asks for. Relabeling a
*new* defect as "deferred" to avoid fixing it remains prohibited. Two
exceptions get fixed because the spec puts them in scope directly:
(a) anything the M9 verification surfaces as a genuine production blocker
within §6's list ("Docker deployment defaults" — see R2); (b) any Critical/
Important finding from the fresh whole-system review regardless of history.

**Severity rubric (published in the plan, M7 precedent):**
- **Critical** — exploitable on the integrated system: cross-user data
  exposure, unauthorized/consent-violating submission, auth or authorization
  bypass, silent loss of authorized work.
- **Important** — realistic exploitation path, data-integrity loss, or a
  production blocker within spec §6's scope (e.g. dev-grade production
  server config).
- **Minor** — hardening/hygiene with limited impact; ledgered with impact,
  mitigation, recommended follow-up (never silently dropped).

**R2 — Docker: harden, not just document.** Spec §6 says "review and
implement where necessary" and lists "Docker deployment defaults" and
"background scheduler operation"; the threat model itself tracks
gunicorn/non-root/digest-pinning as "tracked for M7 with CI" — M7 merged
without it, leaving a dangling tracker. M9 closes it:
- Add **gunicorn** (the one justified new runtime dependency: Django's
  runserver is documented not-for-production; the current image runs it as
  root) — justification recorded in CHANGELOG + requirements comment.
- Dockerfile: non-root user, pinned base image, gunicorn entrypoint, no
  runserver in the production path.
- docker-compose: add a **scheduler service** (`manage.py tick --interval`)
  so scheduled automation runs independently of web workers (§7 requires
  verifying exactly this); web + scheduler share the database (rate limits,
  job claims) — the multi-worker property M7 relies on.
- CI docker job extended to smoke the hardened image (build, migrate,
  `check --deploy`, gunicorn boot + `/healthz`).
- If gunicorn proves incompatible with something in verification, fall back
  to documenting the image as dev-grade with the exact blocker — never
  silently.

**R3 — "Migration from the current schema" = reading (a).** No released or
deployed version exists (no tags, "no release or deployment yet"), so an
upgrade-path test from an older deployed schema (reading (b)) is
meaningless. The CI postgres job applies the full chain `0001–0024` to an
empty PostgreSQL database and runs the suite against it; the readiness doc
labels the claim exactly that way.

**Other builder decisions (settled, marked as such):**
- Threat-model layout: **extend** `docs/security/threat-model.md` (it is the
  living document; add an M9 whole-system review section + refresh its stale
  `0.1.0a1` status header). No parallel file.
- CI postgres job: full suite on PG if runtime allows (< ~10 min), else
  documented smoke subset; CI postgres version matches compose
  (`postgres:16-alpine`).
- `pip-audit` added as a permanent CI step (trivial, consistent with §3).
- HSTS/SSL-redirect: keep HSTS; do NOT enable built-in `SECURE_SSL_REDIRECT`
  without `SECURE_PROXY_SSL_HEADER` (redirect-loop risk behind the compose
  proxy); document proxy TLS responsibility + provide env-gated
  `SECURE_PROXY_SSL_HEADER` support for operators who want built-in HTTPS.
- Minor-finding ledger: the M9 plan file (M7 precedent) + readiness doc
  summary. Working ledger: `.superpowers/sdd/2026-12-30-m9-security-readiness/
  findings.md` (gitignored).
- Backup/restore: scriptable as documented `manage.py`/`pg_dump`/SQLite
  commands verified in CI + locally (SQLite); labeled per environment.

## 7. Verification & honesty labels (binding for all M9 output)

- "Implemented + synthetically tested" / "reviewed only" / "unverified —
  blocker: X" — no fourth label.
- Clean scans prove absence of *known* issues only.
- No live-provider, real-identity, or third-party-intrusive testing.
- Internal adversarial review ≠ independent audit; state this in every doc.
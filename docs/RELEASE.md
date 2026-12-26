# Release checklist (maintainer)

Applies to pre-releases (`0.1.0aN`) and later. Publishing to GitHub or
Publik HQ is a maintainer action that always needs explicit owner
approval — never publish from automation without it.

## Before tagging

- [ ] Bump `__version__` in `unveil/__init__.py`.
- [ ] Update `CHANGELOG.md` (version, date, Added/Changed/Known limitations).
- [ ] `$env:UNVEIL_ENV='dev'; python manage.py check` clean.
- [ ] `$env:UNVEIL_ENV='dev'; python manage.py test core.tests` green.
- [ ] `python manage.py import_seed` twice → second run updates, creates 0.
- [ ] Secrets scan: `git ls-files | Select-String env` shows no `.env`;
      grep tracked files for private-key headers / real credential patterns.
- [ ] No local datasets tracked: `git ls-files data` lists seeds only.
      CPPA terms resolved 2026-12-26 (ca.gov Ownership: state site
      information is public domain unless otherwise indicated) — a
      transformed snapshot *may* be committed with provenance, but the
      alpha ships the import pipeline only (no stale snapshot, no raw
      CSV with street addresses).
- [ ] Dependency audit (`pip-audit`) reviewed; advisories dispositioned.
- [ ] `PROJECT.md` current (milestone, completed, known issues).
- [ ] Threat-model limitations still accurate for this tag.

## Tag and publish

- [ ] `git tag v<version>` and push tag/branch (maintainer-run).
- [ ] GitHub release notes from the CHANGELOG section. Attach nothing
      containing secrets or local databases — release assets are source only.
- [ ] CI green on the tag (first CI/Docker-build run for a given workflow
      change is unverified until observed — check the run, don't assume).

## Publik HQ (distribution only, optional)

- Repository must be **public** (private repos are refused) with a GitHub
  release. Prepare listing text from README (name ≤18 chars, summary ≤80,
  about ≤1500 chars, plain language, no links).
- **Gate:** the "Sign in with publik" module is a runtime identity
  dependency for a sensitive-data app. Integrate only after its own
  security review (see `docs/security/threat-model.md`); until then a
  listing may be held — that is acceptable. Never publish without the
  owner's explicit yes on the derived-manifest checklist.

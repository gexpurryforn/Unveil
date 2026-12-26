# Contributing

## Setup

See `README.md` quickstart. Tests: `python manage.py test` (must pass,
offline, SQLite). Follow the TDD workflow in the Superpowers plans
under `docs/superpowers/plans/`: failing test first, minimal code.

## Non-negotiable rules

- **Synthetic data only.** Never commit real names/addresses/emails/
  phone numbers, real identity documents, or live broker credentials.
  Fixtures use `example.invalid` and fictional records.
- **Never log sensitive payloads** (profiles, email bodies, passwords,
  tokens). Audit metadata goes through `core.audit.redact`.
- **Broker records need provenance:** `source_url` + `source_license`
  + verification date, or the record does not ship. No fabricated
  broker contacts, counts, or capabilities.
- **Deadlines are sourced or null.** Cite the official text; unsourced
  jurisdictions keep `deadline_days: null` and plain-language letters.
- No copied proprietary code/designs from commercial services.

## Pull requests

Small, single-purpose, tests included. Describe what was verified and
how (commands + output). Update `PROJECT.md` when behavior, schema,
or roadmap status changes.

## Community

Be respectful and assume good intent. Security issues follow
`SECURITY.md` (private reporting), never public issues.

# Security policy

## Supported versions

Only the current `main` development line is supported during the M1
foundation phase. No production-readiness claims are made for
pre-1.0 milestones.

## Reporting a vulnerability

Please report privately via GitHub Security Advisories once the
repository is published (enable private vulnerability reporting at
publish time), or contact the maintainers through the repository's
listed contact. Do not open a public issue with exploit details, and
never include real personal data, credentials, or production payloads
in a report — synthetic reproductions only.

## Scope notes

Unveil handles extremely sensitive identity data by design. Reports
about cross-user data isolation, encryption misuse, sensitive-data
logging, or request submission without authorization are highest
priority. See `docs/security/threat-model.md` for assets, controls,
and accepted residual risks.

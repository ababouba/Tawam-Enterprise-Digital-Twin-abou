# Delivery and verification report

**Build:** Tawam 0.1.0-alpha (`0.1.0a0`) · **License:** Apache-2.0 · **Verification note:** 2026-12-07

## What is delivered

A runnable synthetic-data reference application for a discrete manufacturer: 18 catalogue-driven
offices and BDI agents, an append-only event store, projections, evidence-aware KPIs, simulation,
proposal and approval workflows, a local outbox, audit and kill-switch controls, FastAPI/SSE, and
a browser UI in English, Arabic (RTL), and Simplified Chinese. SQLite is the zero-setup default;
PostgreSQL is an optional backend. The system does not write to ERP/MES/SCADA/PLC equipment.

## Latest locally verified checks

The checks below were run in separate invocations to stay within the available execution window.
They are not presented as one monolithic test-suite result.

| Check | Result | Notes |
|---|---:|---|
| Unit tests | 429 passed | Full `tests/unit` group; no warnings in the final run |
| Store contract (SQLite) | 24 passed | 26 PostgreSQL cases skipped because `TAWAM_TEST_POSTGRES` was not configured |
| Browser JavaScript parse | 15 modules passed | Native ES modules parse successfully |
| Feature registry shape | 46 records | 44 done, 2 partial; shape-only check does not execute feature evidence |
| Installed wheel smoke | HTTP 200 | Health, home, OpenAPI and shipped assets from outside the source checkout |
| Installed wheel UI/API acceptance | 73/73 | 16 served assets, 178 imports, 9 screens; no missing asset/module/route; full governed HTTP smoke passed |
| Wheel and sdist contents | Passed | Runtime views, SQLite/PostgreSQL migrations, docs, tests, workflows, LICENSE and NOTICE included |
| GitHub source archive | Passed | 172 files; GitHub workflows and templates included; no `.env`, database, cache or `.git` content |
| Dependency/secret scan | Passed with review warnings | 52 declared/transitive distributions checked; MPL/mixed licence notices and optional pg8000 absence reported |

The following functional groups passed in separate runs earlier in this release-preparation cycle,
before the final packaging and documentation adjustments: replay (12), all-office integration (36),
API contracts (78 passed, 4 skipped), and bearing end-to-end (16 passed, 4 skipped). These results
are kept as separate evidence, not combined into a single aggregate.

## Not verified locally / limitations

- A single-process `pytest tests` run and the complete evidence harness exceeded the local execution
  time budget. Their results are not claimed as green.
- PostgreSQL-specific tests need a live PostgreSQL service. The local SQLite tests do not prove
  PostgreSQL parity. GitHub Actions is configured with a disposable PostgreSQL 17 service.
- Real Chromium automation was not completed in the constrained local environment. CI installs
  Playwright Chromium and runs the browser driver.
- Docker Compose was reviewed and its files are covered by deployment tests, but a live Docker
  daemon was not available for a full container lifecycle test.
- Ruff was configured in CI, but a native Ruff executable was not available in the final local
  environment. The CI workflow installs the declared development extra and runs it.
- The dependency scan is a project-dependency metadata check, not legal advice or a substitute for
  reviewing full transitive dependency and asset licensing for every release.

## Acceptance gaps

The feature registry deliberately records 44 done and 2 partial out of 46. F-201 is partial
because the app uses signed demo personas and role checks, not OIDC/SSO. F-202 is partial because
the shipped UI is native HTML/CSS/JavaScript, not React as named in the source specification. See
`harness/features.json` and `docs/RESEARCH_AND_ADOPTION.md`.

## Operational boundary

All seed events and built-in company data are fictional. Model outputs and scenario values are not
calibrated to a real plant. Persona tokens are not enterprise identity. The ERPNext adapter is
read-only. No live external actuator is included. A production pilot requires owner decisions,
real-data governance, model calibration and holdout validation, identity integration, security
review, backup/restore exercises, and a separately reviewed external integration boundary.

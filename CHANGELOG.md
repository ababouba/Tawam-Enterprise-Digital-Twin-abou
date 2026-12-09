# Changelog

All notable changes to Tawam are documented here. The project is in Alpha; interfaces may change
before a stable release.

## [0.1.0-alpha] — 2026-12-07

### Added
- Integrated event-sourced digital-twin application with 18 catalogue-driven offices and BDI agents.
- FastAPI/SSE API and multilingual browser interface (English, Arabic RTL, Simplified Chinese).
- SQLite default store and optional PostgreSQL backend.
- Evidence-aware KPIs, SimPy what-if scenarios, governed proposals, human approvals, outbox, audit,
  and operational runbook.
- GitHub-ready documentation, CI, CodeQL, Dependabot, contribution and security policies.

### Changed
- Corrected PostgreSQL optional dependency to `pg8000`, the driver imported by the backend.
- Added packaged web assets and migrations for wheel installations outside a source checkout.
- Changed the development listener default to loopback and disabled forwarded-header trust unless
  an explicit proxy allow-list is configured.
- Changed Compose to require generated independent secrets, use a least-privilege app role, avoid
  publishing PostgreSQL, and bind the application port to host loopback.
- Marked F-201 (OIDC) and F-202 (React) as partial because the current implementation uses demo
  personas and native browser ES modules, respectively.

### Known limitations
- PostgreSQL, Chromium, and Docker runtime checks still require their external services in CI or a
  suitable local environment.
- The app is not production-hardened and is not approved for direct external or physical actuation.

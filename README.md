# Tawam — Governed Enterprise Digital Twin

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB.svg)](https://www.python.org/)
[![Project status](https://img.shields.io/badge/Status-Alpha-orange.svg)](CHANGELOG.md)

**Tawam** (توأم, “twin”) is a runnable, synthetic-data digital-twin reference application for a
fictional discrete manufacturer. It combines an event-sourced company model, 18 catalogue-driven
business offices, BDI agents, SimPy what-if simulation, evidence-aware KPIs, human-governed
proposals, an audit trail, and a browser interface.

> **Project status: Alpha / research reference.** Tawam is not a certified industrial control
> system, not an ERP replacement, and not approved for direct ERP/MES/SCADA/PLC writes. All
> bundled company records are synthetic. Read [Security](SECURITY.md), the
> [Architecture](docs/ARCHITECTURE.md), and the [Delivery report](docs/DELIVERY.md) before use.

## What it contains

- **18 offices and BDI agents** driven by the normative `catalog.yaml` catalogue.
- **Append-only event history** with temporal fields, validation, deduplication, conflict handling,
  projections, replay, and audit-chain verification.
- **Evidence-aware beliefs and KPIs** that distinguish known, missing, stale, conflicted, and
  insufficient data instead of manufacturing healthy-looking zeros.
- **Governed proposals** with policy checks, role restrictions, proposal digests, human approval,
  precondition revalidation, an idempotent outbox, and a kill switch.
- **SimPy scenario modelling** with repeatable replications, uncertainty intervals, paired
  comparisons, parameter provenance, and model-credibility checks.
- **FastAPI and SSE** plus a browser-native UI in English, Arabic (RTL), and Simplified Chinese.
- **SQLite by default** for a zero-service local run, with an optional PostgreSQL backend.

The accepted architecture is a modular monolith: one backend process serves the API and UI.
The application intentionally has no external CDN or JavaScript build requirement.

## Quick start — local SQLite

Requirements: Python 3.12 or newer.

```bash
python -m venv .venv

# Linux / macOS
source .venv/bin/activate

# Windows PowerShell
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python scripts/serve.py
```

Open <http://127.0.0.1:8000/>. The default listener is loopback-only. The first start creates a
local `.tawam/` database and seeds a fictional company. No API key, model download, PostgreSQL
server, or Node.js runtime is required for the application itself.

To use a different local SQLite database:

```bash
TAWAM_DB=/absolute/path/to/tawam.db python scripts/serve.py
```

For the application PostgreSQL backend, set `TAWAM_DATABASE_URL` (not `TAWAM_DB`):

```bash
TAWAM_DATABASE_URL='postgresql://tawam_app:SECRET@localhost:5432/tawam' \
TAWAM_PG_MIGRATE=0 python scripts/serve.py
```

The database must already be provisioned and migrated by its owner. Do not put a real password
in shell history or commit it; use a secret manager for any shared environment. The Compose
example below generates and injects separate credentials automatically.

PowerShell:

```powershell
$env:TAWAM_DB = "$PWD\tawam.db"
python scripts/serve.py
```

## Optional PostgreSQL Compose stack

The PostgreSQL backend uses `pg8000`; install the matching extra before running the stack. Compose
requires three independent secrets and does not publish PostgreSQL to the host.

```bash
python -m pip install -e ".[dev,postgres]"
python scripts/generate_secrets.py
# This creates a private .env with independent random values (mode 0600).
docker compose up --build
```

Open <http://127.0.0.1:8000/>. The app port is published on loopback only. The app connects as the
least-privilege `tawam_app` role. Migrations run during first database initialization; the role
password is replaced by the generated `TAWAM_APP_PASSWORD`. Keep `.env` private and never commit
it. Stop the stack with `docker compose down`; `docker compose down -v` permanently deletes its
local PostgreSQL data volume.

The Compose stack is for local development and evaluation, not production deployment. Production
requires managed secret injection, real identity, TLS, monitoring, backups, network policy, a
reviewed migration strategy, and an operator-owned database lifecycle.

## Main application screens

| Screen | Purpose |
|---|---|
| Home / command centre | Company attention, KPIs, event-log integrity, recent events |
| Map | Order-to-cash flow and office relationships |
| Inbox | Inspect proposals, evidence, assumptions, costs, reversibility, and required reviewer |
| Lab | Run scenarios and compare replications and uncertainty intervals |
| Agents | Inspect agent status, autonomy level, evaluation scorecards, and capability gaps |
| Agent detail | Inspect goals, plans, beliefs, intentions, and catalogue references |
| Governance | Verify audit chain, inspect outbox, view permissions, operate kill switch |
| Cash | Inspect the evidence behind cash position and proposal impact |
| Settings | Demonstration persona, locale, theme, and build information |

## Architecture and trust boundaries

The normal flow is:

```text
Synthetic / CSV / read-only ERP source
              │
              ▼
  Validate → deduplicate → quarantine conflicts
              │
              ▼
       Append-only event store
              │
              ▼
       Rebuildable projections
              │
       ┌──────┴────────┐
       ▼               ▼
  KPIs / beliefs    SimPy models
       │               │
       └──────┬────────┘
              ▼
       BDI agent proposals
              │
      Policy + role checks
              │
        Human approval
              │
    Revalidate proposal digest
              │
       Idempotent outbox
              │
     Simulated/local executor
              │
       Audit + reconciliation
```

The agent runtime reasons and proposes; it does not grant itself authority. The bundled persona
tokens are an HMAC-signed demonstration mechanism, **not** OIDC, SSO, MFA, verified employee
identity, or tenant isolation. The ERPNext adapter is read-only. No live external actuator is
included. See [Architecture](docs/ARCHITECTURE.md) and [Research adoption decisions](docs/RESEARCH_AND_ADOPTION.md).

## Verification

Use the following checks from a clean checkout:

```bash
python -m pip install -e ".[dev]"
PYTHONPATH=src python -m pytest tests -q
ruff check src tests scripts
node scripts/check-web.mjs
python scripts/scan.py
PYTHONPATH=src python scripts/check_harness.py --shape-only
```

For PostgreSQL backend parity, install the optional extra, provision a **disposable** PostgreSQL
16/17 test database, and set `TAWAM_TEST_POSTGRES`:

```bash
python -m pip install -e ".[dev,postgres]"
PYTHONPATH=src TAWAM_TEST_POSTGRES="$TAWAM_TEST_POSTGRES" \
  python -m pytest tests/integration -q
```

To verify a running server:

```bash
python tests/browser/serve_check.py --base http://127.0.0.1:8000
python scripts/http_smoke.py --base http://127.0.0.1:8000
```

Playwright Chromium is needed for the optional real-browser driver:

```bash
python -m pip install playwright
python -m playwright install chromium
python tests/browser/drive.py --base http://127.0.0.1:8000 --shots ./artifacts/browser
```

The latest recorded segmented verification is documented in [docs/DELIVERY.md](docs/DELIVERY.md).
It records the latest test groups separately and does **not** claim that a single-process
full-suite or local PostgreSQL/Chromium/Docker run completed in the constrained session. GitHub
Actions is configured to perform the external-service and browser checks.

## Acceptance status and known gaps

The feature registry contains 46 items: **44 done, 2 partial, 0 todo**. The partial items are
intentionally visible:

- **F-201 — OIDC:** role enforcement and signed demonstration personas exist; OIDC/SSO and MFA do
  not. Enterprise identity integration is not implemented.
- **F-202 — React:** the delivered UI is native HTML/CSS and JavaScript ES modules, not React. The
  tested screens, languages, and RTL behaviour exist; the technology requirement remains a
  documented architecture deviation.

Other open owner decisions are listed in `SPEC.md` section 13, including currency and approval
limits, retention jurisdiction, real ERP/data scope, model provider, agent ownership, and product
name/trademark review. External LLM calls are not enabled by default; the language port uses a fake
model and deterministic fallback in the reference build.

## Repository guide

| Path | Contents |
|---|---|
| `src/tawam/` | Contracts, stores, ingestion, projections, KPIs, BDI, runtime, simulation, governance, API |
| `web/` | Browser UI, native ES modules, styles, locale strings |
| `catalog.yaml` | Normative offices, events, goals, plans, KPIs, actions, permissions |
| `migrations/` | SQLite and PostgreSQL schemas |
| `tests/` | Unit, replay, simulation, security, end-to-end, integration, browser checks |
| `harness/` | Feature status and evidence registry |
| `SPEC.md` | Original master specification and acceptance plan |
| `docs/research/` | Later candidate specification and research source material |
| `docs/` | Architecture, runbook, delivery evidence, ADRs, GitHub release checklist |

## GitHub and contribution

This repository includes CI, CodeQL, Dependabot, issue templates, pull-request guidance, and a
release workflow. Follow [the GitHub release checklist](docs/GITHUB_RELEASE_CHECKLIST.md) before
publishing a public repository or creating a release. Read [CONTRIBUTING.md](CONTRIBUTING.md) and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) before opening a pull request.

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party components retain
their own licences; run `python scripts/scan.py` and review upstream notices before each release.

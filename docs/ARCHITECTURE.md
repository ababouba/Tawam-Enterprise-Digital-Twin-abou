# Architecture Overview

SPDX-License-Identifier: Apache-2.0

## 1. System shape

Tawam is a modular monolith. One Python process serves the FastAPI API and browser application;
SQLite is the self-contained local store and PostgreSQL is an optional second backend. The
catalogue is the single normative description of offices, event types, goals, plans, KPIs,
actions, roles, and permissions.

This choice is deliberate for a reference implementation: it keeps transactional boundaries
visible and testable without introducing a distributed system before a deployment needs one.
It is not a claim that one process is the final scaling topology for every plant.

## 2. Runtime flow

1. **Source adapters** provide synthetic events, mapped CSV imports, or read-only ERPNext data.
2. **Ingestion** validates event types and required fields against `catalog.yaml`, deduplicates by
   source/event identity, and quarantines changed duplicates and invalid input.
3. **Event store** appends accepted events with occurrence and recording timestamps. The event
   history is append-only; SQLite triggers and PostgreSQL triggers/privileges enforce different
   backend-specific boundaries.
4. **Projections** rebuild object state, operation histories, beliefs, and source-readiness views
   from event history. Missing, stale, conflicted, and future information is not converted to a
   healthy default.
5. **KPI engine** computes catalogue-defined metrics from projected state and records evidence
   provenance and an explicit insufficient-data result when required inputs are absent.
6. **Simulation** runs discrete-event what-if scenarios using SimPy. Replications, model version,
   seed, input provenance, uncertainty intervals, and credibility verdicts are kept distinct from
   observed facts.
7. **BDI agents** reason over beliefs, goals, plans, and intentions. The agent cycle can create a
   proposal; it does not directly authorize an external effect.
8. **Governance** checks action policy, autonomy level, actor role, segregation of duties,
   proposal digest, and current preconditions. Human approval or refusal is recorded.
9. **Outbox/executor** owns the dispatch boundary. Idempotency keys prevent duplicate local
   execution. An unknown external outcome must be reconciled before any retry; the reference
   executor is not a production integration connector.
10. **Audit and feedback** record decisions, actions, conflicts, model credibility, and operational
    checks so the next cycle can be reviewed.

## 3. Main modules

| Module | Responsibility | Important boundary |
|---|---|---|
| `contracts.py` | Typed events, beliefs, proposals, decisions, canonical JSON | Stable schemas; changes need compatibility tests |
| `catalog.py`, `catalog.yaml` | Catalogue loading and validation | One source of truth for offices and policies |
| `store/` | SQLite and PostgreSQL implementations | Same store contract; backend security differs |
| `ingest/` | CSV, event validation, readiness, ERPNext adapter | External content is data, never instructions |
| `projections/` | Rebuildable state and beliefs | Rebuild from event history; do not treat a cursor as proof of completeness |
| `kpi/` | Operational and financial indicators | Missing evidence yields insufficient/unknown, not fabricated zero |
| `bdi/`, `runtime/` | Belief–Desire–Intention cycle and coordination | Reasoning is not authorization |
| `policy.py`, `governance/` | Permission, autonomy, audit, kill switch | Policy must be rechecked at decision time |
| `sim/` | SimPy scenarios and credibility | Synthetic accuracy is not real-world validation |
| `executor/` | Idempotent local outbox dispatch | No direct PLC/SCADA/MES actuator is included |
| `language/` | Optional structured language-model port and deterministic fallback | No tool authority; model output cannot provide trusted numbers or permissions |
| `api/` | FastAPI endpoints, SSE, app state | Demo personas are not enterprise identity |
| `web/` | Browser ES modules, styles, locales | Native modules; no React build is present |

## 4. Data and temporal model

Events retain both event time (`occurred_at`) and knowledge/recording time (`recorded_at`). This
allows the twin to distinguish when something happened from when the system learned it. Duplicate
source/event identities are idempotent; a changed duplicate is a conflict, not an overwrite.

Projections are derived views and can be rebuilt. A projection is only as trustworthy as its
input horizon and source freshness. An event with an unknown, future, stale, or conflicted value
must not silently become a positive operational belief.

The SQLite database is appropriate for local single-host evaluation. Its file permissions and
triggers are not equivalent to PostgreSQL database roles and are not a boundary against a process
that can edit the database file or schema. PostgreSQL uses a least-privilege application role and
append-only table protections; test parity must be exercised against a real PostgreSQL service.

## 5. Agent and approval model

Every office has a catalogue entry and a corresponding BDI agent. A belief has a value, source,
knowledge time, TTL, and confidence. Goals activate plans under explicit preconditions. Agents
can suggest an action but cannot approve themselves or bypass the policy layer.

The intended governed path is:

```text
BDI intention
    → proposal + evidence + proposal digest
    → policy and role checks
    → human approval / rejection
    → revalidation of the reviewed digest and preconditions
    → idempotent outbox
    → guarded executor
    → audit and reconciliation
```

The approval digest binds the action parameters and evidence presented to the reviewer. If the
proposal changes, a stale decision must not authorize the changed content. An outbox record in an
`unknown` state is not evidence of success or failure; an external target must be queried before
retrying.

Autonomy levels and lifecycle stages are governance concepts, not permission to operate physical
machinery. A kill switch in the application does not replace independent safety interlocks or a
PLC safety system.

## 6. Simulation and model credibility

The simulation is a decision-support model, not an emulator of a specific plant. It uses seeded
replications and reports distributions and uncertainty rather than a single deterministic
prediction. Parameter estimates must carry provenance. Verification asks whether the code runs
as designed; validation asks whether the model is accurate enough for a specific decision.

A model that fails its credibility gate should be withdrawn from advice until reviewed evidence
supports restoration. A synthetic experiment cannot establish predictive performance on real
factory data. A pilot must use a defined historical period, a later holdout period, a naive
baseline, domain review, and owner-approved error tolerances.

## 7. API and UI

FastAPI exposes the browser application, JSON endpoints, OpenAPI documentation, and SSE updates.
The browser client uses native JavaScript ES modules, CSS, and HTML from `web/`. It supports English,
Arabic with RTL layout, and Simplified Chinese. It does not use a React runtime in this release;
that deviation from the original specification is tracked as partial acceptance item F-202.

## 8. Trust boundaries and non-goals

- Bundled personas are signed demonstration identities, not OIDC, SSO, MFA, or verified employee
  accounts. F-201 remains partial.
- The ERPNext adapter is read-only. Do not assume write support or add credentials to fixtures.
- No direct connection to PLC, SCADA, MES, safety systems, payment systems, or equipment is shipped.
- Synthetic seed values, thresholds, costs, and forecasts are illustrative placeholders.
- The language port has no action tools or authority. Model output is treated as untrusted text and
  is constrained by structured validation and deterministic fallbacks.
- A production deployment requires a separately designed authentication model, data classification
  and retention policy, secrets manager, TLS, monitoring, independent security assessment, backup
  and restore process, model calibration, and an owner-approved integration boundary.

## 9. Scaling path

Keep the modular monolith until measured load, availability, isolation, or organizational
boundaries justify extraction. Candidate processes are ingestion/projection workers, agent
orchestration, simulation workers, and an execution/reconciliation worker. Extracting them requires
explicit event contracts, retry semantics, idempotency, observability, and a deployment rollback
plan; it is not a prerequisite for the current synthetic evaluation.

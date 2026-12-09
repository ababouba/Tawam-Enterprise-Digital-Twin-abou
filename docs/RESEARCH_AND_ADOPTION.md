# Research Review and Adoption Decisions

SPDX-License-Identifier: Apache-2.0

## Purpose

The supplied source set contained several distinct implementations and a later 898-line candidate
master specification. They are not identical versions of one application. This note records what
was selected for the runnable application, what was adapted, and what remains a proposal. The full
candidate document is retained at
[`research/CANDIDATE_3_MASTER_ADDENDUM.md`](research/CANDIDATE_3_MASTER_ADDENDUM.md); it is source
material, not a statement that every item in it has shipped.

## Selected application base

The runnable Python workspace was selected as the release base because it already contained the
integrated FastAPI server, SQLite/PostgreSQL stores, catalogue-driven offices, projections, BDI
runtime, SimPy scenario engine, policy and approval paths, audit/outbox, browser UI, runbook, and
behavioural tests. The later P0 foundation archive explicitly states that it is not a usable
application or authorization service. It is treated as a research branch and source of design
ideas, not copied wholesale over the runnable system.

## Adopted and implemented in this release

| Concern | Adoption | Evidence location | Boundary |
|---|---|---|---|
| Event-sourced state | Append-only events and rebuildable projections | `src/tawam/store/`, `src/tawam/projections/` | Projections are derived, not independent truth |
| Temporal correctness | Occurrence and recording time, stale/future/unknown handling | `src/tawam/contracts.py`, `src/tawam/projections/` | Source timestamps still require trusted adapters |
| BDI agent model | Catalogue-driven beliefs, goals, plans, intentions | `src/tawam/bdi/`, `src/tawam/runtime/` | Agents propose; they do not authorize themselves |
| Workflow orchestration | LangGraph for approval interruption/orchestration | `src/tawam/runtime/` | It is not an autonomous LLM swarm |
| What-if simulation | SimPy replications, paired comparison, intervals | `src/tawam/sim/` | Synthetic validation is not empirical factory validation |
| Evidence-aware KPIs | Provenance and insufficient-data states | `src/tawam/kpi/`, `src/tawam/ingest/readiness.py` | Owner thresholds and data quality still need site validation |
| Governance | Policy, demo roles, approval digest, audit, outbox, kill switch | `src/tawam/policy.py`, `src/tawam/governance/`, `src/tawam/executor/` | Kill switch is not a safety instrumented system |
| Operational drills | Backup/restore comparisons, retention report, load checks | `src/tawam/ops/`, `docs/RUNBOOK.md` | Needs a site-specific backup and retention policy |
| Integration example | ERPNext read-only adapter and reconciliation | `src/tawam/ingest/erpnext.py` | No ERP write path is provided |
| UI | Native ES-module interface, EN/AR/ZH, RTL | `web/` | React requested in the original spec was not adopted; F-202 partial |

## Deliberately deferred or not adopted

| Proposal | Decision | Reason / required gate |
|---|---|---|
| OIDC/SSO/MFA | Deferred; F-201 partial | A real identity provider, session lifecycle, tenant model, threat model, and security review are required |
| React/TypeScript UI | Not adopted in this version; F-202 partial | The current UI is dependency-free native ES modules. Either implement React or obtain explicit owner approval to revise the specification |
| Direct ERP/MES/SCADA/PLC writes | Out of scope | Requires target-system idempotency, reconciliation, credentials, operational safety case, rollback, and independent review |
| Real factory calibration | Not yet possible from supplied synthetic sources | Requires a defined product/process, trusted historical data, later holdout period, domain owner, and acceptance thresholds |
| Autonomous multi-agent swarm | Not adopted | Coordination is deterministic and policy-governed; unbounded agent-to-agent action would weaken auditability and cost control |
| External LLM provider | Optional port only; no provider is enabled by default | Owner must select hosting, privacy terms, budgets, model evaluation, and redaction policy |
| Candidate-3 experimental branches | Retained as research | Several are isolated prototypes with separate persistence contracts and explicit P0 limitations; they must pass integration and migration review before promotion |
| Process mining / proprietary simulation | Not added | Licence, data rights, value, and validation need separate evaluation |

## Candidate-3 themes to preserve during future integration

The later specification provides useful constraints for future work. They should remain design gates:

1. Facts, estimates, projections, and claims must remain separate.
2. Missing, stale, conflicted, future, or untrusted observations must be `UNKNOWN`, not a healthy zero.
3. Projections should be rebuildable from the event log; a stored high-water mark must not silently skip late events.
4. Approval must bind to the exact proposal digest displayed to a human.
5. Unknown external dispatch outcomes must be reconciled before retry.
6. Simulation credibility must be based on later-period validation, not only self-consistency or synthetic repeatability.
7. Model, agent, and data-source lifecycle need owner-visible evidence, suspension, and rollback.
8. Backup/restore must compare restored data and audit integrity; a backup file existing is not proof of recoverability.

## Promotion rule for research code

Do not copy a standalone prototype into `src/tawam/` merely because it runs in isolation. Before
promotion, it must have: a single canonical data contract; migration and rollback design; explicit
trust boundary; unit, replay, failure-mode, and integration tests; observability; documentation;
licence review; and a named owner. Its feature must then be added to `SPEC.md` and `harness/features.json`
with evidence that runs in CI.

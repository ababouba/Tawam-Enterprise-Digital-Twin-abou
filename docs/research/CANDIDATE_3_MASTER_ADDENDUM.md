# Tawam — Enterprise Digital Twin with Governed BDI Agents
## Master specification (v0.1, 2026-12-05) · SPDX-License-Identifier: Apache-2.0

## 0. How to use this document
Five files: `AGENTS.md` (rules and start here), `SPEC.md` (this), `catalog.yaml` (offices, goals,
permissions; normative), `core_reference.py` (tested reference code; normative behaviour),
`ui-reference.html` (visual and interaction reference).
Precedence on conflict: core_reference.py and catalog.yaml > SQL in section 5 > the rest of this
text > ui-reference.html. Report conflicts; never resolve them silently.
All numeric thresholds, KPI demo values, amounts and TTLs are illustrative placeholders.

## 1. Product
**Problem.** In a small or medium manufacturer each office sees its own slice. A machine fault
becomes a late order and then late cash, and nobody sees the chain in time.
**Product.** A twin that mirrors the whole company from its events, shows the chain of effects,
simulates choices before they are made, and lets one agent per office prepare actions that
humans approve.
**Users.** General manager, office managers, twin office (Intelligent Resources), auditor.
**Goals.** (1) One trustworthy, time-stamped state. (2) Early warning with its cause chain.
(3) What-if with honest uncertainty. (4) Governed proposals with full traceability.
**Not goals (v1).** Replacing the ERP; controlling machines or safety systems; autonomous
payments, contracts or HR decisions; judging individual employees; multi-company SaaS.
**Success (owner sets the numbers before the pilot).** Warning lead time before disruption;
share of proposals accepted; false alarms per week; forecast error on a later period; time from
signal to decision; zero actions executed without authority.

## 2. Principles
1. A twin is a specific system's model, updated by its data, predictive, informing decisions,
   with a way back: here the way back goes through a human and its effect is measured.
2. Fit for a decision, not maximal fidelity. Each question has its own validation threshold.
3. Facts, estimates and projections are never mixed.
4. Deterministic core, probabilistic edge: code owns state, numbers and permission.
5. Reasoning is not authorization, and authorization is not verification.
6. Breadth in the skeleton, depth along the spine: every office exists on day one; depth
   arrives in waves.
7. Autonomy is earned per agent with evidence and can be withdrawn at once.

## 3. Enterprise scope
Order-to-cash is the spine: commercial → planning → purchasing → warehouse → manufacturing → quality → transport → finance.

| Office (id) | Zone | Wave | Origin | Sub-units | Mission |
|---|---|---|---|---|---|
| General Management (CEO) (`executive`) | Leadership | 1 | user | CEO office; Executive committee; Internal communication | One view of the company; surface conflicts and trade-offs to a human decision maker. |
| Strategy (`strategy`) | Leadership | 3 | user | Strategic objectives; Market intelligence; Investment studies; Performance review | Link yearly objectives to operating indicators and test long-range scenarios. |
| Governance (`governance`) | Leadership | 1 | user | Policies and authority; Segregation of duties; Internal audit; Risk management | Policies, authority, segregation of duties, audit and conflict detection. |
| Intelligent Resources (Twin Office) (`intelligent_resources`) | Leadership | 1 | user | Agent registry; Model validation; Data stewardship; AI operations; Twin incidents | Manage agents and models like staff: register, trial, certify, monitor, suspend. |
| Marketing, Sales and Customers (`commercial`) | Value chain | 1 | user | Marketing; Sales; CRM; Customer service and complaints; After-sales | Realistic demand, delivery promises that can be kept, and followed-up customers. |
| Production Planning and Engineering Data (`planning`) | Value chain | 1 | proposed | Demand planning; Master production schedule; Material requirements (MRP); Bills of material and routings | The bridge between sales, workshop and stock: schedules that can be executed. |
| Purchasing (`purchasing`) | Value chain | 1 | user | Supplier management; Sourcing and quotations; Purchase orders; Import and customs | Supply on time and watch supplier risk. |
| Warehouse (`warehouse`) | Value chain | 1 | user | Receiving; Storage; Picking and issuing; Stock counting; Dispatch staging | Accurate stock that prevents stoppages without freezing cash. |
| Manufacturing Workshop (`manufacturing`) | Value chain | 1 | user | Work centres and lines; Shift supervision; Tooling; Work-in-progress control | Live view of work centres, work in progress and bottlenecks. |
| Quality (`quality`) | Value chain | 2 | proposed | Incoming inspection; In-process control; Final inspection; Non-conformity and CAPA | Detect quality drift early and trace it to machine, material and supplier. |
| Transport and Logistics (`transport`) | Value chain | 2 | user | Fleet; Route planning; Shipping and delivery; External carriers | On-time delivery and better use of vehicles. |
| Accounting and Finance (`finance`) | Value chain | 1 | user | General accounting; Cost accounting; Treasury and cash; Tax; Budgeting and control | Protect cash and show the financial effect of every operating scenario. |
| Maintenance (`maintenance`) | Enablement | 1 | user | Preventive maintenance; Condition monitoring; Corrective maintenance; Spare parts; Utilities maintenance | Protect machine availability at the lowest cost and disruption. |
| Human Resources (`hr`) | Enablement | 2 | user | Workforce planning; Recruitment; Training and skills; Payroll interface; Employee relations | Cover skills and shifts at group level; never monitor individuals. |
| Legal Affairs (`legal`) | Enablement | 3 | user | Contracts; Compliance; Disputes and claims; Corporate secretariat | Track contracts, dates and obligations. Drafts only; never signs or rules. |
| Health, Safety and Environment (`hse`) | Enablement | 2 | proposed | Occupational safety; Occupational health; Environment and waste; Emergency preparedness | Alert and follow up only. No agent overrides a safety system. |
| Information Systems (`it`) | Enablement | 2 | proposed | Systems and infrastructure; Integrations and data; Cybersecurity; User support | Keep systems, integrations and data feeds secure and fresh. |
| Support Services and Facilities (`support`) | Enablement | 3 | user | Security and guarding; Office services; Facilities and buildings; Utilities and energy; Cleaning and hygiene; Reception and visitors | Keep the site running: security, offices, buildings, energy, cleaning. |

Generic per office, driven only by `catalog.yaml`: a page, KPIs, events, one BDI agent, goals, plans.
Adding an office = adding catalogue data plus projectors; no new screen code.

## 4. Architecture
```text
Sources (synthetic | CSV | ERP read-only | sensors)
   -> [1] Ingestion: validate, dedupe, dead-letter
   -> [2] Event store (append-only, bitemporal, object-centric)
   -> [3] Projections -> object state -> KPIs and beliefs
   -> [4] Models and simulation (versioned, validated)
   -> [5] Agents (BDI per office)  <-> language port (optional, no authority)
   -> [6] Policy and approval (LangGraph interrupt, humans)
   -> [7] Outbox -> Executor (only writer outside the twin)
   -> [8] Feedback: result vs projection, drift, agent scorecards
API (FastAPI, SSE) <-> Web UI (React)         Audit and telemetry cross every layer
```
Style: modular monolith. Processes: `api`, `worker` (ingest, project, deliberate, execute),
`sim-worker`. One PostgreSQL. Docker Compose for development and first deployment.

### Repository layout
```text
tawam/  AGENTS.md SPEC.md catalog.yaml LICENSE NOTICE pyproject.toml compose.yaml
  src/tawam/{contracts.py, core/, ingest/, projections/, kpi/, bdi/, policy.py,
             runtime/, sim/, language/, office/ (agent registry), audit/, api/}
  migrations/   web/   tests/{unit,replay,sim,security,e2e}/   evals/
  harness/{features.json, progress.md}   docs/ (generated and added later)
```

### Owner-directed MVP database change

The owner requested SQLite instead of PostgreSQL to simplify the first local MVP. SQLite is
the target for the synthetic, single-host MVP; the original PostgreSQL SQL and experimental
implementation remain available for later use and comparison, but are not the MVP runtime.
SQLite has no PostgreSQL-style database roles. Its file permissions and append-only triggers
are not equivalent to PostgreSQL least-privilege roles and do not protect against a file owner
or process allowed to alter the database schema. PostgreSQL migration scripts must not be run
against SQLite. Only a subset of the twin schema has been ported so far; no production or
multi-user security is implied. The original feature descriptions are retained for audit;
features are not marked as passing for SQLite until their relevant functionality is tested.

### Technology
| Concern | Choice | Licence | Verified 2026-12-05 |
|---|---|---|---|
| Language | Python 3.12+ | PSF | — |
| Agent runtime | langgraph >=1.2.25,<2 | MIT | yes (installed, tested) |
| Contracts | pydantic 2 | MIT | yes |
| API | FastAPI + uvicorn | MIT / BSD-3 | yes (metadata) |
| DB | SQLite for local MVP; PostgreSQL 16 preserved as optional | Public domain / PostgreSQL | SQLite 3.46.1 tested locally |
| DB driver | Python sqlite3 for MVP; asyncpg optional for PostgreSQL | PSF / Apache-2.0 | yes (metadata) |
| Migrations | SQLite versioned DDL for MVP; Alembic (SQLAlchemy) optional for PostgreSQL | PSF / MIT | SQLite baseline tested |
| Checkpointer | SQLite (MIT) in dev; PostgreSQL one: see section 13, Q6 | MIT (needs psycopg, LGPL-3.0) | yes |
| Simulation | SimPy 4 | MIT | yes |
| Tests / lint | pytest, hypothesis, ruff | MIT / MPL-2.0 (dev only) / MIT | yes |
| Web | React, TypeScript, Vite, React Flow, Apache ECharts, TanStack Query | MIT / Apache-2.0 | NO: verify before adding |
| Auth | Any OIDC provider | — | choose with owner |

## 5. Data: the twin core

### Data flow
source -> adapter -> validate -> append event -> projectors -> object_state -> beliefs -> agents

### Event rules
- Envelope: `Event` in core_reference.py. Storage: `twin.event` + `twin.event_object`.
- Type is `department.object.verb`; every type is listed under `emits` in catalog.yaml.
- Dedupe on (source, event_id). Same key, same payload_hash: ignore. Same key, different
  hash: reject, store in a dead-letter table, raise `governance.conflict.detected`.
- Corrections are new events that reference the corrected one. Nothing is updated or deleted.
- `occurred_at` orders the business; `recorded_at` answers "what did we know at T".
  Backtests and replays MUST filter on recorded_at <= T to avoid leakage.
- Where duration matters, require `start` and `complete`. With completion only, the simulator
  must mark processing time as NOT ESTIMABLE rather than guess.
- Consumers read by `seq` with a cursor. Identity values can commit out of order: the ingester
  is a single writer (advisory lock) so that cursor reads never skip rows.

### Projections
- Pure functions `apply(state, event) -> state`; no clock, no I/O, no randomness.
- Each has a name and version. Changing logic bumps the version and rebuilds from seq 0.
- Test: rebuilding twice gives byte-identical canonical JSON.
- A late event (older occurred_at) must give the same state as in-order arrival.
- Beliefs are derived from object_state per subject ("machine:M-03") with a TTL per belief
  name, declared next to the projector. No TTL, no belief.

### KPIs
Computed by code, one function per KPI id in catalog.yaml. Each result carries
value, unit, window, as_of, inputs count, and `insufficient_data` instead of a fake zero.

### Sources (adapters), in build order
1. `synthetic`: seeded generator of a fictional discrete manufacturer (3 product families,
   6 work centres, ~20 machines, suppliers, customers, one year of history, fault injection).
   Same seed => same events. All demos and CI use it.
2. `csv`: mapping file + validation report (rows accepted, rejected, why).
3. `erpnext`: REST + webhooks, READ ONLY. Talk over HTTP only; copy no ERPNext code into
   this repository. Nightly reconciliation compares counts and totals and reports drift.
4. `sensor` (later): machine readings; keep raw series outside the event table and emit
   events only for aggregates and threshold crossings.

### Data readiness report (gate L0)
Per source: completeness of required fields, share of operations with both start and complete,
clock skew, duplicate rate, unresolved identities, coverage period. A human accepts it per
decision question; the system does not invent the acceptance threshold.

### Synthetic company (build first; every demo, test and CI run uses it)
Fictional discrete manufacturer. 3 product families; 6 work centres (cutting, forming,
machining = bottleneck containing M-03, assembly and welding, finishing, packing); about 20
machines; about 40 items with a two-level BOM; 12 suppliers; 30 customers; about 15 orders a
day; 12 months of history; two shifts. Seeded and deterministic. Fault injection switches:
bearing degradation on M-03, late supplier, demand spike, duplicate and late events, stale
sensor, hostile text in a supplier message. All names obviously fictional.

### Schema (normative, PostgreSQL 16)
```sql
-- NORMATIVE schema (PostgreSQL 16). The twin schema is the system of record of the TWIN;
-- the ERP stays the system of record of the BUSINESS.
CREATE SCHEMA twin;

CREATE FUNCTION twin.append_only() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;

CREATE TABLE twin.event (
  seq            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source         text NOT NULL,
  event_id       text NOT NULL,
  type           text NOT NULL CHECK (type ~ '^[a-z_]+\.[a-z_]+\.[a-z_]+$'),
  lifecycle      text NOT NULL DEFAULT 'instant'
                 CHECK (lifecycle IN ('instant','start','complete','suspend','resume')),
  occurred_at    timestamptz NOT NULL,
  recorded_at    timestamptz NOT NULL DEFAULT now(),
  actor_ref      text,
  data           jsonb NOT NULL DEFAULT '{}',
  schema_version int  NOT NULL DEFAULT 1,
  payload_hash   text NOT NULL,
  UNIQUE (source, event_id)
);
CREATE TABLE twin.event_object (
  event_seq   bigint NOT NULL REFERENCES twin.event(seq),
  object_type text NOT NULL,
  object_id   text NOT NULL,
  role        text NOT NULL DEFAULT '',
  PRIMARY KEY (event_seq, object_type, object_id, role)
);
CREATE INDEX event_object_by_object ON twin.event_object (object_type, object_id, event_seq);
CREATE INDEX event_by_type ON twin.event (type, occurred_at);
CREATE TRIGGER event_ro BEFORE UPDATE OR DELETE ON twin.event
  FOR EACH ROW EXECUTE FUNCTION twin.append_only();

CREATE TABLE twin.projection_cursor (name text PRIMARY KEY, version int NOT NULL, last_seq bigint NOT NULL DEFAULT 0);
CREATE TABLE twin.object_state (
  object_type text, object_id text, state jsonb NOT NULL,
  as_of timestamptz NOT NULL, last_seq bigint NOT NULL,
  PRIMARY KEY (object_type, object_id)
);
CREATE TABLE twin.belief (
  agent_id text, subject text, name text, value jsonb NOT NULL,
  as_of timestamptz NOT NULL, ttl_seconds int NOT NULL CHECK (ttl_seconds > 0),
  source text NOT NULL, confidence real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  PRIMARY KEY (agent_id, subject, name)
);
CREATE TABLE twin.intention (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id text NOT NULL, subject text NOT NULL, goal_id text NOT NULL, plan_id text NOT NULL,
  state text NOT NULL CHECK (state IN ('adopted','active','awaiting_approval','waiting_event',
        'suspended','achieved','failed','dropped')),
  step int NOT NULL DEFAULT 0, version int NOT NULL DEFAULT 1,
  catalogue_hash text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_live_intention ON twin.intention (goal_id, subject)
  WHERE state NOT IN ('achieved','failed','dropped');
CREATE TABLE twin.proposal (
  id text PRIMARY KEY, intention_id uuid NOT NULL REFERENCES twin.intention(id),
  action text NOT NULL, params jsonb NOT NULL, amount numeric(18,2) NOT NULL DEFAULT 0,
  reason jsonb NOT NULL, preconditions jsonb NOT NULL, outcome text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE twin.approval (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  proposal_id text NOT NULL UNIQUE REFERENCES twin.proposal(id),
  approver_role text NOT NULL, user_id text NOT NULL, approve boolean NOT NULL,
  comment text, decided_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE twin.outbox (
  idempotency_key text PRIMARY KEY REFERENCES twin.proposal(id),
  action text NOT NULL, params jsonb NOT NULL,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed','unknown')),
  attempts int NOT NULL DEFAULT 0, external_ref text
);
CREATE TABLE twin.sim_run (
  run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  scenario jsonb NOT NULL, model_version text NOT NULL, as_of_seq bigint NOT NULL,
  seed bigint NOT NULL, replications int NOT NULL CHECK (replications > 0),
  results jsonb, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE twin.agent_registry (
  agent_id text, version text,
  level text NOT NULL CHECK (level IN ('A0','A1','A2','A3','A4')),
  stage text NOT NULL CHECK (stage IN ('registered','shadow','probation','certified','suspended','retired')),
  owner_user text NOT NULL, daily_token_budget int NOT NULL DEFAULT 0,
  PRIMARY KEY (agent_id, version)
);
CREATE TABLE twin.audit (
  seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(), actor text NOT NULL, action text NOT NULL,
  object_ref text NOT NULL, detail jsonb NOT NULL DEFAULT '{}',
  prev_hash text NOT NULL, hash text NOT NULL UNIQUE
);
CREATE TRIGGER audit_ro BEFORE UPDATE OR DELETE ON twin.audit
  FOR EACH ROW EXECUTE FUNCTION twin.append_only();
CREATE TABLE twin.dead_letter (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  received_at timestamptz NOT NULL DEFAULT now(), source text, raw jsonb NOT NULL, reason text NOT NULL
);
CREATE TABLE twin.agent_message (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), sender text NOT NULL, recipient text NOT NULL,
  performative text NOT NULL CHECK (performative IN ('inform','request','accept','refuse')),
  subject text NOT NULL, content jsonb NOT NULL, ref uuid, expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE twin.claim (
  intention_id uuid NOT NULL REFERENCES twin.intention(id), resource text NOT NULL,
  starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
  amount numeric NOT NULL DEFAULT 1, PRIMARY KEY (intention_id, resource, starts_at)
);
CREATE TABLE twin.user_role (user_id text, role text, PRIMARY KEY (user_id, role));
CREATE TABLE twin.control (key text PRIMARY KEY, value jsonb NOT NULL);  -- global kill switch etc.
```

## 6. Agents: BDI on LangGraph

### Principle
Many agents in structure, one writer in effect, an LLM only where language is the problem.
A BDI cycle costs no tokens. Having 18 departmental agents is therefore cheap; 18 LLMs
debating each other is not, and is forbidden.

### Concepts (reference: core_reference.py, section 2)
- Belief: typed, sourced, time-stamped, expiring fact about one subject. Revision keeps the
  newest observation. Messages from other agents are claims: store with source = sender;
  they never overwrite a projected fact.
- Desire (goal): `maintain` or `achieve`, priority 0-100, `when`, `satisfied_when`.
- Plan: goal, context conditions, ordered steps, preference.
- Intention: committed plan instance. States and legal moves are the TRANSITIONS table.
- Commitment: succeed only when `satisfied_when` holds in fresh beliefs ("the steps ran" is
  not success). `achieve` intentions drop when the motive disappears. Unknown changes nothing.

### Cycle (triggered by new events or a timer; never a busy loop)
perceive -> revise beliefs -> reconsider intentions -> generate options -> filter
-> select by (goal priority, plan preference, id) -> adopt -> run ONE step -> persist.

### To be added to the reference engine
- Persistence of beliefs/intentions in twin.* tables with optimistic `version`.
- Step cursor, timeouts per waiting state, retry policy (transient errors only, capped,
  jitter added BEFORE the cap), plan failure -> next applicable plan -> else FAILED + alert.
- No-applicable-plan is recorded as a "capability gap" for the twin office.
- After SATISFIED/FAILED, a cool-down per (goal, subject) to stop oscillation.
- An intention that is `failed` may not be re-adopted with the same plan on the same beliefs.

### LangGraph mapping (reference: core_reference.py section 4, tested with langgraph 1.2.25)
- The deliberation cycle is a short, stateless graph run per agent.
- Each proposal runs in its own thread: thread_id = proposal id. Approval = `interrupt()`;
  resume with `Command(resume=...)`.
- Checkpoints are execution state. The system of record is the twin.* tables.
- Production checkpointer: PostgreSQL (see section 13, Q6).
- Rules: node re-runs on resume, so keep pre-interrupt code free of side effects; keep
  interrupt call order stable; validate the approver, route back on invalid input.
- Re-check preconditions after approval, immediately before execution.
- External writes go through twin.outbox. On timeout set status `unknown` and reconcile
  with the external system before any retry.
- The API layer must authenticate the approver and take role and user from the session,
  never from the request body. The graph check is a second line, not the first.

### Coordination
- No free-form agent chat. Agents communicate by (a) events and (b) typed messages:
  {id, from, to, performative: inform|request|accept|refuse, subject, content, ref, ttl}.
- Intentions that need a scarce thing declare claims: (resource, from, to, amount).
- Conflict = two live claims that cannot both hold. Detection is code. Resolution order:
  safety > legal obligation > written policy > otherwise escalate: the executive agent
  builds a trade-off brief (each option simulated) and a human chooses.
- Test scenario "bearing": maintenance wants a 4h window, sales/planning protect an order.

### Language port (the only door to an LLM)
`interpret(text, schema)`, `draft(template, facts)`, `explain(decision_trace)`,
`suggest_scenarios(question, allowed_parameters)`.
- Output validated against a schema; invalid twice => deterministic fallback template.
- Numbers are placeholders like {run:ID.metric}; code renders them. Reject output that
  contains digits in free text fields, except identifiers present in the input facts.
- Input redaction by data class; per-agent daily token budget; provider is configurable;
  a local model option; a `FakeLanguageModel` for tests.
- Text that came from outside is passed in a data field and the call has no tools.

### Rollout
Wave 1: maintenance, warehouse, purchasing, planning, manufacturing, commercial, finance,
executive, governance, intelligent_resources. Waves 2-3: the rest. Every new agent starts
in shadow (level A1).

### Plan switching inside a commitment
When a plan's steps are done but `satisfied_when` does not hold, the intention goes to
`waiting_event` with a timeout. On new beliefs it may return to `active` with the next
applicable plan (same intention, new plan_id, recorded in history). Timeout or no applicable
plan -> `failed` + alert. The reference engine does not implement this yet (feature F-302).

### End-to-end scenario "bearing" (the wave-1 acceptance story)
1. Aggregated sensor events raise `vibration_mm_s` on machine M-03; belief updated, TTL 300 s.
2. `maintenance.protect_availability` activates. Spare on hand 0, on order 0 -> plan
   `maintenance.order_spare` is adopted.
3. Step `purchasing.requisition.create`: amount computed from ERP price; policy returns
   approval by purchasing manager (finance manager above the escalation limit).
4. Maintenance informs planning. Simulation estimates late probability per order routed via M-03.
5. Commercial goal activates for orders above 0.5 -> draft customer notice -> sales manager
   approval with irreversible confirmation.
6. Maintenance claims a 4 h window; planning claims the same machine-hours. Conflict detected
   by code -> executive agent builds a brief with both options simulated -> a human chooses.
7. On approval: revalidate preconditions -> outbox -> executor -> external reference ->
   intention `waiting_event`.
8. Spare received -> same intention switches to `maintenance.request_window` -> production
   manager approves -> work done -> vibration <= 4.5 -> `achieved`.
9. Twin records projected vs actual and updates agent scorecards.
Run it with variations: approval rejected; stock arrives while waiting (stale proposal);
sensor goes silent (UNKNOWN, no new action); approver offline (expiry, escalation).

## 7. Simulation and validation

### Model (versioned, built from data, parameters stored with provenance)
Entities: sales orders -> operations on work centres. Resources: machines (with failures and
repair times), operators by skill and shift, materials (BOM, lead times, reorder rules),
quality gate (scrap/rework), vehicles, invoicing and payment delays (cash view).
Parameters: arrivals by hour/day, routing probabilities, duration distributions per
(operation, resource group), calendars, queue discipline, batching, setup times.

### Runs
- Input: ScenarioSpec {as_of_seq, horizon, interventions[], replications, seed}.
  Interventions are a closed, bounded list (demand_pct, supplier_delay_days, extra_shift,
  machine_down_hours, reorder_point, payment_terms_days...). No free code.
- Short-term questions start from the CURRENT state (open orders, queues, stock, machine
  condition). Long-run studies discard a warm-up.
- Compare scenarios with common random numbers. Report mean, quantiles and a confidence
  interval; stop when the interval is narrow enough for the stated decision, or flag
  `inconclusive`.
- Same spec + same model version + same seed => same result (tested).

### Verification (is the code right?)
Unit tests on a single-server queue against the analytic M/M/1 result; Little's law
L = λW within tolerance in steady state; conservation (orders in = out + in progress).

### Validation (is it right enough for this decision?)
1. Calibrate on period A, test on later period B, using only data recorded by then.
2. Compare cycle-time distribution (Wasserstein distance), throughput, WIP over time,
   on-time share.
3. Must beat a naive baseline ("next week equals last week").
4. Thresholds are written in the credibility record BEFORE results are seen.
5. "What-if" claims remain unproven until a controlled real change confirms them.
Credibility record per model: intended use, assumptions, data periods, metrics, thresholds,
limits, owner, revalidation date, stop criteria. A model that fails is disabled for advice:
the UI shows "not validated" instead of numbers.

### Optional process discovery
r4pm / rust4pm (MIT or Apache-2.0) behind an interface; its API is still changing, so pin
the version. Never pm4py (AGPL).

## 8. Governance, Intelligent Resources, security, privacy

### Autonomy (one scale everywhere)
A0 observe, A1 recommend, A2 prepare a draft, A3 execute after approval,
A4 execute alone, reversible actions only.
effective = min(action max_level, agent certified level, tenant ceiling).
`forbidden` actions are never executed by software, whatever the approval.

### Approvals
- Approver role comes from policy; escalation by amount. The requester cannot approve.
- Approvals expire (default 48h, configurable) -> intention SUSPENDED + escalation.
- An approval covers exactly one proposal hash. Any change needs a new approval.
- Amount used for escalation is computed by code from the ERP data, never supplied by an LLM.
- Guard against splitting: sum same action + supplier over a rolling window.

### Intelligent Resources: the agent lifecycle
registered -> shadow (A1) -> probation (A2) -> certified (A3/A4) -> suspended -> retired.
suspended -> shadow only after review. Any stage -> retired.
- Definition (code + catalogue hash + prompts + model) is versioned. A new version restarts
  at shadow. Definition, instance and run are separate records.
- Promotion needs: evaluation suite passed, shadow period completed, proposal acceptance and
  false-alarm numbers reviewed, a named human owner, a signature. Thresholds set by owner.
- Scorecard: proposals, accepted %, false alarms, missed incidents, time to decision,
  token cost per accepted proposal, incidents.
- Kill switch: per agent and global. Takes effect before the next step and before executor
  calls. Tested in CI.

### Audit
Hash chain in twin.audit: hash = H(prev_hash + canonical(record)). Verification job.
Application DB role: INSERT/SELECT only on event and audit; no UPDATE, DELETE or TRUNCATE
(row triggers do not stop TRUNCATE).

### Security
- Authentication (OIDC) and role-based access per department; deny by default; no
  authentication-off mode outside the synthetic demo, which refuses real connectors.
- Threats to test: prompt injection through ticket/supplier text; approval forging; replayed
  resume; tool misuse; poisoned or out-of-range sensor data; cross-department data leakage;
  secrets in logs or prompts; runaway loops (step, time, token limits).
- Secrets from environment or a vault, never in the repository.

### Privacy and people
- HR data is aggregated by team/skill/shift. No individual performance ranking.
- Pseudonym map stored separately with restricted access; retention periods per data class.
- Before real personal data: lawful basis, impact assessment where required, and
  information to employees. The applicable country law must be named by the owner.

## 9. API

### API (FastAPI, /api/v1, OpenAPI published)
| Method and path | Purpose |
|---|---|
| GET /overview?as_of= | Command centre: KPIs, exceptions, pending decisions |
| GET /departments, /departments/{id} | Map and department cockpit |
| GET /objects/{type}/{id} and /timeline | Object state and its events |
| POST /scenarios, GET /runs/{id} | Start a simulation (202), read results |
| GET /proposals?status=pending | Decision inbox |
| POST /proposals/{id}/decision | {approve, comment, proposal_hash}; identity from session |
| GET /agents, /agents/{id}/mind | Registry; beliefs, desires, intentions |
| POST /agents/{id}/suspend | Kill switch (role: twin_office_manager) |
| GET /audit | Filterable, exportable |
| GET /stream (SSE) | Live changes |
Errors use RFC 9457 problem details. Writes take an Idempotency-Key header.

Decision request: `{"approve": true, "comment": "...", "proposal_hash": "sha256:..."}`.
Scenario request: `{"as_of_seq": 1200, "horizon_days": 14, "replications": 200, "seed": 42,
"interventions": [{"type": "machine_down_hours", "target": "machine:M-03", "value": 4}]}`.

## 10. Web UI
Reference: `ui-reference.html` (open it in a browser). Rebuild it in React; do not ship the file.
Visual language: an editorial "technical dossier" — white or black fields, exact type, 1px
rules, large measured numbers, one inverted "chapter" panel for the thing that matters. It is
inspired by a style reference supplied by the owner; use no third party's name, logo, imagery
or proprietary fonts. Layout is deliberately familiar enterprise software: top bar, grouped
sidebar listing every office, content, command palette.

### Tokens
| Token | Light | Dark |
|---|---|---|
| canvas | #ffffff | #0c0c0c |
| ink | #0c0c0c | #ffffff |
| gray (secondary text) | #6d6d6d | #a3a3a3 |
| rule | #cecece | #2f2f2f |
| soft (hover) | #f5f5f5 | #171717 |
| chapter | #000000 | #000000 |
| warn (signal only) | #8a5a00 | #f0c05a |
| crit (signal only) | #b3261e | #ff8a80 |

The style reference forbids colourful status. Deliberate exception: warn and crit exist,
only for abnormal states, always with a shape (▲ ■) and a word. An operations screen
without them is unsafe.
- Type: display Space Grotesk 400 (uppercase for Latin only); text Inter 400/500; Arabic IBM
  Plex Sans Arabic; Chinese Noto Sans SC. Self-host; confirm licences (expected SIL OFL).
  Scale: 13 nav, 14 control, 15 body, 17 lead, 22 section, 28 chapter, 52 statistic,
  34–68 page title.
- Spacing on a 4px base: 8, 12, 16, 20, 24, 32, 40, 48. Radius: button 24, panel 12, input 0,
  tag 999. No shadows, no gradients. Motion <= 250ms, off with reduced motion.

### Components
Header (64px, translucent) · Sidebar · PageHeading (eyebrow, title, lead) · SpecRail (label and
large value, ruled rows) · ChapterPanel · PillButton (primary) · TextAction (secondary) ·
UnderlineField · Tag · StatusFlag · MapCell · DecisionBlock · DataTable · Tabs ·
CommandPalette (Ctrl/Cmd+K) · TrendChart with limit and projection cone · BDIColumns.

### Screens
command center · enterprise map · decision inbox · scenario lab · agents · governance and
audit · settings (language, theme, role in demo, data sources) · one office page template with
tabs overview / agent mind / goals and plans / data, used by all offices.
Add in production: sign-in, breadcrumbs, object timeline, run detail, readiness report, approval
history. The reference shows rules 3 and 6 below only partly; the product must meet them fully.

### Rules
1. Order: what is happening → why it matters → what is projected → what to do.
2. Overview first, then office → object → evidence; every claim links to its evidence.
3. Every number shows source and as_of; stale and missing are visible states, never zero.
4. Measured, estimated, projected look different; projections show intervals.
5. Every proposal shows beliefs, goal, plan, evidence run, cost, reversibility, approver.
6. States for every view: loading, empty, error, stale, forbidden, model not validated.
7. Irreversible actions need a confirmation naming the exact effect.

### Languages: English (default and fallback), Arabic (RTL), Simplified Chinese
- All text via message keys with ICU plurals; catalogue labels come from `catalog.yaml`.
- `dir` and `lang` on the root; CSS logical properties only; ids and numbers isolated LTR.
- No letter-spacing or uppercase transforms for Arabic and Chinese.
- Latin digits by default (setting); dates and numbers via `Intl`; time zone shown.
- CI fails on a missing key in any language. A native speaker reviews ar and zh before release
  (current strings were machine-written and not reviewed).

### Acceptance
Cause of the critical alert reachable within 3 interactions; all screens pass in 3 languages and
2 themes at 390px and 1366px without horizontal page scroll; axe finds no serious violation;
keyboard-only approval works; wrong role gets a disabled control AND a 403 from the API.

## 11. Testing and quality
| Layer | What is proven | Tool |
|---|---|---|
| Unit | KPIs, policy matrix, belief revision | pytest |
| Property | any event order gives the same projection; no illegal transition | hypothesis |
| Replay | rebuild from zero is byte-identical | pytest |
| Database | append-only, dedupe, one live intention per goal and subject | real PostgreSQL |
| Simulation | M/M/1 analytic result, Little's law, conservation, seed repeatability | pytest |
| Workflow | pause, resume, duplicate resume, stale, restart, kill switch | pytest |
| Security | forged role, self-approval, injected text, cross-office access | pytest |
| Language | schema validity, no invented numbers, fallback, redaction | evals/ |
| UI | screens, languages, themes, roles, accessibility | Playwright + axe |
| End to end | scenario "bearing" and its four variations | all |
CI: lint, types, tests, licence scan (fail on GPL/AGPL; list LGPL/MPL), secret scan.
No network and no API key. Definition of done: acceptance test written first and passing,
nothing weakened, catalogue and spec updated, licences recorded.

## 12. Delivery plan
Turn the tables into `harness/features.json` (`id, phase, description, acceptance, passes:false`).
One feature at a time. A phase ends at its gate, signed by a human.

### P0 Foundation
| ID | Feature | Accept when |
|---|---|---|
| F-001 | Repo layout; split core_reference.py into modules and tests | the 14 reference tests pass in new places |
| F-002 | LICENSE (full Apache-2.0 text), NOTICE, pyproject, compose.yaml (PostgreSQL) | fresh clone installs and starts |
| F-003 | CI with lint, tests, licence and secret scans | a planted GPL dependency fails CI |
| F-004 | features.json and progress.md | schema-checked in CI |
Gate: fresh clone to green in one documented command sequence.

### P1 Twin core
| ID | Feature | Accept when |
|---|---|---|
| F-101 | Migrations for section 5 schema, least-privilege role | app role cannot update, delete or truncate event/audit |
| F-102 | Event ingestion with dedupe and dead-letter | duplicate ignored; changed duplicate dead-lettered |
| F-103 | Synthetic company generator | same seed gives identical events |
| F-104 | Projectors and beliefs with TTL | shuffled and late events give identical state |
| F-105 | KPI engine for every catalogue KPI | missing data returns insufficient_data |
| F-106 | Data readiness report | reports completeness, start/complete share, duplicates, lag |
Gate L0: owner accepts the readiness report for the first decision questions.

### P2 API and UI shell
| ID | Feature | Accept when |
|---|---|---|
| F-201 | FastAPI with OIDC, roles, problem details, OpenAPI | unauthorised request gets 401/403 |
| F-202 | React shell: tokens, themes, 3 languages, RTL, palette | section 10 acceptance for shell |
| F-203 | Command center and enterprise map on live data | stale feed is shown as stale |
| F-204 | Generic office page for all offices | all offices render from catalog.yaml only |
| F-205 | SSE live updates | state change visible without reload |
Gate L1 (shadow): replayed state matches the source totals.

### P3 Agent runtime
| ID | Feature | Accept when |
|---|---|---|
| F-301 | Persist beliefs and intentions with optimistic version | restart keeps commitments; concurrent run adopts once |
| F-302 | Step cursor, timeouts, retries, plan switching | scenario step 8 passes |
| F-303 | Scheduler: deliberate on events and timers, cool-down | no oscillation on a noisy signal |
| F-304 | Messages, claims, conflict detection | overlapping claims raise one conflict |
| F-305 | Kill switch per agent and global | no step or execution after suspension |
| F-306 | Agent mind view and capability gaps | beliefs, desires, intentions match the database |

### P4 Governed actions
| ID | Feature | Accept when |
|---|---|---|
| F-401 | Proposal service with computed amounts and proposal hash | altered proposal invalidates approval |
| F-402 | Approval API: identity from session, expiry, escalation | forged role and self-approval rejected |
| F-403 | Outbox and simulated executor, reconciliation of unknown | crash between send and record causes no duplicate |
| F-404 | Audit hash chain and verification job | tampered row is detected |
| F-405 | Decision inbox, governance screens, split-purchase guard | UI and API enforce the same rules |

### P5 Simulation
| ID | Feature | Accept when |
|---|---|---|
| F-501 | SimPy model of order-to-cash with failures and calendars | verification tests of section 7 pass |
| F-502 | Parameter estimation with provenance | reports not estimable without start events |
| F-503 | Scenario API, replications, common random numbers | same spec, model and seed give same result |
| F-504 | Calibration, later-period validation, credibility record | failing model is disabled for advice |
| F-505 | Scenario lab on the engine | every figure links to a run id |
Gate L2: owner-set thresholds met on a later period and naive baseline beaten.

### P6 Wave-1 agents
| ID | Feature | Accept when |
|---|---|---|
| F-601 | maintenance, warehouse, purchasing | steps 1–3 and 7–8 of "bearing" |
| F-602 | planning, manufacturing, commercial | steps 4–5 |
| F-603 | finance cash view and agent | purchase changes projected cash |
| F-604 | executive, governance conflict brief | step 6 with two simulated options |
| F-605 | All four variations of "bearing" | pass in CI |

### P7 Language port
| ID | Feature | Accept when |
|---|---|---|
| F-701 | Port, fake model, configurable provider, budgets | full suite passes with no key |
| F-702 | Number placeholders and output validation | an invented number is rejected |
| F-703 | Redaction by data class; injection tests | hostile supplier text changes no action |
| F-704 | Explanations and questions in en, ar, zh | grounded only in the decision trace |

### P8 Intelligent Resources
| ID | Feature | Accept when |
|---|---|---|
| F-801 | Registry: definition, instance, run, versions | new version restarts in shadow |
| F-802 | Evaluation suite, scorecards, promotion with signature | no promotion without evidence |
Gate L3: shadow period reviewed, security tests pass, kill switch drilled.

### P9–P11
| ID | Feature | Accept when |
|---|---|---|
| F-901 | CSV import with mapping and report | rejected rows explained |
| F-902 | ERP read-only adapter (ERPNext first) and reconciliation | drift reported; adapter has no write scope |
| F-1001 | Waves 2–3: projectors and agents for remaining offices | each has events, KPI, goal test |
| F-1101 | Backup and restore, load test, runbook, pseudonym retention | restore drill succeeds |
Autonomy A4 (gate L4) is outside this delivery.

## 13. Assumptions and open questions (owner must confirm; build proceeds on the default)
| Q | Question | Default |
|---|---|---|
| Q1 | Product made, process type, number of people and machines | synthetic discrete manufacturer |
| Q2 | Existing ERP or files; is there history with start and end times | synthetic only until answered |
| Q3 | Country (labour, tax, personal data law) | no real personal data until answered |
| Q4 | Base currency and approval limits | placeholders in catalog.yaml |
| Q5 | Language model: hosted, local or none | none (fake model) |
| Q6 | PostgreSQL checkpointer needs psycopg (LGPL-3.0). Accept as unmodified dependency? | SQLite checkpointer until accepted |
| Q7 | Offices marked "proposed": planning, quality, hse, it. Keep? | keep |
| Q8 | Who signs gates and who owns each agent | project owner |
| Q9 | Product name ("Tawam" is a working name; no trademark check done) | keep for now |

Risks: poor or missing data; model drift; people changing behaviour because they are measured;
false confidence from a polished screen; scope (18 offices); vendor dependence; privacy.

## Appendix A. Open-source survey and licences

Checked 2026-12-05. "Repo page" = read on the project's page; "registry" = package metadata.
A search is not proof that nothing better exists. Not legal advice.

### Candidate bases
| Project | What it is | Licence | How checked | Use here |
|---|---|---|---|---|
| frappe/erpnext | Python ERP: accounting, orders, manufacturing, assets, projects | GPL-3.0 | repo page | External source system over its API |
| apache/ofbiz-framework | Java ERP/CRM/manufacturing | Apache-2.0 | repo page | Not chosen (Java) |
| inventree/InvenTree | Python inventory with REST API | MIT | repo page | Optional source |
| paperclipai/paperclip | Node/React orchestration of agent teams: org chart, budgets, approvals | MIT | README | Ideas for the agent office; no dependency |
| alebgl77/ai-factory | Control plane for enterprise AI operations | MIT | repo page: 37 commits, 0 stars | Too young |
| mohammadali-2000/twinops-enterprise | TypeScript "twins" of engineering leads | none shown | repo page | Cannot reuse |
| spade_bdi 0.3.4 | Python BDI plugin | MIT, but requires agentspeak (GPL-3.0) | registry | Excluded |
| pm4py | Process mining | AGPL-3.0 | registry | Excluded |
| aarkue/rust4pm (r4pm) | Process mining, Rust with Python bindings | MIT or Apache-2.0 | repo page, registry | Optional, pin version |

### Dependencies
| Package | Version seen | Licence (registry) |
|---|---|---|
| Python sqlite3 / SQLite | Python 3.13.18 / SQLite 3.46.1 locally | PSF / SQLite public domain (sqlite.org/copyright.html); bundled/system build not independently audited |
| langgraph | 1.2.25 | MIT |
| langgraph-checkpoint-sqlite | 3.1.3 | MIT |
| langchain-core | 1.9.1 | MIT |
| pydantic | 2.14.4 | MIT |
| PyYAML | 6.0.4 | MIT |
| simpy | 4.1.2 | MIT |
| pytest (dev) | 9.2.0 | MIT |
| fastapi | 0.165.2 | MIT |
| uvicorn | 0.55.0 | BSD-3-Clause |
| asyncpg | 0.32.0 | Apache-2.0 |
| SQLAlchemy / alembic | 2.1.10 / 1.20.1 | MIT |
| httpx | 0.29.0 | BSD-3-Clause |
| ruff (dev) | 0.17.6 | MIT |
| hypothesis (dev) | 6.170.29 | MPL-2.0 |
| langgraph-checkpoint-postgres | 3.2.1 | MIT, requires psycopg + psycopg-pool |
| psycopg | 3.3.9 | LGPL-3.0-only |
| mesa (optional) | 3.5.4 | Apache-2.0 |

Owner-approved simulation dependency: the optional `sim` extra pins `simpy==4.1.2`.
On 2026-12-05, the PyPI 4.1.2 JSON metadata declared MIT, Python >=3.8 and no runtime
requirements; the downloaded wheel contained `LICENSE.rst` (MIT) and its SHA-256 matched
PyPI: `43071f84b6512c9b4fcb33ef057f240ccb1d1f3b263f9b4f9229d072e310b372`.
Sources: https://pypi.org/project/simpy/4.1.2/ and https://pypi.org/pypi/simpy/4.1.2/json.
Metadata and included licence inspection are not a complete code/security/legal audit. This
approval covers the dependency and synthetic preparation only, not a signed phase gate.

P1 migration additions, checked from installed distribution metadata: `greenlet` 3.5.6
(MIT AND PSF-2.0), `Mako` 1.4.3 (MIT), and `MarkupSafe` 3.0.4 (BSD-3-Clause).
SQLAlchemy 2.1 requires the `[asyncio]` extra to install greenlet. This is a metadata check,
not a full audit of bundled contents.

Not yet checked: UI libraries, fonts, transitive dependencies.
Check each (and its transitive dependencies) before adding it.

### P0 observed environment inventory (metadata only)

The following is the installed Python 3.13 reference/dev environment as observed during P0.
It is not a lockfile, a complete distribution audit, or legal advice. Transitive versions may
change on another platform or installation; F-003 must inspect the actual resolved set.
`setuptools` is the build backend, and `pip` is the installer. Licence expressions and
classifiers below are package metadata, not a guarantee that every bundled component has
the same terms. MPL obligations are present in transitive dependencies.

| Distribution | Version observed | Declared licence metadata |
|---|---|---|
| aiosqlite | 0.22.1 | License :: OSI Approved :: MIT License |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| charset-normalizer | 3.5.3 | MIT |
| distro | 1.9.0 | Apache License, Version 2.0 |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.18.0 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.18.0 | BSD-3-Clause |
| idna | 3.21 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| jsonpatch | 1.48 | BSD-3-Clause |
| jsonpointer | 3.12 | BSD-3-Clause |
| langchain-core | 1.9.1 | MIT |
| langchain-protocol | 0.0.22 | MIT |
| Python sqlite3 / SQLite | Python 3.13.18 / SQLite 3.46.1 locally | PSF / SQLite public domain (sqlite.org/copyright.html); bundled/system build not independently audited |
| langgraph | 1.2.25 | MIT |
| langgraph-checkpoint | 4.3.2 | MIT |
| langgraph-checkpoint-sqlite | 3.1.3 | MIT |
| langgraph-prebuilt | 1.1.3 | MIT |
| langgraph-sdk | 0.4.14 | MIT |
| langsmith | 0.16.8 | MIT |
| orjson | 3.13.0 | MPL-2.0 AND (Apache-2.0 OR MIT) |
| ormsgpack | 1.13.1 | Apache-2.0 OR MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pip | 26.2.2 | MIT |
| pluggy | 1.7.0 | MIT |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| Pygments | 2.21.0 | BSD-2-Clause |
| pytest | 9.2.0 | MIT |
| PyYAML | 6.0.4 | MIT |
| requests | 2.34.2 | Apache-2.0 |
| requests-toolbelt | 1.0.0 | Apache 2.0 |
| ruff | 0.17.6 | MIT |
| setuptools | 84.2.1 | MIT |
| sniffio | 1.3.1 | MIT OR Apache-2.0 |
| sqlite-vec | 0.1.9 | MIT License, Apache License, Version 2.0 |
| tenacity | 9.2.1 | Apache-2.0 |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| urllib3 | 2.8.0 | MIT |
| uuid_utils | 0.20.0 | BSD-3-Clause |
| websockets | 17.4 | BSD-3-Clause |
| xxhash | 4.1.0 | BSD-2-Clause |
| zstandard | 0.26.0 | BSD-3-Clause |

## Appendix B. Architecture decisions

| ADR | Decision | Rejected | Reason | Revisit when |
|---|---|---|---|---|
| 001 | Compose: own twin core + libraries; ERP is external | Fork an ERP or an agent platform | No fitting mature base found; ERPNext is GPL-3.0 | A mature permissive base appears |
| 002 | Own small BDI engine | spade_bdi; Jason (Java) | spade_bdi depends on GPL agentspeak; Python required | A permissive Python BDI engine matures |
| 003 | LangGraph for durable execution and human approval only | LLM-driven supervisor/swarm | Deterministic deliberation, testable, no token cost | — |
| 004 | PostgreSQL as event store and state | Kafka, graph database first | One system to operate in an SME | Measured throughput or query pain |
| 005 | Object-centric events | Single case id | One order touches items, machines, invoices | — |
| 006 | Modular monolith, one process + workers | Microservices | Small team, easier consistency | A module needs its own scaling |
| 007 | SimPy for simulation | Prosimos (licence unclear), AnyLogic (commercial) | MIT, full control | Prosimos licence confirmed |
| 008 | Python backend, React/TypeScript UI | Streamlit as the product UI | UI quality is a stated requirement | — |
| 009 | Single company per deployment | Multi-tenant | Simpler isolation | A SaaS goal is decided |
| 010 | Depth by waves along order-to-cash | All departments deep at once | Value and validation early | — |

| 011 | Keep catalogue I/O outside the deterministic BDI engine | Put reference loader in `bdi/engine.py` | Enforce the no-I/O core rule without changing reference behaviour | Packaging or catalogue contract changes |
| 012 | Reserve an empty `sim` extra until the simulation phase | Install an unused simulation engine during P0 | Avoid claiming unimplemented functionality or adding an unapproved dependency | Owner approval and F-501 |
| 013 | Compose database binds to loopback and requires an environment password | Public binding or a committed default password | Safer local-only development defaults | Deployment architecture approved |

| 014 | Screen installed Python licence metadata offline with a fail-closed allowlist; use a limited local secret-pattern gate | Assume package metadata and a regex scan are a complete legal or security audit | Detect known risks without adding an unapproved dependency; unknown metadata blocks | Owner approves dedicated scanning tools and CI execution is independently reviewed |

| 015 | Embed a build-time snapshot of the normative root catalogue as a package resource | Require a source checkout for every wheel install; maintain a second catalogue by hand | The root stays authoritative and built distributions can load their own identical catalogue | Catalogue packaging or deployment model changes |

| 016 | In installed packages, load the embedded catalogue and fail closed if absent; in a source checkout, load the root catalogue | Infer the installed catalogue from arbitrary parent directories | Prevent an unrelated file from silently changing catalogue permissions; explicit caller-supplied paths remain supported | Catalogue distribution contract changes |

| 017 | Apply the immutable SQL baseline through Alembic using SQLAlchemy asyncio and asyncpg | A psql-only unmanaged migration or psycopg | Version tracking and the specified driver, without a new LGPL checkpointer dependency | Schema evolution or owner approval of another migration driver |
| 018 | Owner requested implementation of remaining features before the P0 gate | Halt all feature work on unavailable Docker | Permit preparatory implementation while recording that P0 remains unsigned and no production release is authorized | P0 review and signed gate |

| 019 | Serialize trusted ingestion transactions with a PostgreSQL advisory transaction lock; hash normalized event data excluding recording time and object-reference order | Independent writers or database identity allocation alone | Duplicate replay and monotonic cursor visibility, provided every writer obeys the protocol | Before exposing an authenticated ingestion API or adding another database writer |

| 020 | Use an explicit seed and UTC start, a 365-day default, two daily shifts, 15 fictional orders per day, and synthetic fault switches in the demo generator | Use wall clock, real customers or real systems | Reproducible synthetic data without inventing business facts | Owner defines the real company and data readiness criteria |

| 021 | Rebuild the experimental vibration projection by occurred time with source/event-id tie-breaking, filtering both occurrence and recording against an explicit knowledge cutoff | Depend on insertion order or include future observations | Deterministic replay without look-ahead; equal-time arbitration is reproducible, not a claim of physical precedence | Domain owner defines correction and equal-time semantics |

| 022 | Treat incompatible equal-time beliefs as unknown until a newer observation arrives | Choose a winner by arrival order or source name | Avoid non-deterministic decisions and unverified source precedence | Owner establishes trustworthy source and correction rules |

| 023 | Reject repeated or incompatible manufacturing operation start/completion records until correction semantics are specified; a completion without start has unknown duration | Guess missing start/duration or silently select one of conflicting records | Preserve incomplete-source evidence and deterministic replay | Domain owner defines lifecycle, corrections and rework identity |

| 024 | Mark incompatible equal-time vibration observations conflicted and emit no belief; version the projector as 2 | Promote the deterministic tie-break winner as a fact | Avoid accidentally authorizing decisions from ambiguous evidence | Owner defines source authority and correction semantics |

| 025 | Publish the experimental vibration projection as a transactional full-rebuild snapshot, with a dedicated non-login role and an informational high-water mark | Treat the maximum sequence as a safe incremental resume cursor or use a repeatable-read snapshot taken before the cooperative lock | Account for late/future events and writers completing while the publisher waits | Establish enforced single-writer policy, object-reference immutability and reviewed incremental processing |

| 026 | Keep per-sender agent claims in separate in-memory belief bases and never promote them through fact lookup | Allow messages to revise the same fact store | Claims cannot overwrite projected facts or satisfy goals implicitly | Authenticate message senders and implement durable claim storage |

| 027 | Atomically replace a single owned projected-belief namespace from a validated in-memory snapshot; remove omitted/conflicted beliefs and reject older snapshots | Revise only changed facts or replace the entire agent | Avoid retaining a previously valid but now ambiguous fact without erasing intentions or unrelated beliefs | Authenticate snapshot provenance and persist fact ownership safely |

| 028 | Suspend machine vibration beliefs before asynchronous snapshot reads and restore only after valid, non-superseded refresh | Keep last valid fact when snapshot reads fail or are cancelled | Unavailable data stays UNKNOWN even before the TTL expires | Implement durable authenticated readers and multi-process coordination |

| 029 | Owner chose SQLite as the local synthetic MVP database and retained PostgreSQL as an optional reference backend | Continue requiring PostgreSQL and Docker for all local development | Reduce setup without asserting equivalent roles, scalability or production security | Multi-user concurrency, security requirements, or owner requests a later PostgreSQL deployment |

| 030 | Serialize local SQLite intake using `BEGIN IMMEDIATE` and a finite busy timeout; keep the input clock explicit | Concurrent uncoordinated writers or a PostgreSQL advisory lock | Atomic deduplication and dead-lettering with SQLite's one-writer model | Production concurrency, trusted server timestamps and authenticated ingestion |

| 031 | Store local vibration snapshots in an additive, transactional SQLite schema upgrade and rebuild fully under the one-writer lock | Copy PostgreSQL role/lock SQL or resume by a max-sequence watermark | Preserve synthetic events across upgrades and include late observations without inventing SQLite roles | Authenticated clocks, production security, scale and a reviewed incremental algorithm |

## Appendix C. Glossary
**Twin**: data-fed, predictive model of one real company that informs decisions. **Event**:
immutable fact. **Projection**: state computed from events. **Belief / desire / intention**:
what an agent holds true now / wants / has committed to. **Proposal**: requested action.
**Executor**: the only writer outside the twin. **Run**: one simulation experiment.
**Credibility record**: evidence of what a model may be used for. **Shadow**: agent observes and
recommends; nothing it says is executed. **Gate**: human-signed condition to continue.

| 032 | Offer a read-only, synthetic-only development dashboard using a fixed in-memory SQLite snapshot, local Python demo API and Vite proxy | Claim an authenticated production API or fabricate full office details | Provide a browser preview without real integration, external actions or misleading completeness | Before production API, authentication, real data or approved deployment |

The `web/package-lock.json` records 71 npm packages including optional platform packages.
At the time of the local check their declared licences were 68 MIT, one ISC, one
BSD-3-Clause and one Apache-2.0. Direct dependencies are React and React DOM 19.3.1 (MIT);
development uses Vite 7.3.8 (MIT), TypeScript 5.9.3 (Apache-2.0), `@types/react` 19.3.3
and `@types/react-dom` 19.3.0 (MIT). This is a metadata screen, not a legal audit of bundled
code; optional binaries, system components and Playwright/Chromium used only for local manual
smoke testing were not independently audited. Consult `web/package-lock.json` for versions
and `web/check_licenses.py` for the local fail-closed allowlist.

| 033 | Compute preliminary synthetic readiness from caller-supplied pre-deduplication raw envelopes with explicit receipt/knowledge times; report unknown identity resolution and no approval verdict | Estimate duplicates from the deduplicated event store, infer missing identities or impose a readiness threshold | Preserve evidence of replays and avoid inventing quality or gate acceptance | Source-specific business field requirements, trusted receipts, identity registry and owner-approved decision criteria |

| 034 | Render every synthetic office from catalogue definitions in a common read-only template; unknown KPI values and disconnected agent state remain explicit | Invent live office metrics or enable catalogue action names as buttons | Deliver a useful navigable office map without asserting unimplemented runtime or authorization | Authenticated data, complete KPI engine and persisted agent state |

| 035 | Display the preliminary readiness report in the synthetic read-only browser, including unknown identity resolution and no gate decision | Convert presence rates into an unsupported readiness verdict | Make the existing evidence accessible without treating synthetic measurements as production readiness | Trusted sources and source-specific acceptance criteria |

| 036 | Provide a pure preliminary formula layer for all currently catalogued KPI strings over explicitly supplied, complete, time- and window-matched aggregates | Evaluate catalogue text as code or substitute missing inputs with zero | Test mathematical formulas without pretending source data or aggregate completeness is verified | Source-specific extractors, owner-reviewed semantics, lineage and F-105 independent acceptance |

The experimental KPI formula layer interprets windows as half-open elapsed UTC intervals;
DSO's `days_in_period` is elapsed window seconds / 86400. Aggregate completeness, currency
consistency and timestamp-list selection are caller assertions, not independently verified.
See `docs/kpi-evidence.md`; F-105 remains false until the event-to-KPI data pipeline and
source-specific business semantics are implemented and accepted.

| 037 | Display catalogue KPI results in the synthetic demo; calculate only data-source lag from the known one-source generated stream, leaving other KPI values insufficient | Derive unavailable business aggregates from unrelated events | Show one traceable formula end-to-end without inventing values or presenting historical synthetic data as live | Verified event-to-KPI mappings, multi-source identity registry and trusted clocks |

| 038 | Chain SQLite audit records with a domain-separated SHA-256 over previous hash and canonical versioned record; provide a read-only verifier with optional caller-supplied external checkpoint | Trust append-only SQLite triggers to prevent privileged file tampering | Detect ordinary modification and allow independently anchored prefix verification in the single-host synthetic MVP | Production identity, externally protected checkpoints, full audit coverage, scheduled verification and independent security review |

| 039 | Estimate empirical synthetic operation durations by explicitly supplied operation class and work centre, and confirmation rates only under an explicit coverage assertion; retain event-pair provenance | Guess missing starts, operation types, coverage or a fitted distribution | Complete the local not-estimable-without-start acceptance without claiming simulation calibration | Verified data extraction, owner-defined operation taxonomy, other model parameters and P5 validation |

| 040 | Use an explicitly registered synthetic language provider with a thread-safe in-memory per-agent UTC-day ledger reserving the full token cap before every call | Connect a hosted model or trust provider-reported token usage to refund | Support offline fake-model tests without authorizing language output to mutate state | Owner-approved provider, trusted identity/clock, durable distributed budgets and output/privacy review |

| 041 | Validate language drafts structurally; reject Unicode numeric characters outside trusted fact placeholders or exact known identifiers; render facts in code; use localized fixed fallback after two invalid responses | Accept model-written digits or ask a model to verify itself | Meet the local invented-digit acceptance without giving prose decision authority | Semantic grounding, source-quality review and full language evaluation |

| 042 | Use an explicit deny-by-default classified-field wrapper for synthetic language calls; only allowlisted normal scalar fields pass, with confidential and restricted always redacted | Guess sensitivity from text or allow nested unclassified objects | Exercise redaction and hostile text isolation without changing catalogue permissions or exposing real data | Mandatory gateway enforcement, authenticated classification and independent privacy review |

| 043 | Capture pre-cycle evidence for deterministic BDI adoptions and render explanations/questions in three fixed-language templates from that trace only | Ask a language model to invent explanations or determine actions | Supply locally testable grounded language without model authority | Durable authenticated traces, blocked/no-adoption explanations, native-language review and UI integration |


| 044 | Guard synthetic scheduler cycles and each reference graph node with a shared process-local cooperative kill control; a suspension blocks new work and waits for in-flight callbacks to drain | Claim that an in-memory flag is a production emergency stop or silently interrupt an already-running action | Make the local no-new-step/no-new-execution acceptance testable without connecting real systems | Durable authenticated cross-process controls, executor enforcement, audit, supervised drain and independent safety review |

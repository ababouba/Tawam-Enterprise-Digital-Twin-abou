# ADR 0002 — Autonomy is computed by policy, not declared by the agent

- **Status:** accepted
- **Date:** 2026-12-05
- **Context:** An agent that can decide its own authority is not governed. The catalogue has to
  be the single place where "who may do what" lives, and a tenant has to be able to lower the
  ceiling for everyone at once.

## Decision

`effective_level = min(rule.max_level, agent_level, tenant_ceiling)`.

- `rule.max_level` comes from `catalog.yaml` and belongs to the action.
- `agent_level` comes from the agent registry and belongs to the agent's earned autonomy.
- `tenant_ceiling` belongs to the installation (default `A3`).

The agent's level can lower the outcome but never raise it. A `forbidden` action is refused
before any level is considered, and the permission matrix shows those rows to the user, because
"what nobody may ever do" is the most important thing on a governance screen.

Approval is a LangGraph graph with a real `interrupt()`: the same four checks (role, self-approval,
proposal hash, expiry) run whether the decision arrives through the in-process interrupt or the
HTTP API. Execution happens after a final revalidation of the proposal's preconditions against
the beliefs the twin holds *now*; a proposal whose guard no longer holds is recorded as `stale`
and nothing executes.

## Consequences

- Segregation of duties is a property of the data, not of the UI. The purchasing manager sees a
  payment proposal and is told, by the rule, that their role cannot decide it.
- A proposal carries the hash of exactly what was shown; the server refuses any other hash and
  marks the proposal `failed` instead of executing something different.
- Lowering the tenant ceiling immediately reduces what every agent can do, with no redeploy.

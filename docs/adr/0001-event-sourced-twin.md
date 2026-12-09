# ADR 0001 — The event log is the source of truth

- **Status:** accepted
- **Date:** 2026-12-05
- **Context:** Tawam has to answer "why does the twin believe this?" for every number a
  reviewer sees, and it has to do so after restarts, replays and model changes.

## Decision

Every fact enters the twin exactly once, as an immutable event with a bitemporal envelope:
`occurred_at` orders the business, `recorded_at` records what the twin knew and when. Object
state, KPIs, beliefs, proposals and the audit trail are *projections* of that log. Nothing
updates a row in place; a correction is a new event that references the corrected one.

The log is hash-chained: each record carries the hash of its payload and the running chain, so
`GET /api/audit` can prove that no historical record was rewritten. The browser shows the chain
head next to the event counter.

## Consequences

- Deleting every projection table and replaying the log reconstructs the twin exactly; this is
  covered by `tests/replay`.
- A projection is resumable: `projection_cursor` stores the last applied sequence, so a crash
  mid-replay costs one batch, not the whole history.
- Storage grows monotonically. Acceptable for a single site at this scale (18 k events for 90
  days); a retention policy would be a later decision, and it would be a *partition* policy, not
  a delete.
- Backtests must filter on `recorded_at <= T`, never on `occurred_at`, or they leak the future.

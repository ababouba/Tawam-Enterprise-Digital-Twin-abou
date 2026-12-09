# ADR 0006 — One behaviour, two databases

- **Status:** accepted
- **Date:** 2026-12-05
- **Context:** The demo runs on SQLite so it opens from a clean checkout, and a deployment runs
  on PostgreSQL because the twin's guarantees are enforced there by constraints, triggers and
  privileges. Two "works in the demo" defects reached the demo preview before this decision:
  the API refused to boot on PostgreSQL at all, and once it booted its audit chain failed to
  verify. Both were invisible to a SQLite-only test run.

## Decision

**The contract is the behaviour, not the dialect.** `tests/integration/test_store_contract.py`
parametrises every storage promise over both backends, and
`tests/integration/test_api_contract.py` boots the *whole application* on PostgreSQL and runs
a decision and a cycle through it. A difference between the demo and production is a defect.

**Values cross the boundary in one spelling.** Anything that is hashed is normalised before it
is hashed (`store.base.audit_body`): PostgreSQL stores `timestamptz` and returns
`2026-03-07T13:28:40.460475Z`, SQLite returns what was written, so the digest is computed over
the UTC ISO form both stores read back. `jsonb` columns always arrive as text and are decoded
exactly once — never conditionally, because a JSON *string* control value is indistinguishable
from an object that has not been decoded yet.

**Identifiers belong to the domain.** Intents are named by the planner (`finance-1`), not by
`gen_random_uuid()`; the column is `text` in both backends. A database-generated key the engine
never reads is a second identity waiting to disagree with the first.

## Consequences

- `migrations/postgres/003_intent_ids.sql` upgrades an existing database from `uuid` to `text`
  in place (dropping and restoring the two foreign keys), and is idempotent.
- Testing PostgreSQL requires a UTF-8 database: a `SQL_ASCII` cluster (the default on many
  minimal installs) rejects the Arabic and Chinese catalogue text with a driver-level
  `UnicodeEncodeError` that looks like an application bug. The CI service is created with
  `encoding: UTF8`.
- `build_state()` accepts a database URL as well as a path, so the same app object can be
  pointed at either backend; a test that names PostgreSQL really gets PostgreSQL.

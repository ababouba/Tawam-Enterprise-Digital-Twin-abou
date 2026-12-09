-- Tawam twin core schema, SQLite dialect.  SPDX-License-Identifier: Apache-2.0
-- The same logical model as migrations/postgres/001_core.sql, expressed in the dialect the
-- self-contained demo runs on. Behavioural differences are deliberate and documented in
-- src/tawam/store/sqlite.py:
--   * timestamptz -> TEXT in ISO-8601 UTC with a 'Z' suffix, so ordering is lexical;
--   * jsonb        -> TEXT containing canonical JSON;
--   * numeric      -> REAL, only for amounts that never need exact cents at scale;
--   * uuid         -> TEXT (random lowercase uuid4);
--   * append-only  -> triggers that RAISE(ABORT) on UPDATE and DELETE, plus a hard
--                     TRUNCATE guard implemented as an application-level check.

CREATE TABLE IF NOT EXISTS event (
  seq            INTEGER PRIMARY KEY AUTOINCREMENT,
  source         TEXT NOT NULL,
  event_id       TEXT NOT NULL,
  type           TEXT NOT NULL,
  lifecycle      TEXT NOT NULL DEFAULT 'instant'
                 CHECK (lifecycle IN ('instant','start','complete','suspend','resume')),
  occurred_at    TEXT NOT NULL,
  recorded_at    TEXT NOT NULL,
  actor_ref      TEXT,
  data           TEXT NOT NULL DEFAULT '{}',
  schema_version INTEGER NOT NULL DEFAULT 1,
  payload_hash   TEXT NOT NULL,
  UNIQUE (source, event_id)
);
CREATE INDEX IF NOT EXISTS event_by_type ON event (type, occurred_at);
CREATE INDEX IF NOT EXISTS event_by_recorded ON event (recorded_at, seq);

CREATE TABLE IF NOT EXISTS event_object (
  event_seq   INTEGER NOT NULL REFERENCES event(seq),
  object_type TEXT NOT NULL,
  object_id   TEXT NOT NULL,
  role        TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (event_seq, object_type, object_id, role)
);
CREATE INDEX IF NOT EXISTS event_object_by_object ON event_object (object_type, object_id, event_seq);

CREATE TRIGGER IF NOT EXISTS event_ro_update BEFORE UPDATE ON event
BEGIN SELECT RAISE(ABORT, 'event is append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_ro_delete BEFORE DELETE ON event
BEGIN SELECT RAISE(ABORT, 'event is append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_object_ro_update BEFORE UPDATE ON event_object
BEGIN SELECT RAISE(ABORT, 'event_object is append-only'); END;
CREATE TRIGGER IF NOT EXISTS event_object_ro_delete BEFORE DELETE ON event_object
BEGIN SELECT RAISE(ABORT, 'event_object is append-only'); END;

CREATE TABLE IF NOT EXISTS projection_cursor (
  name     TEXT PRIMARY KEY,
  version  INTEGER NOT NULL,
  last_seq INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS object_state (
  object_type TEXT,
  object_id   TEXT,
  state       TEXT NOT NULL,
  as_of       TEXT NOT NULL,
  last_seq    INTEGER NOT NULL,
  PRIMARY KEY (object_type, object_id)
);
CREATE INDEX IF NOT EXISTS object_state_by_type ON object_state (object_type);

CREATE TABLE IF NOT EXISTS belief (
  agent_id    TEXT,
  subject     TEXT,
  name        TEXT,
  value       TEXT NOT NULL,
  as_of       TEXT NOT NULL,
  ttl_seconds INTEGER NOT NULL CHECK (ttl_seconds > 0),
  source      TEXT NOT NULL,
  confidence  REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  PRIMARY KEY (agent_id, subject, name)
);

CREATE TABLE IF NOT EXISTS intention (
  id             TEXT PRIMARY KEY,
  agent_id       TEXT NOT NULL,
  subject        TEXT NOT NULL,
  goal_id        TEXT NOT NULL,
  plan_id        TEXT NOT NULL,
  state          TEXT NOT NULL CHECK (state IN ('adopted','active','awaiting_approval',
                   'waiting_event','suspended','achieved','failed','dropped')),
  step           INTEGER NOT NULL DEFAULT 0,
  version        INTEGER NOT NULL DEFAULT 1,
  catalogue_hash TEXT NOT NULL,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL,
  waiting_until  TEXT,
  proposal_id    TEXT,
  detail         TEXT NOT NULL DEFAULT '{}',
  history        TEXT NOT NULL DEFAULT '[]'
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_intention ON intention (goal_id, subject)
  WHERE state NOT IN ('achieved','failed','dropped');

CREATE TABLE IF NOT EXISTS proposal (
  id            TEXT PRIMARY KEY,
  intention_id  TEXT REFERENCES intention(id),
  agent_id      TEXT NOT NULL DEFAULT '',
  subject       TEXT NOT NULL DEFAULT '',
  action        TEXT NOT NULL,
  params        TEXT NOT NULL,
  amount        REAL NOT NULL DEFAULT 0,
  reason        TEXT NOT NULL,
  preconditions TEXT NOT NULL DEFAULT '[]',
  proposal_hash TEXT NOT NULL DEFAULT '',
  reversible    INTEGER NOT NULL DEFAULT 1,
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','recommended','draft','executed','rejected','expired','stale','failed')),
  outcome       TEXT,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  proposal_id   TEXT NOT NULL UNIQUE REFERENCES proposal(id),
  approver_role TEXT NOT NULL,
  user_id       TEXT NOT NULL,
  approve       INTEGER NOT NULL,
  comment       TEXT,
  proposal_hash TEXT NOT NULL DEFAULT '',
  decided_at    TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS approval_ro_update BEFORE UPDATE ON approval
BEGIN SELECT RAISE(ABORT, 'approval is append-only'); END;
CREATE TRIGGER IF NOT EXISTS approval_ro_delete BEFORE DELETE ON approval
BEGIN SELECT RAISE(ABORT, 'approval is append-only'); END;

CREATE TABLE IF NOT EXISTS outbox (
  idempotency_key TEXT PRIMARY KEY REFERENCES proposal(id) ON DELETE CASCADE,
  action          TEXT NOT NULL,
  params          TEXT NOT NULL,
  status          TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','sent','failed','unknown')),
  attempts        INTEGER NOT NULL DEFAULT 0,
  external_ref    TEXT,
  updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sim_run (
  run_id        TEXT PRIMARY KEY,
  scenario      TEXT NOT NULL,
  model_version TEXT NOT NULL,
  as_of_seq     INTEGER NOT NULL,
  seed          INTEGER NOT NULL,
  replications  INTEGER NOT NULL CHECK (replications > 0),
  results       TEXT,
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','running','ready','failed')),
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_registry (
  agent_id           TEXT,
  version            TEXT,
  level              TEXT NOT NULL CHECK (level IN ('A0','A1','A2','A3','A4')),
  stage              TEXT NOT NULL CHECK (stage IN ('registered','shadow','probation',
                       'certified','suspended','retired')),
  owner_user         TEXT NOT NULL,
  daily_token_budget INTEGER NOT NULL DEFAULT 0,
  catalogue_hash     TEXT NOT NULL DEFAULT '',
  definition         TEXT NOT NULL DEFAULT '{}',
  promoted_at        TEXT,
  promoted_by        TEXT,
  PRIMARY KEY (agent_id, version)
);
CREATE TABLE IF NOT EXISTS agent_state (
  agent_id   TEXT PRIMARY KEY,
  version    TEXT NOT NULL,
  suspended  INTEGER NOT NULL DEFAULT 0,
  reason     TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  at         TEXT NOT NULL,
  actor      TEXT NOT NULL,
  action     TEXT NOT NULL,
  object_ref TEXT NOT NULL,
  detail     TEXT NOT NULL DEFAULT '{}',
  prev_hash  TEXT NOT NULL,
  hash       TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS audit_ro_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_ro_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;

CREATE TABLE IF NOT EXISTS dead_letter (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  received_at TEXT NOT NULL,
  source      TEXT,
  raw         TEXT NOT NULL,
  reason      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_message (
  id           TEXT PRIMARY KEY,
  sender       TEXT NOT NULL,
  recipient    TEXT NOT NULL,
  performative TEXT NOT NULL CHECK (performative IN ('inform','request','accept','refuse')),
  subject      TEXT NOT NULL,
  content      TEXT NOT NULL,
  ref          TEXT,
  expires_at   TEXT NOT NULL,
  created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claim (
  intention_id TEXT NOT NULL REFERENCES intention(id),
  resource     TEXT NOT NULL,
  starts_at    TEXT NOT NULL,
  ends_at      TEXT NOT NULL,
  amount       REAL NOT NULL DEFAULT 1,
  PRIMARY KEY (intention_id, resource, starts_at)
);
CREATE INDEX IF NOT EXISTS claim_by_resource ON claim (resource, starts_at, ends_at);

CREATE TABLE IF NOT EXISTS user_role (
  user_id TEXT,
  role    TEXT,
  PRIMARY KEY (user_id, role)
);

CREATE TABLE IF NOT EXISTS control (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS capability_gap (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  at       TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  goal_id  TEXT NOT NULL,
  subject  TEXT NOT NULL,
  reason   TEXT NOT NULL,
  UNIQUE (agent_id, goal_id, subject, reason)
);

CREATE TABLE IF NOT EXISTS reservation (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  key        TEXT NOT NULL UNIQUE,
  kind       TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS readiness_report (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  at     TEXT NOT NULL,
  source TEXT NOT NULL,
  report TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schema_version (
  version    INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_version (version, applied_at) VALUES (1, strftime('%Y-%m-%dT%H:%M:%SZ','now'));

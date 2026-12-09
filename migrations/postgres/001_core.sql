-- Tawam twin core schema, PostgreSQL 16/17.  SPDX-License-Identifier: Apache-2.0
-- NORMATIVE source of truth for the twin. The ERP stays the system of record of the
-- BUSINESS; this schema is the system of record of the TWIN.
--
-- Anything appended here is never updated and never deleted. Row triggers enforce that;
-- the least-privilege application role (see 002_roles.sql) enforces it again at the
-- privilege level, because a trigger does not stop TRUNCATE.

CREATE SCHEMA IF NOT EXISTS twin;

CREATE OR REPLACE FUNCTION twin.append_only() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;

CREATE OR REPLACE FUNCTION twin.touch_version() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN NEW.version := OLD.version + 1; RETURN NEW; END $$;

-- ---------------------------------------------------------------- event store
CREATE TABLE IF NOT EXISTS twin.event (
  seq            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source         text NOT NULL,
  event_id       text NOT NULL,
  type           text NOT NULL CHECK (type ~ '^[a-z_]+\.[a-z_]+(?:\.[a-z_]+)+$'),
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

CREATE TABLE IF NOT EXISTS twin.event_object (
  event_seq   bigint NOT NULL REFERENCES twin.event(seq),
  object_type text NOT NULL,
  object_id   text NOT NULL,
  role        text NOT NULL DEFAULT '',
  PRIMARY KEY (event_seq, object_type, object_id, role)
);

CREATE INDEX IF NOT EXISTS event_object_by_object
  ON twin.event_object (object_type, object_id, event_seq);
CREATE INDEX IF NOT EXISTS event_by_type ON twin.event (type, occurred_at);
CREATE INDEX IF NOT EXISTS event_by_recorded ON twin.event (recorded_at, seq);
CREATE INDEX IF NOT EXISTS event_type_seq ON twin.event (type, seq);

DROP TRIGGER IF EXISTS event_ro ON twin.event;
CREATE TRIGGER event_ro BEFORE UPDATE OR DELETE ON twin.event
  FOR EACH ROW EXECUTE FUNCTION twin.append_only();
DROP TRIGGER IF EXISTS event_object_ro ON twin.event_object;
CREATE TRIGGER event_object_ro BEFORE UPDATE OR DELETE ON twin.event_object
  FOR EACH ROW EXECUTE FUNCTION twin.append_only();

-- ------------------------------------------------------------- projections
CREATE TABLE IF NOT EXISTS twin.projection_cursor (
  name     text PRIMARY KEY,
  version  int NOT NULL,
  last_seq bigint NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS twin.object_state (
  object_type text,
  object_id   text,
  state       jsonb NOT NULL,
  as_of       timestamptz NOT NULL,
  last_seq    bigint NOT NULL,
  PRIMARY KEY (object_type, object_id)
);
CREATE INDEX IF NOT EXISTS object_state_by_type ON twin.object_state (object_type);

-- beliefs, intentions, proposals, approvals
CREATE TABLE IF NOT EXISTS twin.belief (
  agent_id    text,
  subject     text,
  name        text,
  value       jsonb NOT NULL,
  as_of       timestamptz NOT NULL,
  ttl_seconds int NOT NULL CHECK (ttl_seconds > 0),
  source      text NOT NULL,
  confidence  real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  PRIMARY KEY (agent_id, subject, name)
);

-- intent ids are the agent's own readable handles ("finance-1"), not database-generated
-- uuids: they appear in proposals, audit records and the UI, and the BDI engine owns them.
-- text keeps them byte-identical to the SQLite backend, which is what replay compares.
CREATE TABLE IF NOT EXISTS twin.intention (
  id             text PRIMARY KEY,
  agent_id       text NOT NULL,
  subject        text NOT NULL,
  goal_id        text NOT NULL,
  plan_id        text NOT NULL,
  state          text NOT NULL CHECK (state IN ('adopted','active','awaiting_approval',
                   'waiting_event','suspended','achieved','failed','dropped')),
  step           int NOT NULL DEFAULT 0,
  version        int NOT NULL DEFAULT 1,
  catalogue_hash text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  waiting_until  timestamptz,
  proposal_id    text,
  detail         jsonb NOT NULL DEFAULT '{}',
  history        jsonb NOT NULL DEFAULT '[]'
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_intention ON twin.intention (goal_id, subject)
  WHERE state NOT IN ('achieved','failed','dropped');
CREATE INDEX IF NOT EXISTS intention_live ON twin.intention (state) WHERE state NOT IN
  ('achieved','failed','dropped');

CREATE TABLE IF NOT EXISTS twin.proposal (
  id            text PRIMARY KEY,
  intention_id  text REFERENCES twin.intention(id),
  agent_id      text NOT NULL DEFAULT '',
  subject       text NOT NULL DEFAULT '',
  action        text NOT NULL,
  params        jsonb NOT NULL,
  amount        numeric(18,2) NOT NULL DEFAULT 0,
  reason        jsonb NOT NULL,
  preconditions jsonb NOT NULL DEFAULT '[]',
  proposal_hash text NOT NULL DEFAULT '',
  reversible    boolean NOT NULL DEFAULT true,
  status        text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','recommended','draft','executed','rejected','expired','stale','failed')),
  outcome       text,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS proposal_pending ON twin.proposal (status, created_at);

CREATE TABLE IF NOT EXISTS twin.approval (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  proposal_id   text NOT NULL UNIQUE REFERENCES twin.proposal(id),
  approver_role text NOT NULL,
  user_id       text NOT NULL,
  approve       boolean NOT NULL,
  comment       text,
  proposal_hash text NOT NULL DEFAULT '',
  decided_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS twin.outbox (
  idempotency_key text PRIMARY KEY REFERENCES twin.proposal(id) ON DELETE CASCADE,
  action          text NOT NULL,
  params          jsonb NOT NULL,
  status          text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','sent','failed','unknown')),
  attempts        int NOT NULL DEFAULT 0,
  external_ref    text,
  updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS twin.sim_run (
  run_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  scenario      jsonb NOT NULL,
  model_version text NOT NULL,
  as_of_seq     bigint NOT NULL,
  seed          bigint NOT NULL,
  replications  int NOT NULL CHECK (replications > 0),
  results       jsonb,
  status        text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','running','ready','failed')),
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS twin.agent_registry (
  agent_id            text,
  version             text,
  level               text NOT NULL CHECK (level IN ('A0','A1','A2','A3','A4')),
  stage               text NOT NULL CHECK (stage IN ('registered','shadow','probation',
                        'certified','suspended','retired')),
  owner_user          text NOT NULL,
  daily_token_budget  int NOT NULL DEFAULT 0,
  catalogue_hash      text NOT NULL DEFAULT '',
  definition          jsonb NOT NULL DEFAULT '{}',
  promoted_at         timestamptz,
  promoted_by         text,
  PRIMARY KEY (agent_id, version)
);
CREATE TABLE IF NOT EXISTS twin.agent_state (
  agent_id   text PRIMARY KEY,
  version    text NOT NULL,
  suspended  boolean NOT NULL DEFAULT false,
  reason     text,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS twin.audit (
  seq        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at         timestamptz NOT NULL DEFAULT now(),
  actor      text NOT NULL,
  action     text NOT NULL,
  object_ref text NOT NULL,
  detail     jsonb NOT NULL DEFAULT '{}',
  prev_hash  text NOT NULL,
  hash       text NOT NULL UNIQUE
);
DROP TRIGGER IF EXISTS audit_ro ON twin.audit;
CREATE TRIGGER audit_ro BEFORE UPDATE OR DELETE ON twin.audit
  FOR EACH ROW EXECUTE FUNCTION twin.append_only();

CREATE TABLE IF NOT EXISTS twin.dead_letter (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  received_at timestamptz NOT NULL DEFAULT now(),
  source      text,
  raw         jsonb NOT NULL,
  reason      text NOT NULL
);

CREATE TABLE IF NOT EXISTS twin.agent_message (
  id          text PRIMARY KEY DEFAULT gen_random_uuid()::text,
  sender      text NOT NULL,
  recipient   text NOT NULL,
  performative text NOT NULL CHECK (performative IN ('inform','request','accept','refuse')),
  subject     text NOT NULL,
  content     jsonb NOT NULL,
  ref         text,
  expires_at  timestamptz NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS message_inbox ON twin.agent_message (recipient, created_at);

CREATE TABLE IF NOT EXISTS twin.claim (
  intention_id text NOT NULL REFERENCES twin.intention(id),
  resource     text NOT NULL,
  starts_at    timestamptz NOT NULL,
  ends_at      timestamptz NOT NULL CHECK (ends_at > starts_at),
  amount       numeric NOT NULL DEFAULT 1,
  PRIMARY KEY (intention_id, resource, starts_at)
);
CREATE INDEX IF NOT EXISTS claim_by_resource ON twin.claim (resource, starts_at, ends_at);

CREATE TABLE IF NOT EXISTS twin.user_role (
  user_id text,
  role    text,
  PRIMARY KEY (user_id, role)
);

CREATE TABLE IF NOT EXISTS twin.control (
  key   text PRIMARY KEY,
  value jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS twin.capability_gap (
  id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at      timestamptz NOT NULL DEFAULT now(),
  agent_id text NOT NULL,
  goal_id  text NOT NULL,
  subject  text NOT NULL,
  reason   text NOT NULL,
  UNIQUE (agent_id, goal_id, subject, reason)
);

CREATE TABLE IF NOT EXISTS twin.reservation (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  key          text NOT NULL UNIQUE,
  kind         text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS twin.readiness_report (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at          timestamptz NOT NULL DEFAULT now(),
  source      text NOT NULL,
  report      jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS twin.schema_version (
  version int PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO twin.schema_version (version) VALUES (1) ON CONFLICT DO NOTHING;

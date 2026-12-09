-- Intent and message identifiers are text, not uuid.  SPDX-License-Identifier: Apache-2.0
--
-- The BDI engine names its own commitments ("finance-1", "production-3"): the handle appears
-- in proposals, audit records, agent messages and the browser, and it is the commitment's
-- public identity. Storing it as uuid forced the engine to invent a database key it does not
-- use and broke the two backends apart: SQLite kept text, PostgreSQL rejected the insert with
-- "invalid input syntax for type uuid". 001_core.sql now creates these columns as text;
-- this script upgrades a database that was created before that change.
--
-- It is idempotent: on a fresh database every branch below is skipped.

DO $$
DECLARE
  kind text;
BEGIN
  SELECT data_type INTO kind
    FROM information_schema.columns
   WHERE table_schema = 'twin' AND table_name = 'intention' AND column_name = 'id';

  IF kind = 'uuid' THEN
    -- The foreign keys must go before the type changes, and come back afterwards.
    ALTER TABLE twin.claim     DROP CONSTRAINT IF EXISTS claim_intention_id_fkey;
    ALTER TABLE twin.proposal  DROP CONSTRAINT IF EXISTS proposal_intention_id_fkey;
    ALTER TABLE twin.proposal  DROP CONSTRAINT IF EXISTS proposal_intention_id_fkey1;
    ALTER TABLE twin.intention ALTER COLUMN id DROP DEFAULT;
    ALTER TABLE twin.intention ALTER COLUMN id TYPE text USING id::text;
    ALTER TABLE twin.proposal  ALTER COLUMN intention_id TYPE text USING intention_id::text;
    ALTER TABLE twin.claim     ALTER COLUMN intention_id TYPE text USING intention_id::text;
    ALTER TABLE twin.proposal
      ADD CONSTRAINT proposal_intention_id_fkey
      FOREIGN KEY (intention_id) REFERENCES twin.intention (id);
    ALTER TABLE twin.claim
      ADD CONSTRAINT claim_intention_id_fkey
      FOREIGN KEY (intention_id) REFERENCES twin.intention (id);
    RAISE NOTICE 'tawam: intention ids converted from uuid to text';
  END IF;
END $$;

DO $$
DECLARE
  kind text;
BEGIN
  SELECT data_type INTO kind
    FROM information_schema.columns
   WHERE table_schema = 'twin' AND table_name = 'agent_message' AND column_name = 'id';

  IF kind = 'uuid' THEN
    ALTER TABLE twin.agent_message ALTER COLUMN id DROP DEFAULT;
    ALTER TABLE twin.agent_message ALTER COLUMN id TYPE text USING id::text;
    ALTER TABLE twin.agent_message ALTER COLUMN ref TYPE text USING ref::text;
    ALTER TABLE twin.agent_message ALTER COLUMN id SET DEFAULT gen_random_uuid()::text;
    RAISE NOTICE 'tawam: agent_message ids converted from uuid to text';
  END IF;
END $$;

INSERT INTO twin.schema_version (version) VALUES (2) ON CONFLICT DO NOTHING;

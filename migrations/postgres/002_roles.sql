-- Least-privilege application role. SPDX-License-Identifier: Apache-2.0
--
-- The twin application must be able to append events and audit rows and to read them,
-- and must NOT be able to rewrite or erase history. Row triggers catch UPDATE and DELETE;
-- privileges catch TRUNCATE, which a row trigger cannot see.
--
-- Run as a superuser (or the schema owner). The role is created without a password;
-- Compose assigns a generated secret in the following init script. Non-Compose deployments
-- must provision a unique secret before allowing the application role to connect.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tawam_app') THEN
    CREATE ROLE tawam_app LOGIN;
  END IF;
END
$$;

-- GRANT cannot take an expression: run the generated statement for this database.
DO $$
BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO tawam_app', current_database());
END
$$;
GRANT USAGE ON SCHEMA twin TO tawam_app;

-- Reference data: read and maintain.
GRANT SELECT, INSERT, UPDATE, DELETE ON
  twin.projection_cursor, twin.object_state, twin.belief, twin.intention,
  twin.proposal, twin.approval, twin.outbox, twin.sim_run, twin.agent_registry,
  twin.agent_state, twin.agent_message, twin.claim, twin.control, twin.user_role
TO tawam_app;

-- Append-only tables: append and read, never rewrite.
GRANT SELECT, INSERT ON twin.event, twin.event_object, twin.audit, twin.dead_letter,
  twin.capability_gap, twin.readiness_report
TO tawam_app;

REVOKE UPDATE, DELETE, TRUNCATE ON twin.event, twin.event_object, twin.audit,
  twin.dead_letter FROM tawam_app;

GRANT USAGE ON ALL SEQUENCES IN SCHEMA twin TO tawam_app;

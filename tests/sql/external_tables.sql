-- Minimal versions of the tables this service reads/writes but does not own (03, 05), for tests only.
-- Column lists follow 03-database.md / 05-contact-policy.md; the live tables have more columns.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hq_dash_app') THEN CREATE ROLE hq_dash_app LOGIN; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS ops;
-- live: the dashboard role already uses ops.* (events, other flows' action functions)
GRANT USAGE ON SCHEMA ops TO hq_dash_app;

CREATE TABLE IF NOT EXISTS public.maint_clients (
  client_key text PRIMARY KEY, phone_e164 text, email text, status text NOT NULL DEFAULT 'active', last_sent_at timestamptz);
CREATE TABLE IF NOT EXISTS public.maint_sends (
  id bigserial PRIMARY KEY, client_key text NOT NULL, outcome text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS public.maint_purchases (
  id bigserial PRIMARY KEY, client_key text, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS public.ig_followup_state (
  contact_id text PRIMARY KEY, status text, followup_sent_at timestamptz, next_followup_at timestamptz);
CREATE TABLE IF NOT EXISTS public.ig_followup_sends (
  id bigserial PRIMARY KEY, contact_id text NOT NULL, channel text NOT NULL, address text NOT NULL,
  sent_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS public.email_reply_state (
  id bigserial PRIMARY KEY, lead_email text NOT NULL, status text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS ops.flows (
  flow_key text PRIMARY KEY, display_name text, description text, state_table text, live boolean NOT NULL DEFAULT false,
  sort_order int);
CREATE TABLE IF NOT EXISTS ops.events (
  id bigserial PRIMARY KEY, occurred_at timestamptz NOT NULL DEFAULT now(), flow_key text, workflow_id text,
  execution_id text, kind text, code text, severity text NOT NULL DEFAULT 'info', subject_type text, subject_id text,
  title text, body text, data jsonb NOT NULL DEFAULT '{}', needs_action boolean NOT NULL DEFAULT false,
  dedupe_key text UNIQUE, resolved_at timestamptz, resolved_by text, resolution_note text);
CREATE TABLE IF NOT EXISTS ops.trace (
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), flow_key text, step text, subject_id text, data jsonb);
-- live: the dashboard already reads the event log
GRANT SELECT ON ops.events, ops.flows TO hq_dash_app;

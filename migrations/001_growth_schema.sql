-- =====================================================================
-- 001_growth_schema.sql · hq-growth (salon rebooking) · v1.0 (build pack draft + builder extensions, see
--   docs/BUILD_NOTES.md 'Schema changes'; every addition is marked  -- [builder])
-- Database: hq_automations (PostgreSQL 16). Run as the superuser (n8n) in one transaction:
--   docker exec -i hqla_postgres psql -U n8n -d hq_automations -v ON_ERROR_STOP=1 < 001_growth_schema.sql
-- The ops agent sets the role password afterwards from a root-only file (never in this file):
--   ALTER ROLE hq_growth PASSWORD '<from /root/secrets/hq_growth_db_password>';
-- Additive only: nothing existing is changed except one row in ops.flows and grants.
-- =====================================================================
BEGIN;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hq_growth') THEN
    CREATE ROLE hq_growth LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 10;
  END IF;
END $$;
ALTER ROLE hq_growth SET statement_timeout = '60s';
ALTER ROLE hq_growth SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE hq_growth SET timezone = 'UTC';
GRANT CONNECT ON DATABASE hq_automations TO hq_growth;

CREATE SCHEMA IF NOT EXISTS growth AUTHORIZATION hq_growth;
SET ROLE hq_growth;

-- ---------- Acuity services (synced daily) ----------
CREATE TABLE IF NOT EXISTS growth.service_catalog (
  appt_type_id   bigint PRIMARY KEY,
  name           text NOT NULL,              -- Acuity name, as is (may contain typos, e.g. "Wig install Maintenace")
  display_name   text NOT NULL,              -- clean name used in messages (service_rules.yaml display_names, else name trimmed)
  category       text,
  price          numeric(10,2),
  duration_min   int,
  active         boolean NOT NULL,
  private        boolean NOT NULL,
  family         text,                       -- service_rules.yaml family, NULL = unmapped (never recommended)
  link           text NOT NULL,              -- https://HairQueenLA.as.me/?appointmentType=<id>
  description    text,                       -- Acuity description (facts the AI may use about the service)
  synced_at      timestamptz NOT NULL DEFAULT now()
);

-- ---------- featured-service relevance, copied from service_rules.yaml at every catalog sync (dashboard reads it) ----------
CREATE TABLE IF NOT EXISTS growth.family_audience (
  family            text PRIMARY KEY,
  label             text,
  audience_families text[] NOT NULL DEFAULT '{}',   -- '{*}' = everyone
  synced_at         timestamptz NOT NULL DEFAULT now()
);

-- ---------- Acuity appointments (one row per appointment) ----------
CREATE TABLE IF NOT EXISTS growth.salon_visits (
  appt_id        bigint PRIMARY KEY,
  client_key     text NOT NULL,
  appt_type_id   bigint,
  type_name      text,                       -- full Acuity "type" text incl. add-ons ("Traditional Sew In + Take Down")
  family         text,
  starts_at      timestamptz NOT NULL,
  booked_at      timestamptz,                -- Acuity datetimeCreated (used for attribution)
  price          numeric(10,2),
  status         text NOT NULL CHECK (status IN ('completed', 'upcoming', 'canceled', 'no_show')),
  labels         text[] NOT NULL DEFAULT '{}',
  first_name     text,                       -- [builder] cleaned first name (clients are rebuilt from visits)
  phone_e164     text,                       -- [builder] normalised phone of this appointment
  email          text,                       -- [builder] normalised email of this appointment
  canceled_at    timestamptz,                -- [builder] Acuity has no cancel time: min(start, first seen cancelled)
  synced_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS salon_visits_client ON growth.salon_visits (client_key, starts_at DESC);
CREATE INDEX IF NOT EXISTS salon_visits_booked ON growth.salon_visits (booked_at);

-- ---------- one row per salon client ----------
CREATE TABLE IF NOT EXISTS growth.clients (
  client_key          text PRIMARY KEY,      -- '+1XXXXXXXXXX' (E.164) or 'email:<lower email>' when there is no usable phone
  first_name          text,                  -- cleaned first name, NULL when not usable
  phone_e164          text,
  email               text,
  first_visit_at      timestamptz,
  last_visit_at       timestamptz,           -- last COMPLETED visit
  last_visit_appt_id  bigint,
  last_type_id        bigint,
  last_type_name      text,
  last_family         text,
  visits_12m          int NOT NULL DEFAULT 0,
  spend_12m           numeric(10,2) NOT NULL DEFAULT 0,
  families_12m        text[] NOT NULL DEFAULT '{}',
  types_12m           bigint[] NOT NULL DEFAULT '{}',   -- [builder] appointment types of the last 12 months (is_their_usual)
  next_booking_at     timestamptz,           -- earliest upcoming, non-cancelled appointment
  last_canceled_at    timestamptz,
  last_no_show_at     timestamptz,
  excluded            boolean NOT NULL DEFAULT false,   -- staff / test / model, see 05
  excluded_reason     text,
  sms_state           text NOT NULL DEFAULT 'unknown' CHECK (sms_state IN ('ok', 'opted_out', 'no_phone', 'unknown')),
  sms_state_reason    text,
  email_state         text NOT NULL DEFAULT 'unknown' CHECK (email_state IN ('ok', 'opted_out', 'no_email', 'unknown')),
  email_state_reason  text,
  shopify_sms_consent   text,                -- SUBSCRIBED | NOT_SUBSCRIBED | UNSUBSCRIBED | ... (as read)
  shopify_email_consent text,
  consent_checked_at  timestamptz,
  ghl_contact_id      text,
  flow_status         text NOT NULL DEFAULT 'eligible'
                      CHECK (flow_status IN ('eligible', 'in_cycle', 'resting', 'dormant', 'opted_out', 'paused')),
  rest_until          timestamptz,
  dormant_until       timestamptz,
  last_message_at     timestamptz,           -- last message THIS flow sent (live)
  last_featured_at    timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS clients_last_visit ON growth.clients (last_visit_at);
CREATE INDEX IF NOT EXISTS clients_email ON growth.clients (lower(email));

-- ---------- cycles: one attempt to get one client to book ----------
CREATE TABLE IF NOT EXISTS growth.cycles (
  id               bigserial PRIMARY KEY,
  client_key       text NOT NULL REFERENCES growth.clients(client_key),
  mode             text NOT NULL CHECK (mode IN ('shadow', 'live')),
  variant          text NOT NULL CHECK (variant IN ('recent', 'winback')),
  cycle_type       text NOT NULL CHECK (cycle_type IN ('rebook', 'featured', 'winback')),
  stage_key        text,                     -- service_rules stage, e.g. 'sew_in:maintenance'
  service_type_id  bigint,
  service_name     text,
  service_price    numeric(10,2),
  service_link     text,
  offer_kind       text NOT NULL DEFAULT 'none' CHECK (offer_kind IN ('none', 'weekly', 'winback')),
  offer_text       text,
  offer_code       text,
  offer_terms      text,                     -- [builder]
  service_is_suggestion boolean NOT NULL DEFAULT false,  -- [builder] facts.recommend.is_their_usual = NOT this
  why              text,                     -- [builder] service_rules stage 'why' at planning time
  focus_week       date,                     -- weekly_focus.week_start when the cycle used the weekly feature
  status           text NOT NULL DEFAULT 'active'
                   CHECK (status IN ('active', 'booked', 'no_response', 'stopped', 'discarded')),
  stop_reason      text,
  started_at       timestamptz NOT NULL DEFAULT now(),
  first_sent_at    timestamptz,
  ended_at         timestamptz,
  touches_sent     int NOT NULL DEFAULT 0,
  booked_appt_id   bigint,
  booked_at        timestamptz,
  booked_type_name text,
  booked_value     numeric(10,2)
);
CREATE INDEX IF NOT EXISTS cycles_client ON growth.cycles (client_key, started_at DESC);
CREATE INDEX IF NOT EXISTS cycles_open ON growth.cycles (status) WHERE status = 'active';
-- at most one open LIVE cycle per client
CREATE UNIQUE INDEX IF NOT EXISTS cycles_one_active_live ON growth.cycles (client_key) WHERE status = 'active' AND mode = 'live';
-- [builder] same for shadow cycles, so the shadow week simulates the real cadence
CREATE UNIQUE INDEX IF NOT EXISTS cycles_one_active_shadow ON growth.cycles (client_key) WHERE status = 'active' AND mode = 'shadow';

-- ---------- messages: one row per touch ----------
CREATE TABLE IF NOT EXISTS growth.messages (
  id               bigserial PRIMARY KEY,
  cycle_id         bigint NOT NULL REFERENCES growth.cycles(id),
  client_key       text NOT NULL,
  touch            int NOT NULL CHECK (touch IN (1, 2)),
  channels         text[] NOT NULL,          -- planned: {'sms','email'} | {'sms'} | {'email'}
  planned_for      timestamptz NOT NULL,
  first_planned_for timestamptz,             -- [builder] original planned_for (postpone give-up limits, 05)
  status           text NOT NULL DEFAULT 'planned'
                   CHECK (status IN ('planned', 'waiting_ai', 'ready', 'needs_review', 'approved', 'sending',
                                     'sent', 'shadow', 'postponed', 'skipped', 'failed', 'discarded')),
  facts            jsonb NOT NULL DEFAULT '{}',
  sms_text         text,
  email_subject    text,
  email_body_text  text,
  email_body_html  text,
  ai_provider      text,
  ai_attempts      int NOT NULL DEFAULT 0,
  validation       jsonb,                    -- deterministic check results of the final draft
  review           jsonb,                    -- AI reviewer output
  decision         jsonb,                    -- contact-policy result at send time (all checks + counts)
  sms_sent         boolean NOT NULL DEFAULT false,
  email_sent       boolean NOT NULL DEFAULT false,
  sent_at          timestamptz,
  ghl_contact_id   text,
  ghl_message_id   text,
  skip_reason      text,
  error            text,
  approved_by      text,
  approved_at      timestamptz,
  edited           boolean NOT NULL DEFAULT false,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (cycle_id, touch)
);
CREATE INDEX IF NOT EXISTS messages_due ON growth.messages (status, planned_for);
CREATE INDEX IF NOT EXISTS messages_client ON growth.messages (client_key, sent_at DESC);

-- ---------- weekly featured service (edited on the dashboard) ----------
CREATE TABLE IF NOT EXISTS growth.weekly_focus (
  week_start     date PRIMARY KEY CHECK (extract(isodow FROM week_start) = 1),   -- Monday (LA date)
  appt_type_id   bigint NOT NULL,
  angle          text CHECK (length(angle) <= 160),       -- e.g. 'Holiday glam: be ready for Christmas parties'
  offer_text     text CHECK (length(offer_text) <= 160),  -- e.g. '$20 off this service' (NULL = no offer)
  offer_code     text CHECK (offer_code ~ '^[A-Z0-9_-]{3,30}$'),
  offer_terms    text CHECK (length(offer_terms) <= 200),
  audience       text NOT NULL DEFAULT 'all' CHECK (audience IN ('all', 'recent', 'winback')),
  active         boolean NOT NULL DEFAULT true,
  notes          text,
  created_by     text,
  updated_by     text,
  updated_at     timestamptz NOT NULL DEFAULT now()
);

-- ---------- business settings the dashboard may edit (overrides settings.defaults.yaml) ----------
CREATE TABLE IF NOT EXISTS growth.settings (
  key         text PRIMARY KEY,
  value       text NOT NULL,
  updated_by  text,
  updated_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------- manual do-not-contact list ----------
CREATE TABLE IF NOT EXISTS growth.suppressions (
  id          bigserial PRIMARY KEY,
  channel     text NOT NULL CHECK (channel IN ('sms', 'email', 'all')),
  value       text NOT NULL,                 -- E.164 phone or lower-case email
  reason      text,
  created_by  text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (channel, value)
);

-- ---------- job runs, AI calls ----------
CREATE TABLE IF NOT EXISTS growth.runs (
  id           bigserial PRIMARY KEY,
  job          text NOT NULL,
  started_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz,
  ok           boolean,
  counts       jsonb NOT NULL DEFAULT '{}',
  error        text
);
CREATE INDEX IF NOT EXISTS runs_job ON growth.runs (job, started_at DESC);

CREATE TABLE IF NOT EXISTS growth.ai_calls (
  id            bigserial PRIMARY KEY,
  at            timestamptz NOT NULL DEFAULT now(),
  task          text NOT NULL,              -- write | review | rewrite
  provider      text NOT NULL,
  ok            boolean NOT NULL,
  duration_ms   int,
  error_class   text,                       -- timeout | usage_limit | auth | bad_json | schema | exit_code | other
  items         int,
  prompt_chars  int,
  output_chars  int,
  prompt_sha    text,
  prompt_text   text,                       -- only when AI_LOG_TEXT=yes
  output_text   text
);
CREATE INDEX IF NOT EXISTS ai_calls_at ON growth.ai_calls (at DESC);

-- [builder] applied migrations (selfcheck)
CREATE TABLE IF NOT EXISTS growth.schema_migrations (
  version     text PRIMARY KEY,
  applied_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS growth.ai_provider_state (
  provider    text PRIMARY KEY,
  down_until  timestamptz,
  last_error  text,
  updated_at  timestamptz NOT NULL DEFAULT now()
);

INSERT INTO growth.schema_migrations (version) VALUES ('001') ON CONFLICT DO NOTHING;

RESET ROLE;

-- ---------- what hq_growth may read / write outside its schema ----------
GRANT USAGE ON SCHEMA public, ops TO hq_growth;
GRANT SELECT ON public.maint_clients, public.maint_sends, public.maint_purchases,
                public.ig_followup_state, public.ig_followup_sends, public.email_reply_state TO hq_growth;
GRANT INSERT ON public.ig_followup_sends TO hq_growth;              -- shared SMS ledger (05)
GRANT USAGE ON SEQUENCE public.ig_followup_sends_id_seq TO hq_growth;
GRANT SELECT, INSERT ON ops.events TO hq_growth;
GRANT UPDATE (resolved_at, resolved_by, resolution_note) ON ops.events TO hq_growth;
GRANT INSERT ON ops.trace TO hq_growth;
GRANT USAGE ON SEQUENCE ops.events_id_seq, ops.trace_id_seq TO hq_growth;
GRANT SELECT ON ops.flows TO hq_growth;

-- ---------- dashboard (hq_dash_app) reads everything in growth ----------
GRANT USAGE ON SCHEMA growth TO hq_dash_app;
GRANT SELECT ON ALL TABLES IN SCHEMA growth TO hq_dash_app;
ALTER DEFAULT PRIVILEGES FOR ROLE hq_growth IN SCHEMA growth GRANT SELECT ON TABLES TO hq_dash_app;

-- ---------- registry ----------
INSERT INTO ops.flows (flow_key, display_name, description, state_table, live, sort_order)
VALUES ('rebook', 'Salon rebooking',
        'Personal SMS + email to past salon clients (Acuity): rebook when their service is due (0-90 days), win-back (91-365 days), weekly featured service. Python service hq-growth, AI via Codex CLI.',
        'growth.clients', false, 40)
ON CONFLICT (flow_key) DO NOTHING;

-- Dashboard action functions (ops.rb_*) are in 08-dashboard.md and go in 002_growth_dashboard.sql.
COMMIT;

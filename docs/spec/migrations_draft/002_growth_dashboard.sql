-- =====================================================================
-- 002_growth_dashboard.sql · dashboard write actions for the salon rebooking flow · DRAFT 2026-12-02
-- Run as the superuser after 001. Every function: SECURITY DEFINER, owner hq_growth, search_path pinned,
-- EXECUTE revoked from PUBLIC and granted only to hq_dash_app, validates input, refuses anything unexpected
-- with a clear message, and writes an ops.events 'action' row naming the actor (dashboard user's email).
-- Two are written out in full below; write the rest the same way (spec in 08-dashboard.md).
-- =====================================================================
BEGIN;

CREATE OR REPLACE FUNCTION ops.rb_upsert_week(
  p_week date, p_appt_type_id bigint, p_angle text, p_offer_text text, p_offer_code text, p_offer_terms text,
  p_audience text, p_active boolean, p_notes text, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE
  v_today date := (now() AT TIME ZONE 'America/Los_Angeles')::date;
  v_this_monday date := v_today - (extract(isodow FROM v_today)::int - 1);
  v_code text := nullif(upper(trim(coalesce(p_offer_code, ''))), '');
  v_offer text := nullif(trim(coalesce(p_offer_text, '')), '');
  s growth.service_catalog%ROWTYPE;
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  IF p_week IS NULL OR extract(isodow FROM p_week) <> 1 THEN RAISE EXCEPTION 'the week must start on a Monday'; END IF;
  IF p_week < v_this_monday THEN RAISE EXCEPTION 'past weeks cannot be changed'; END IF;
  IF p_week > v_this_monday + 7 * 12 THEN RAISE EXCEPTION 'plan at most 12 weeks ahead'; END IF;
  SELECT * INTO s FROM growth.service_catalog WHERE appt_type_id = p_appt_type_id;
  IF NOT FOUND OR NOT s.active OR s.private OR s.family IS NULL THEN
    RAISE EXCEPTION 'that service is not bookable online (inactive, private, or not mapped)';
  END IF;
  IF v_code IS NOT NULL AND v_code !~ '^[A-Z0-9_-]{3,30}$' THEN RAISE EXCEPTION 'the code may only use letters, digits, - and _ (3-30)'; END IF;
  IF v_code IS NOT NULL AND v_offer IS NULL THEN RAISE EXCEPTION 'describe the offer (e.g. "$20 off this service") when you give a code'; END IF;
  IF coalesce(p_audience, 'all') NOT IN ('all', 'recent', 'winback') THEN RAISE EXCEPTION 'audience must be all, recent or winback'; END IF;
  INSERT INTO growth.weekly_focus (week_start, appt_type_id, angle, offer_text, offer_code, offer_terms, audience, active, notes,
                                   created_by, updated_by, updated_at)
  VALUES (p_week, p_appt_type_id, nullif(trim(coalesce(p_angle, '')), ''), v_offer, v_code,
          nullif(trim(coalesce(p_offer_terms, '')), ''), coalesce(p_audience, 'all'), coalesce(p_active, true),
          nullif(trim(coalesce(p_notes, '')), ''), p_actor, p_actor, now())
  ON CONFLICT (week_start) DO UPDATE SET
    appt_type_id = EXCLUDED.appt_type_id, angle = EXCLUDED.angle, offer_text = EXCLUDED.offer_text,
    offer_code = EXCLUDED.offer_code, offer_terms = EXCLUDED.offer_terms, audience = EXCLUDED.audience,
    active = EXCLUDED.active, notes = EXCLUDED.notes, updated_by = p_actor, updated_at = now();
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'set_week', 'week', p_week::text,
          'Featured service for week of ' || to_char(p_week, 'Mon DD') || ': ' || s.display_name,
          jsonb_build_object('actor', p_actor, 'appt_type_id', p_appt_type_id, 'offer_code', v_code, 'audience', p_audience));
  RETURN 'saved';
END $fn$;

CREATE OR REPLACE FUNCTION ops.rb_approve_message(
  p_id bigint, p_sms text, p_email_subject text, p_email_body text, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE m growth.messages%ROWTYPE; v_sms text := nullif(trim(coalesce(p_sms, '')), '');
        v_subj text := nullif(trim(coalesce(p_email_subject, '')), ''); v_body text := nullif(trim(coalesce(p_email_body, '')), '');
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  SELECT * INTO m FROM growth.messages WHERE id = p_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'message not found'; END IF;
  IF m.status NOT IN ('needs_review', 'shadow') THEN RAISE EXCEPTION 'only drafts that need review can be approved (status is %)', m.status; END IF;
  IF 'sms' = ANY (m.channels) AND (v_sms IS NULL OR v_sms !~ '^Hair Queen LA: ' OR v_sms !~ 'Reply STOP to end$') THEN
    RAISE EXCEPTION 'the SMS must start with "Hair Queen LA: " and end with "Reply STOP to end"';
  END IF;
  IF 'sms' = ANY (m.channels) AND length(v_sms) > 320 THEN RAISE EXCEPTION 'the SMS is too long (max about 300 characters)'; END IF;
  IF 'email' = ANY (m.channels) AND (v_subj IS NULL OR v_body IS NULL) THEN RAISE EXCEPTION 'the email needs a subject and a body'; END IF;
  -- the send job re-runs the full deterministic validation and the contact policy before sending
  UPDATE growth.messages SET
    status = CASE WHEN m.status = 'shadow' THEN 'shadow' ELSE 'approved' END,
    edited = (coalesce(v_sms, '') <> coalesce(sms_text, '') OR coalesce(v_subj, '') <> coalesce(email_subject, '')
              OR coalesce(v_body, '') <> coalesce(email_body_text, '')),
    sms_text = v_sms, email_subject = v_subj, email_body_text = v_body, email_body_html = NULL,  -- send job rebuilds the HTML
    approved_by = p_actor, approved_at = now(), updated_at = now()
  WHERE id = p_id;
  UPDATE ops.events SET resolved_at = now(), resolved_by = p_actor, resolution_note = 'approved on the dashboard'
  WHERE flow_key = 'rebook' AND code = 'needs_review' AND dedupe_key = 'rebook:needs_review:' || p_id AND resolved_at IS NULL;
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'approve', 'growth_client', m.client_key, 'Rebook message approved',
          jsonb_build_object('actor', p_actor, 'message_id', p_id));
  RETURN 'approved';
END $fn$;

-- TODO (builder): same pattern for
--   ops.rb_delete_week(p_week date, p_actor text)                      -- current or future weeks only
--   ops.rb_set_setting(p_key text, p_value text, p_actor text)         -- OPERATOR keys only (whitelist + per-key validation)
--   ops.rb_set_admin_setting(p_key text, p_value text, p_actor text)   -- ADMIN keys only; dashboard checks the role first
--   ops.rb_discard_message(p_id bigint, p_actor text, p_note text)     -- needs_review|ready|approved|planned -> discarded; cycle stays
--   ops.rb_pause_client(p_client_key text, p_actor text, p_note text)  -- flow_status -> paused; open live cycle -> stopped
--   ops.rb_resume_client(p_client_key text, p_actor text)              -- paused -> eligible
--   ops.rb_add_suppression(p_channel text, p_value text, p_reason text, p_actor text)

DO $$ DECLARE f text; BEGIN
  FOR f IN SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = 'ops' AND p.proname LIKE 'rb\_%' LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO hq_growth', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO hq_dash_app', f);
  END LOOP;
END $$;
GRANT USAGE ON SCHEMA growth TO hq_growth;   -- (owner already) keeps the DO block idempotent across re-runs

COMMIT;

-- =====================================================================
-- 002_growth_dashboard.sql · dashboard write actions for the salon rebooking flow · v1.0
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
  WHERE flow_key = 'rebook' AND code = 'needs_review' AND resolved_at IS NULL           -- [builder] also the ':send' event
    AND (dedupe_key = 'rebook:needs_review:' || p_id OR dedupe_key LIKE 'rebook:needs_review:' || p_id || ':%');
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'approve', 'growth_client', m.client_key, 'Rebook message approved',
          jsonb_build_object('actor', p_actor, 'message_id', p_id));
  RETURN 'approved';
END $fn$;

-- ---------------------------------------------------------------------------------------------------
-- [builder] the remaining actions, same pattern as above
-- ---------------------------------------------------------------------------------------------------

-- current or future weeks only
CREATE OR REPLACE FUNCTION ops.rb_delete_week(p_week date, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE
  v_today date := (now() AT TIME ZONE 'America/Los_Angeles')::date;
  v_this_monday date := v_today - (extract(isodow FROM v_today)::int - 1);
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  IF p_week IS NULL OR extract(isodow FROM p_week) <> 1 THEN RAISE EXCEPTION 'the week must start on a Monday'; END IF;
  IF p_week < v_this_monday THEN RAISE EXCEPTION 'past weeks cannot be changed'; END IF;
  DELETE FROM growth.weekly_focus WHERE week_start = p_week;
  IF NOT FOUND THEN RETURN 'nothing to clear'; END IF;
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'clear_week', 'week', p_week::text,
          'Featured service cleared for week of ' || to_char(p_week, 'Mon DD'), jsonb_build_object('actor', p_actor));
  RETURN 'cleared';
END $fn$;

-- shared validation for both setting functions; returns the normalised value or raises
CREATE OR REPLACE FUNCTION ops.rb__check_setting(p_key text, p_value text)
RETURNS text LANGUAGE plpgsql IMMUTABLE
SET search_path = pg_catalog AS $fn$
DECLARE v text := trim(coalesce(p_value, '')); d text; n int;
BEGIN
  IF p_key IN ('WINBACK_OFFER_ENABLED', 'FEATURED_ENABLED', 'EMAIL_ENABLED', 'VARIANT_A_ENABLED', 'VARIANT_B_ENABLED',
               'ALLOW_UNCONFIRMED_STAGES') THEN
    v := lower(v);
    IF v NOT IN ('yes', 'no') THEN RAISE EXCEPTION '% must be yes or no', p_key; END IF;
  ELSIF p_key = 'WINBACK_OFFER_TEXT' THEN
    IF length(v) > 120 THEN RAISE EXCEPTION 'the offer text is too long (max 120 characters)'; END IF;
  ELSIF p_key = 'WINBACK_OFFER_CODE' THEN
    v := upper(v);
    IF v <> '' AND v !~ '^[A-Z0-9_-]{3,30}$' THEN RAISE EXCEPTION 'the code may only use letters, digits, - and _ (3-30)'; END IF;
  ELSIF p_key = 'WINBACK_OFFER_TERMS' THEN
    IF length(v) > 160 THEN RAISE EXCEPTION 'the terms are too long (max 160 characters)'; END IF;
  ELSIF p_key = 'SEND_MODE' THEN
    v := lower(v);
    IF v NOT IN ('shadow', 'live') THEN RAISE EXCEPTION 'SEND_MODE must be shadow or live'; END IF;
  ELSIF p_key IN ('MAX_NEW_CYCLES_PER_DAY', 'MAX_SMS_PER_DAY') THEN
    IF v !~ '^\d{1,3}$' THEN RAISE EXCEPTION '% must be a whole number', p_key; END IF;
    n := v::int;
    IF p_key = 'MAX_NEW_CYCLES_PER_DAY' AND (n < 1 OR n > 100) THEN RAISE EXCEPTION 'new cycles per day must be 1-100'; END IF;
    IF p_key = 'MAX_SMS_PER_DAY' AND (n < 1 OR n > 150) THEN RAISE EXCEPTION 'SMS per day must be 1-150'; END IF;
    v := n::text;
  ELSIF p_key = 'SEND_DAYS' THEN
    IF v = '' THEN RAISE EXCEPTION 'choose at least one send day'; END IF;
    FOREACH d IN ARRAY string_to_array(replace(v, ' ', ''), ',') LOOP
      IF initcap(d) NOT IN ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun') THEN
        RAISE EXCEPTION 'unknown send day: % (use Mon,Tue,...)', d;
      END IF;
    END LOOP;
    SELECT string_agg(x, ',' ORDER BY array_position(ARRAY['Mon','Tue','Wed','Thu','Fri','Sat','Sun'], x))
      INTO v FROM (SELECT DISTINCT initcap(t) AS x FROM unnest(string_to_array(replace(v, ' ', ''), ',')) t) q;
  ELSIF p_key IN ('SEND_START', 'SEND_END') THEN
    IF v !~ '^([01]\d|2[0-3]):[0-5]\d$' THEN RAISE EXCEPTION '% must be HH:MM', p_key; END IF;
    IF v < '09:00' OR v > '20:00' THEN RAISE EXCEPTION 'send hours must be between 09:00 and 20:00'; END IF;
  ELSE
    RAISE EXCEPTION 'unknown setting %', p_key;
  END IF;
  RETURN v;
END $fn$;

CREATE OR REPLACE FUNCTION ops.rb__save_setting(p_key text, p_value text, p_actor text, p_code text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE v text := ops.rb__check_setting(p_key, p_value); v_start text; v_end text; v_text text; v_code text;
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  -- cross-field checks
  IF p_key IN ('SEND_START', 'SEND_END') THEN
    v_start := CASE WHEN p_key = 'SEND_START' THEN v ELSE coalesce((SELECT value FROM growth.settings WHERE key = 'SEND_START'), '10:30') END;
    v_end := CASE WHEN p_key = 'SEND_END' THEN v ELSE coalesce((SELECT value FROM growth.settings WHERE key = 'SEND_END'), '18:00') END;
    IF v_start >= v_end THEN RAISE EXCEPTION 'the send window must start before it ends'; END IF;
  END IF;
  IF p_key = 'WINBACK_OFFER_ENABLED' AND v = 'yes' THEN
    v_text := coalesce((SELECT value FROM growth.settings WHERE key = 'WINBACK_OFFER_TEXT'), '');
    v_code := coalesce((SELECT value FROM growth.settings WHERE key = 'WINBACK_OFFER_CODE'), '');
    IF trim(v_text) = '' THEN RAISE EXCEPTION 'write the offer text before turning the offer on'; END IF;
    IF v_text ~* '\mcode\M' AND trim(v_code) = '' THEN RAISE EXCEPTION 'the offer text mentions a code: set the code first'; END IF;
  END IF;
  INSERT INTO growth.settings (key, value, updated_by, updated_at) VALUES (p_key, v, p_actor, now())
  ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = p_actor, updated_at = now();
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', p_code, 'setting', p_key, 'Rebook setting changed: ' || p_key || ' = ' || left(v, 60),
          jsonb_build_object('actor', p_actor, 'key', p_key, 'value', v));
  RETURN 'saved';
END $fn$;

-- OPERATOR keys only
CREATE OR REPLACE FUNCTION ops.rb_set_setting(p_key text, p_value text, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
BEGIN
  IF p_key NOT IN ('WINBACK_OFFER_ENABLED', 'WINBACK_OFFER_TEXT', 'WINBACK_OFFER_CODE', 'WINBACK_OFFER_TERMS',
                   'FEATURED_ENABLED') THEN
    RAISE EXCEPTION 'operators cannot change %', p_key;
  END IF;
  RETURN ops.rb__save_setting(p_key, p_value, p_actor, 'set_setting');
END $fn$;

-- ADMIN keys only; the dashboard checks the role before calling
CREATE OR REPLACE FUNCTION ops.rb_set_admin_setting(p_key text, p_value text, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
BEGIN
  IF p_key NOT IN ('SEND_MODE', 'EMAIL_ENABLED', 'VARIANT_A_ENABLED', 'VARIANT_B_ENABLED', 'ALLOW_UNCONFIRMED_STAGES',
                   'MAX_NEW_CYCLES_PER_DAY', 'MAX_SMS_PER_DAY', 'SEND_DAYS', 'SEND_START', 'SEND_END') THEN
    RAISE EXCEPTION 'this is not an admin setting: %', p_key;
  END IF;
  RETURN ops.rb__save_setting(p_key, p_value, p_actor, 'set_admin_setting');
END $fn$;

-- needs_review | ready | approved | planned | waiting_ai | postponed -> discarded; the cycle stays
CREATE OR REPLACE FUNCTION ops.rb_discard_message(p_id bigint, p_actor text, p_note text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE m growth.messages%ROWTYPE;
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  SELECT * INTO m FROM growth.messages WHERE id = p_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'message not found'; END IF;
  IF m.status NOT IN ('needs_review', 'ready', 'approved', 'planned', 'waiting_ai', 'postponed') THEN
    RAISE EXCEPTION 'this message cannot be discarded (status is %)', m.status;
  END IF;
  UPDATE growth.messages SET status = 'discarded', skip_reason = left('discarded on the dashboard: ' || coalesce(p_note, ''), 300),
         approved_by = p_actor, approved_at = now(), updated_at = now()
  WHERE id = p_id;
  UPDATE ops.events SET resolved_at = now(), resolved_by = p_actor, resolution_note = 'discarded on the dashboard'
  WHERE flow_key = 'rebook' AND code = 'needs_review' AND resolved_at IS NULL
    AND (dedupe_key = 'rebook:needs_review:' || p_id OR dedupe_key LIKE 'rebook:needs_review:' || p_id || ':%');
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'discard', 'growth_client', m.client_key, 'Rebook message discarded',
          jsonb_build_object('actor', p_actor, 'message_id', p_id, 'note', p_note));
  RETURN 'discarded';
END $fn$;

-- flow_status -> paused; the open LIVE cycle (and shadow cycle) -> stopped, pending messages -> discarded
CREATE OR REPLACE FUNCTION ops.rb_pause_client(p_client_key text, p_actor text, p_note text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE c growth.clients%ROWTYPE;
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  SELECT * INTO c FROM growth.clients WHERE client_key = p_client_key FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'client not found'; END IF;
  IF c.flow_status = 'paused' THEN RETURN 'already paused'; END IF;
  UPDATE growth.clients SET flow_status = 'paused', updated_at = now() WHERE client_key = p_client_key;
  UPDATE growth.messages SET status = 'discarded', skip_reason = 'client paused on the dashboard', updated_at = now()
  WHERE client_key = p_client_key AND status IN ('planned', 'waiting_ai', 'ready', 'needs_review', 'approved', 'postponed');
  UPDATE growth.cycles SET status = 'stopped', stop_reason = 'paused on the dashboard', ended_at = now()
  WHERE client_key = p_client_key AND status = 'active';
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'pause_client', 'growth_client', p_client_key,
          'Client paused: ' || coalesce(c.first_name, 'client'), jsonb_build_object('actor', p_actor, 'note', p_note));
  RETURN 'paused';
END $fn$;

-- paused -> eligible (the track job recomputes rest / dormancy at its next run)
CREATE OR REPLACE FUNCTION ops.rb_resume_client(p_client_key text, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE c growth.clients%ROWTYPE;
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  SELECT * INTO c FROM growth.clients WHERE client_key = p_client_key FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'client not found'; END IF;
  IF c.flow_status <> 'paused' THEN RAISE EXCEPTION 'this client is not paused'; END IF;
  UPDATE growth.clients SET flow_status = 'eligible', updated_at = now() WHERE client_key = p_client_key;
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'resume_client', 'growth_client', p_client_key,
          'Client resumed: ' || coalesce(c.first_name, 'client'), jsonb_build_object('actor', p_actor));
  RETURN 'resumed';
END $fn$;

CREATE OR REPLACE FUNCTION ops.rb_add_suppression(p_channel text, p_value text, p_reason text, p_actor text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, growth, ops AS $fn$
DECLARE v text := trim(coalesce(p_value, '')); d text;
BEGIN
  IF coalesce(trim(p_actor), '') = '' THEN RAISE EXCEPTION 'actor is required'; END IF;
  IF p_channel NOT IN ('sms', 'email', 'all') THEN RAISE EXCEPTION 'channel must be sms, email or all'; END IF;
  IF v ~ '@' THEN
    v := lower(v);
    IF v !~ '^[^@\s]+@[^@\s]+\.[a-z]{2,}$' THEN RAISE EXCEPTION 'that does not look like an email address'; END IF;
    IF p_channel = 'sms' THEN RAISE EXCEPTION 'an email address cannot be suppressed for SMS'; END IF;
  ELSE
    d := regexp_replace(v, '\D', '', 'g');
    IF v ~ '^\+' AND d !~ '^1' THEN
      IF length(d) < 8 OR length(d) > 15 THEN RAISE EXCEPTION 'that does not look like a phone number'; END IF;
      v := '+' || d;
    ELSE
      IF length(d) = 11 AND d ~ '^1' THEN d := substr(d, 2); END IF;
      IF length(d) <> 10 THEN RAISE EXCEPTION 'use a 10-digit US phone number'; END IF;
      v := '+1' || d;
    END IF;
    IF p_channel = 'email' THEN RAISE EXCEPTION 'a phone number cannot be suppressed for email'; END IF;
  END IF;
  INSERT INTO growth.suppressions (channel, value, reason, created_by) VALUES (p_channel, v, left(p_reason, 200), p_actor)
  ON CONFLICT (channel, value) DO NOTHING;
  IF NOT FOUND THEN RETURN 'already on the list'; END IF;
  INSERT INTO ops.events (flow_key, kind, code, subject_type, subject_id, title, data)
  VALUES ('rebook', 'action', 'add_suppression', 'suppression', p_channel,
          'Added to the do-not-contact list (' || p_channel || ')',
          jsonb_build_object('actor', p_actor, 'channel', p_channel, 'reason', p_reason));
  RETURN 'added';
END $fn$;

DO $$ DECLARE f text; BEGIN
  FOR f IN SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = 'ops' AND p.proname LIKE 'rb\_%' LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO hq_growth', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO hq_dash_app', f);
  END LOOP;
END $$;
GRANT USAGE ON SCHEMA growth TO hq_growth;   -- (owner already) keeps the DO block idempotent across re-runs
-- [builder] the two helper functions are internal: no EXECUTE for the dashboard
REVOKE ALL ON FUNCTION ops.rb__check_setting(text, text) FROM hq_dash_app;
REVOKE ALL ON FUNCTION ops.rb__save_setting(text, text, text, text) FROM hq_dash_app;
GRANT EXECUTE ON FUNCTION ops.rb__check_setting(text, text) TO hq_growth;
INSERT INTO growth.schema_migrations (version) VALUES ('002') ON CONFLICT DO NOTHING;

COMMIT;

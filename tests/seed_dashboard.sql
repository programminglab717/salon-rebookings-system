-- seed_dashboard.sql · FAKE sample rows for building / testing the dashboard pages (work package D, 08).
-- Run on a database with migrations 001 + 002 applied (test or local only, never production):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f tests/seed_dashboard.sql
-- Fake names, 555 phones, example.com emails. Dates are relative to now(). Re-runnable (ON CONFLICT DO NOTHING).
BEGIN;

INSERT INTO growth.service_catalog (appt_type_id, name, display_name, category, price, duration_min, active, private,
                                    family, link, description) VALUES
  (73797595, 'Wig Install', 'Wig Install', 'Wig Services', 300, 150, true, false, 'wig',
   'https://HairQueenLA.as.me/?appointmentType=73797595', 'Wig install.'),
  (74054262, 'Traditional Sew In', 'Traditional Sew-In', 'Sew In Services', 350, 220, true, false, 'sew_in',
   'https://HairQueenLA.as.me/?appointmentType=74054262', 'Sew-in.'),
  (87792196, 'Sew-In Maintenance ', 'Sew-In Maintenance', 'Sew In Services', 300, 150, true, false,
   'sew_in_maintenance', 'https://HairQueenLA.as.me/?appointmentType=87792196', 'Maintenance.'),
  (74054569, 'Silk Press', 'Silk Press', 'Natural Hair', 200, 120, true, false, 'silk_press',
   'https://HairQueenLA.as.me/?appointmentType=74054569', 'Silk press.'),
  (74055852, 'Genie Ponytail', 'Genie Ponytail', 'Ponytails', 200, 120, true, false, 'ponytail',
   'https://HairQueenLA.as.me/?appointmentType=74055852', 'Ponytail.'),
  (74871614, 'Full Balayage', 'Full Balayage', 'Color', 500, 240, true, true, 'color',
   'https://HairQueenLA.as.me/?appointmentType=74871614', NULL)
ON CONFLICT (appt_type_id) DO NOTHING;

INSERT INTO growth.family_audience (family, label, audience_families) VALUES
  ('sew_in', 'sew-in', '{sew_in,sew_in_maintenance,quick_weave,wig,take_down,braid_down}'),
  ('ponytail', 'ponytail', '{ponytail,silk_press,wash_style,braid_down,makeup,wig}'),
  ('silk_press', 'silk press', '{silk_press,wash_style,haircut,braid_down,miracle_knots,ponytail,color}')
ON CONFLICT (family) DO NOTHING;

INSERT INTO growth.clients (client_key, first_name, phone_e164, email, first_visit_at, last_visit_at, last_type_id,
                            last_type_name, last_family, visits_12m, spend_12m, families_12m, types_12m, sms_state,
                            email_state, flow_status, rest_until, last_message_at) VALUES
  ('+15555550101', 'Kiara', '+15555550101', 'kiara.demo@example.com', now() - interval '200 days',
   now() - interval '35 days', 74054262, 'Traditional Sew In', 'sew_in', 3, 1000, '{sew_in}', '{74054262}', 'ok', 'ok',
   'in_cycle', NULL, now() - interval '1 day'),
  ('+15555550102', 'Raven', '+15555550102', NULL, now() - interval '300 days', now() - interval '210 days',
   73797595, 'Wig Install', 'wig', 1, 300, '{wig}', '{73797595}', 'ok', 'no_email', 'in_cycle', NULL, NULL),
  ('+15555550103', 'Nia', '+15555550103', 'nia.demo@example.com', now() - interval '100 days',
   now() - interval '15 days', 74054569, 'Silk Press', 'silk_press', 4, 800, '{silk_press}', '{74054569}', 'ok', 'ok',
   'resting', now() + interval '20 days', now() - interval '25 days'),
  ('+15555550104', 'Tiana', '+15555550104', 'tiana.demo@example.com', now() - interval '90 days',
   now() - interval '60 days', 74054262, 'Traditional Sew In', 'sew_in', 1, 350, '{sew_in}', '{74054262}',
   'opted_out', 'ok', 'eligible', NULL, now() - interval '40 days'),
  ('email:sasha.demo@example.com', 'Sasha', NULL, 'sasha.demo@example.com', now() - interval '150 days',
   now() - interval '140 days', 74055852, 'Genie Ponytail', 'ponytail', 1, 200, '{ponytail}', '{74055852}',
   'no_phone', 'ok', 'paused', NULL, NULL)
ON CONFLICT (client_key) DO NOTHING;

INSERT INTO growth.salon_visits (appt_id, client_key, appt_type_id, type_name, family, starts_at, booked_at, price,
                                 status, labels, first_name) VALUES
  (990001, '+15555550101', 74054262, 'Traditional Sew In', 'sew_in', now() - interval '35 days',
   now() - interval '50 days', 350, 'completed', '{Completed}', 'Kiara'),
  (990002, '+15555550103', 74054569, 'Silk Press', 'silk_press', now() - interval '15 days',
   now() - interval '24 days', 200, 'completed', '{}', 'Nia'),
  (990003, '+15555550103', 74054569, 'Silk Press', 'silk_press', now() + interval '6 days',
   now() - interval '24 days', 200, 'upcoming', '{}', 'Nia')
ON CONFLICT (appt_id) DO NOTHING;

INSERT INTO growth.weekly_focus (week_start, appt_type_id, angle, offer_text, offer_code, offer_terms, audience,
                                 created_by, updated_by)
VALUES (((now() AT TIME ZONE 'America/Los_Angeles')::date
         - (extract(isodow FROM (now() AT TIME ZONE 'America/Los_Angeles')::date)::int - 1)),
        74055852, 'Holiday glam: be party-ready', '$20 off this service', 'GLAM20', 'one use per client', 'all',
        'seed', 'seed')
ON CONFLICT (week_start) DO NOTHING;

INSERT INTO growth.settings (key, value, updated_by) VALUES
  ('WINBACK_OFFER_ENABLED', 'yes', 'seed'), ('WINBACK_OFFER_TEXT', '$25 off your next service', 'seed'),
  ('WINBACK_OFFER_CODE', 'WELCOME25', 'seed'), ('WINBACK_OFFER_TERMS', 'one use per client, salon services only', 'seed')
ON CONFLICT (key) DO NOTHING;

INSERT INTO growth.suppressions (channel, value, reason, created_by)
VALUES ('sms', '+15555550199', 'asked not to be texted', 'seed') ON CONFLICT DO NOTHING;

-- cycles + messages in the states the flow page shows
WITH c AS (
  INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, stage_key, service_type_id, service_name,
                             service_price, service_link, offer_kind, started_at, first_sent_at, touches_sent)
  VALUES ('+15555550101', 'live', 'recent', 'rebook', 'sew_in:maintenance', 87792196, 'Sew-In Maintenance', 300,
          'https://HairQueenLA.as.me/?appointmentType=87792196', 'none', now() - interval '1 day',
          now() - interval '1 day', 1)
  RETURNING id)
INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for, first_planned_for, status, facts,
                             sms_text, email_subject, email_body_text, ai_provider, ai_attempts, validation, review,
                             decision, sms_sent, email_sent, sent_at)
SELECT id, '+15555550101', 1, '{sms,email}', now() - interval '1 day', now() - interval '1 day', 'sent',
       '{"client": {"first_name": "Kiara"}, "last_visit": {"service": "Traditional Sew-In", "date_text": "Oct 28"},
         "recommend": {"service": "Sew-In Maintenance", "price_text": "$300"}, "offer": null}',
       'Hair Queen LA: Hi Kiara! It''s been about 5 weeks since your sew-in, a good time for a Sew-In Maintenance ($300). Book here: https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end',
       'Time to refresh your sew-in, Kiara',
       E'Hi Kiara,\n\nIt''s been about 5 weeks since your Traditional Sew-In with us.\n\nOur Sew-In Maintenance is $300. You can book here: https://HairQueenLA.as.me/?appointmentType=87792196',
       'codex', 1, '{"problems": [], "warnings": []}',
       '{"verdict": "pass", "accuracy": 5, "relevance": 5, "tone": 5, "problems": []}',
       '{"action": "send", "rule": "OK", "reason": "Allowed: SMS + email", "sent_channels": ["sms", "email"]}',
       true, true, now() - interval '1 day'
FROM c;

WITH c AS (
  INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, service_type_id, service_name, service_price,
                             service_link, offer_kind, offer_text, offer_code, started_at, service_is_suggestion)
  VALUES ('+15555550102', 'live', 'winback', 'winback', 73797595, 'Wig Install', 300,
          'https://HairQueenLA.as.me/?appointmentType=73797595', 'winback', '$25 off your next service', 'WELCOME25',
          now(), false)
  RETURNING id)
INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for, first_planned_for, status, facts,
                             sms_text, ai_provider, ai_attempts, validation, review)
SELECT id, '+15555550102', 1, '{sms}', now() + interval '2 hours', now() + interval '2 hours', 'needs_review',
       '{"client": {"first_name": "Raven"}, "last_visit": {"service": "Wig Install", "date_text": "May 6"},
         "recommend": {"service": "Wig Install", "price_text": "$300"},
         "offer": {"kind": "winback", "text": "$25 off your next service", "code": "WELCOME25", "terms": null}}',
       'Hair Queen LA: Hi Raven! Welcome back: take $25 off your next service with code WELCOME25. Your Wig Install ($300) is waiting: https://HairQueenLA.as.me/?appointmentType=73797595 Reply STOP to end',
       'gemini', 2, '{"problems": ["R: \"is waiting\" sounds pushy"], "warnings": []}',
       '{"verdict": "fix", "accuracy": 4, "relevance": 5, "tone": 3, "problems": ["\"is waiting\" sounds pushy"]}'
FROM c;

WITH c AS (
  INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, service_type_id, service_name, service_price,
                             service_link, focus_week, status, started_at, first_sent_at, ended_at, touches_sent,
                             booked_appt_id, booked_at, booked_type_name, booked_value)
  VALUES ('+15555550103', 'live', 'recent', 'featured', 74055852, 'Genie Ponytail', 200,
          'https://HairQueenLA.as.me/?appointmentType=74055852', NULL, 'booked', now() - interval '25 days',
          now() - interval '25 days', now() - interval '24 days', 1, 990003, now() - interval '24 days',
          'Silk Press', 200)
  RETURNING id)
INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for, status, sms_text, sms_sent, sent_at,
                             decision)
SELECT id, '+15555550103', 1, '{sms}', now() - interval '25 days', 'sent',
       'Hair Queen LA: Hi Nia! Our Genie Ponytail ($200) is a sleek look for holiday parties. Book here: https://HairQueenLA.as.me/?appointmentType=74055852 Reply STOP to end',
       true, now() - interval '25 days', '{"rule": "OK", "reason": "Allowed: SMS", "sent_channels": ["sms"]}'
FROM c;

WITH c AS (
  INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, service_type_id, service_name, service_price,
                             service_link, status, stop_reason, started_at, ended_at)
  VALUES ('+15555550104', 'live', 'recent', 'rebook', 74054262, 'Traditional Sew-In', 350,
          'https://HairQueenLA.as.me/?appointmentType=74054262', 'stopped', 'opted out', now() - interval '40 days',
          now() - interval '39 days')
  RETURNING id)
INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for, status, skip_reason, decision)
SELECT id, '+15555550104', 1, '{sms}', now() - interval '40 days', 'postponed', NULL,
       '{"action": "postpone", "rule": "P10", "reason": "Instagram follow-up in progress"}'
FROM c;

INSERT INTO growth.runs (job, started_at, finished_at, ok, counts) VALUES
  ('sync_catalog', now() - interval '5 hours', now() - interval '5 hours', true, '{"types": 50}'),
  ('sync_visits', now() - interval '40 minutes', now() - interval '39 minutes', true, '{"clients": 724}'),
  ('plan', now() - interval '3 hours', now() - interval '2 hours', true, '{"new_cycles": 40}'),
  ('send', now() - interval '8 minutes', now() - interval '8 minutes', true, '{"sent": 3}'),
  ('track', now() - interval '20 minutes', now() - interval '20 minutes', false, '{}');

INSERT INTO growth.ai_calls (at, task, provider, ok, duration_ms, error_class, items, prompt_chars, output_chars,
                             prompt_sha) VALUES
  (now() - interval '3 hours', 'write', 'codex', false, 2100, 'usage_limit', 10, 12000, 0, 'seed1'),
  (now() - interval '3 hours', 'write', 'gemini', true, 41000, NULL, 10, 12000, 4800, 'seed1'),
  (now() - interval '3 hours', 'review', 'gemini', true, 22000, NULL, 10, 15000, 1200, 'seed2');

INSERT INTO growth.ai_provider_state (provider, down_until, last_error) VALUES
  ('codex', now() + interval '20 minutes', 'usage_limit'), ('gemini', NULL, NULL)
ON CONFLICT (provider) DO NOTHING;

INSERT INTO ops.events (flow_key, kind, code, severity, subject_type, subject_id, title, data, needs_action, dedupe_key)
VALUES ('rebook', 'outcome', 'needs_review', 'warning', 'growth_client', '+15555550102',
        'Rebook draft needs review: Raven (Wig Install)',
        '{"variant": "winback", "cycle_type": "winback", "service": "Wig Install", "touch": 1, "channels": ["sms"],
          "reason": "R: \"is waiting\" sounds pushy", "checks": {}, "run_id": null}', true, 'seed:needs_review:1')
ON CONFLICT (dedupe_key) DO NOTHING;

COMMIT;

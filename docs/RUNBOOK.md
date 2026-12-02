# hq-growth runbook

For the ops agent on the VPS. The container is `hq_growth` in the compose project `/opt/hqla-stack`; this repo
lives at `/opt/hqla-stack/growth`. All times are Los Angeles time.

## 1. First deployment

1. Back up the database: `docker exec hqla_postgres pg_dump -U n8n -Fc hq_automations > /root/backups/hq_automations-$(date +%F).dump`
2. Apply the migrations as the superuser (each file is one transaction and re-runnable):
   ```bash
   docker exec -i hqla_postgres psql -U n8n -d hq_automations -v ON_ERROR_STOP=1 < migrations/001_growth_schema.sql
   docker exec -i hqla_postgres psql -U n8n -d hq_automations -v ON_ERROR_STOP=1 < migrations/002_growth_dashboard.sql
   ```
   Then set the role password from the root-only file (never echo it):
   ```bash
   PW=$(cat /root/secrets/hq_growth_db_password)
   docker exec -i hqla_postgres psql -U n8n -d hq_automations -v pw="$PW" <<< "ALTER ROLE hq_growth PASSWORD :'pw';"
   ```
3. Create `growth/.env` from `.env.example` (chmod 600, root-owned). Keep `SEND_MODE=shadow`.
4. Data folder: `mkdir -p growth/data && chown -R 10001:10001 growth/data` (the image runs as user `app`, uid 10001).
5. Paste `compose.snippet.yml` under `services:` in `/opt/hqla-stack/docker-compose.yml`, then:
   ```bash
   docker compose build hq_growth && docker compose up -d hq_growth
   ```
6. CLI logins (section 6), then `docker exec hq_growth python -m hqgrowth selfcheck --ai`.

## 2. Start, stop, status

```bash
docker compose up -d hq_growth          # start (the scheduler runs sync_catalog at startup)
docker compose stop hq_growth           # stop: nothing is scheduled or sent while stopped
docker compose restart hq_growth
docker compose ps hq_growth             # health = selfcheck --quick (DB + last heartbeat < 3 h)
docker exec hq_growth python -m hqgrowth selfcheck          # DB, migrations, settings, CLIs, APIs
docker exec hq_growth python -m hqgrowth selfcheck --ai     # + one tiny prompt per AI provider
```

Job health is in `growth.runs` (one row per run) and `ops.events` (`flow_key='rebook'`):

```sql
SELECT job, started_at, finished_at, ok, counts, error FROM growth.runs ORDER BY id DESC LIMIT 20;
SELECT occurred_at, kind, code, severity, title, needs_action FROM ops.events
 WHERE flow_key = 'rebook' ORDER BY id DESC LIMIT 50;
```

## 3. Schedule and running one job by hand

| Job | When (LA) | By hand |
|---|---|---|
| `sync_catalog` | 06:00 and at startup | `docker exec hq_growth python -m hqgrowth job sync_catalog` |
| `sync_visits` | hourly at :17 (first run: 400 days back) | `... job sync_visits` |
| `sync_visits_full` | 03:30 (400-day refresh) | `... job sync_visits_full` |
| `plan` | 08:30, send days only | `... job plan` |
| `send` | every 10 min 09:00-19:50; sends only inside SEND_DAYS / SEND_START-SEND_END | `... job send` |
| `track` | hourly at :47 | `... job track` |

- A job that finds another job running (Postgres advisory lock) skips itself: `{"skipped": "another job is running"}`.
  `plan`, `send` and `track` never overlap.
- A manual `plan` on a non-send day still plans (touch 1 is then scheduled for the next send window).
- `--fake` runs a job with the fixture data and the fake AI **against the configured database**: only for a test DB.

**Why would / wouldn't a client be messaged?**

```bash
docker exec hq_growth python -m hqgrowth explain +13235550101       # or email:<address> for email-only clients
```

It prints the segment, the due stage, the cycle history, the flow block and the live contact-policy decision with
every check. It only reads.

## 4. Shadow and live

- `SEND_MODE` is **live only if both** the env (`growth/.env`) **and** `growth.settings` say `live`. The env is the
  server-side kill switch.
- Shadow (default): everything runs, drafts and policy decisions are saved, `messages.status = 'shadow'` and
  `messages.decision.shadow_calls` lists the calls that *would* have been made. Nothing reaches GHL or ReachInbox;
  no ledger rows are written.
- Shadow cycles are kept apart: once live, the planner ignores shadow cycles (a client who had a shadow cycle can
  get a live one right away), and shadow-cycle messages are never sent live.

**Go live** (after the shadow week and the owner's approval; 09 'Go-live'):

1. In `growth/.env`: `SEND_MODE=live`, then `docker compose up -d hq_growth` (env is read at start).
2. On the dashboard (admin) or in SQL: `SEND_MODE=live`, `MAX_NEW_CYCLES_PER_DAY=15` for the first 3 days:
   ```sql
   SELECT ops.rb_set_admin_setting('SEND_MODE', 'live', 'ops-agent');
   SELECT ops.rb_set_admin_setting('MAX_NEW_CYCLES_PER_DAY', '15', 'ops-agent');
   ```
3. Live mode skips unconfirmed rebook stages (`service_rules.yaml confirmed: false`) unless
   `ALLOW_UNCONFIRMED_STAGES=yes`. Set `confirmed: true` per stage once the owner confirms the timing (O1),
   or switch the setting on.

**Stop sending immediately:** set `SEND_MODE=shadow` in `growth/.env` and `docker compose up -d hq_growth`
(or just `docker compose stop hq_growth`). Messages already marked `sending` are never retried automatically.

## 5. Settings

Defaults: `config/settings.defaults.yaml`. Env: infrastructure and secrets. `growth.settings`: business values
(dashboard). Settings load at the start of every job, so a change applies on the next run, no restart.

```sql
SELECT ops.rb_set_setting('WINBACK_OFFER_TEXT', '$25 off your next service', 'ops-agent');      -- operator keys
SELECT ops.rb_set_setting('WINBACK_OFFER_CODE', 'WELCOME25', 'ops-agent');
SELECT ops.rb_set_setting('WINBACK_OFFER_ENABLED', 'yes', 'ops-agent');
SELECT ops.rb_set_admin_setting('SEND_DAYS', 'Tue,Wed,Thu,Fri,Sat', 'ops-agent');               -- admin keys
SELECT key, value, updated_by, updated_at FROM growth.settings;
```

Other keys (contact-policy values, AI patterns, `REACHINBOX_CAMPAIGN_ID`, `STYLIST_NAMES`, ...) can be overridden
the same way with a plain `INSERT INTO growth.settings (key, value, updated_by) VALUES (...) ON CONFLICT (key) DO
UPDATE SET value = EXCLUDED.value` as the superuser. Email stays off while `REACHINBOX_CAMPAIGN_ID` is `SET_ME`.

The weekly featured service: dashboard planner, or `SELECT ops.rb_upsert_week('2026-12-07', 74055852,
'Holiday glam', NULL, NULL, NULL, 'all', true, NULL, 'ops-agent');`

## 6. CLI logins (Codex primary, Gemini fallback)

```bash
docker exec -it hq_growth codex login --device-auth     # owner opens the URL, signs in with the ChatGPT Plus account
docker exec -it hq_growth codex login status            # "Logged in using ChatGPT"
docker exec -it hq_growth gemini                        # choose "Login with Google", finish in the browser, /quit
docker exec hq_growth python -m hqgrowth selfcheck --ai
```

- Logins live in the volume: `growth/data/codex` (`CODEX_HOME`) and `growth/data/gemini` (`GEMINI_CLI_HOME`).
- If device auth is not offered: `codex login` on a desktop, then copy `~/.codex/auth.json` to
  `/opt/hqla-stack/growth/data/codex/auth.json` (`chown 10001:10001`, mode 600).
- A provider that hits a usage limit or an auth error is skipped for `AI_COOLDOWN_MIN` (60). To retry now:
  `UPDATE growth.ai_provider_state SET down_until = NULL;`
- When every provider is down, messages wait as `waiting_ai` and are written at the next plan run; an
  `error/ai_unavailable` event is raised (needs action after 24 h without a successful call).
- AI calls: `SELECT at, task, provider, ok, error_class, duration_ms FROM growth.ai_calls ORDER BY id DESC LIMIT 30;`
  Prompt/output text is stored while `AI_LOG_TEXT=yes` (set it to `no` after the shadow week) and cleared after 30 days.

## 7. One client: pause, resume, do-not-contact

```sql
SELECT ops.rb_pause_client('+13235550101', 'ops-agent', 'asked us to stop');   -- stops the open cycle too
SELECT ops.rb_resume_client('+13235550101', 'ops-agent');
SELECT ops.rb_add_suppression('sms', '(323) 555-0101', 'asked not to be texted', 'ops-agent');  -- sms | email | all
SELECT ops.rb_add_suppression('all', 'someone@example.com', 'complaint', 'ops-agent');
```

Opt-outs (GHL DND, Shopify `UNSUBSCRIBED`, email-reply unsubscribe) are permanent for this flow. To reset a client
by hand after a confirmed re-subscribe:

```sql
UPDATE growth.clients SET sms_state = 'unknown', sms_state_reason = 'reset by ops: <why>', flow_status = 'eligible'
 WHERE client_key = '+13235550101';
```

## 8. Drafts that need review, failed sends

- `needs_review`: a draft failed the checks twice. Approve/edit or discard on the dashboard
  (`ops.rb_approve_message` / `ops.rb_discard_message`). Approved drafts are validated again and go through the
  contact policy at send time; if their facts changed meanwhile they are redrafted.
- `failed`: a send errored (GHL/ReachInbox). **Never retried automatically**: a timeout may have delivered it. Check
  the GHL conversation, then decide by hand. The cycle is stopped (the client rests 30 days).

```sql
SELECT m.id, c.first_name, m.touch, m.status, m.error, m.skip_reason, m.decision->>'reason' AS policy
  FROM growth.messages m JOIN growth.clients c USING (client_key) ORDER BY m.id DESC LIMIT 30;
```

## 9. Logs

```bash
docker logs --since 2h hq_growth
docker logs -f hq_growth | grep -E "job (plan|send)"
```

Logs never contain full phones (last 4 digits only), emails, tokens or message bodies. Bodies and decisions are in
`growth.messages`; job results in `growth.runs`.

## 10. Dry run and tests

```bash
docker exec hq_growth python -m hqgrowth dry-run --fixtures --out /data/tmp/report.md   # no DB, no network
docker exec hq_growth python -m hqgrowth dry-run --fixtures --ai codex --out /data/tmp/report.md --limit 10
```

Tests run from a checkout (not in the image): see README "Tests".

## 11. Rollback

`docker compose stop hq_growth`. Its tables are separate (schema `growth`). Remove its shared-ledger rows
(`DELETE FROM public.ig_followup_sends WHERE contact_id LIKE 'rebook:%'`) only if asked. To remove everything:
`DROP SCHEMA growth CASCADE; DROP FUNCTION` the `ops.rb_*` functions; `DELETE FROM ops.flows WHERE flow_key='rebook'`.

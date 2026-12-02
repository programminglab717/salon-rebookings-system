# 03 · Database

Everything is in the existing Postgres 16 database **`hq_automations`**, under a new schema **`growth`** owned by a new role **`hq_growth`**. The full DDL is in [migrations/001_growth_schema.sql](migrations/001_growth_schema.sql). The ops agent ran it on the live server on 2026-12-02 inside a rolled-back transaction: 11 tables were created and there were no errors.

## Tables in `growth`

| Table | One row per | Written by |
|---|---|---|
| `service_catalog` | Acuity appointment type | `sync_catalog` |
| `salon_visits` | Acuity appointment | `sync_visits` |
| `clients` | salon client (see the key below) | `sync_visits` (facts), `plan`/`send`/`track` (flow status) |
| `cycles` | attempt to get one client to book | `plan`, `track` |
| `messages` | touch (touch 1 = SMS + email, touch 2 = one channel) | `plan`, graph, `send` |
| `weekly_focus` | week (Monday), the featured service | dashboard (via `ops.rb_*` functions) |
| `settings` | business setting override | dashboard (via `ops.rb_set_setting`) |
| `suppressions` | manual do-not-contact entry | dashboard, ops agent |
| `runs` | job run (heartbeat) | every job |
| `ai_calls`, `ai_provider_state` | AI call / provider cooldown | AI runner |

### Client key and visit status

- **`client_key`:**
  - **E.164 phone** (`+1` plus 10 digits for US numbers) when the appointment has a usable phone.
  - Otherwise `email:<lower-case email>`.
  - If a phone-keyed client and an email-only appointment share the same email, the appointment belongs to the phone-keyed client.
  - Rules are in `core/identity.py`. Tests must cover `(323) 555-0101`, `323.555.0101`, `+1 323 555 0101`, `13235550101`, a 7-digit number (invalid, so no phone), a non-US `+44…` (kept, but `sms_state='no_phone'` unless `ALLOW_INTL_SMS=yes`), and an empty phone.
- **Visit `status`:**

  | Status | When |
  |---|---|
  | `canceled` | `canceled=true` |
  | `no_show` | `noShow=true`, **or** a label named "No Show" |
  | `upcoming` | `datetime` is in the future |
  | `completed` | everything else |

  A label "Cancelled" on an appointment that isn't cancelled is ignored.
- **`clients` is rebuilt from `salon_visits`** on every sync, in one SQL statement or one transaction. The flow-state columns (`flow_status`, `rest_until`, `dormant_until`, `last_message_at`, `last_featured_at`, consent columns, `ghl_contact_id`) must **survive** the rebuild. Use upsert, never delete-and-insert.

## Tables this service reads (owned by others; never write to them, except where noted)

| Table | Owner flow | Used for |
|---|---|---|
| `public.maint_clients` | Wig maintenance reminders (n8n) | Overlap: `status='active'` means the client belongs to the maintenance flow. Columns used: `client_key` (E.164 phone, or `shopify:<id>`), `phone_e164`, `email`, `status`, `last_sent_at` |
| `public.maint_sends` | same | Maintenance messages sent (`outcome='sent'`, `created_at`, `client_key`) |
| `public.ig_followup_state` | Instagram DM follow-ups (n8n) | Active IG follow-up for a GHL contact: `contact_id` (GHL id), `status`, `followup_sent_at`, `next_followup_at` |
| `public.ig_followup_sends` | **shared SMS/email ledger** | Counting SMS in the last 7 days and any message in the last 24 h. **Write:** one row per SMS this service sends (below) |
| `public.email_reply_state` | Email reply agent (n8n) | Open email threads or complaints, and unsubscribes: `lead_email`, `status`, `updated_at` |
| `ops.events` | dashboard event log | Open handovers (`code='handover'`, `needs_action`, `resolved_at IS NULL`). **Write:** this flow's events |

### Shared ledger row (one per live SMS)

```sql
INSERT INTO public.ig_followup_sends (contact_id, channel, address)
VALUES ('rebook:' || $client_key, 'sms', encode(sha256(convert_to($phone_e164, 'UTF8')), 'hex'));
```

- The address is the **SHA-256 hex of the E.164 phone string**. That's how the maintenance flow and the IG follow-ups record and count SMS, so all three flows see each other's texts.
- **Do not log emails in this table.** The IG follow-up writer reads an email row there as "already contacted" and would skip its own email. This flow's emails are recorded in `growth.messages` only.

## Events for the dashboard (`ops.events`, `flow_key='rebook'`)

Columns: `flow_key, kind, code, severity, subject_type, subject_id, title, body, data, needs_action, dedupe_key`. Always insert with `ON CONFLICT (dedupe_key) DO NOTHING`. Use `subject_type='growth_client'` and `subject_id=client_key`. `workflow_id` and `execution_id` are NULL; put the job run id in `data.run_id`.

| kind/code | When | severity / needs_action | dedupe_key |
|---|---|---|---|
| `outcome/sent` | a touch was sent (any channel) | info / no | `rebook:sent:<message_id>` |
| `outcome/shadow` | a touch was drafted in shadow mode | info / no | `rebook:shadow:<message_id>` |
| `outcome/postponed` | the policy postponed a touch | info / no | `rebook:postponed:<message_id>:<LA date>` |
| `outcome/skipped` | the policy or validation dropped a touch | info / no | `rebook:skipped:<message_id>` |
| `outcome/opted_out` | the client is opted out (detected) | info / no | `rebook:opted_out:<client_key>:<channel>` |
| `outcome/needs_review` | a draft failed AI checks twice | warning / **yes** | `rebook:needs_review:<message_id>` |
| `outcome/booked` | booking attributed to a cycle | info / no | `rebook:booked:<cycle_id>` |
| `error/failed` | a send failed (GHL/ReachInbox error) | warning / **yes** | `rebook:failed:<message_id>` |
| `error/job_failed` | a job crashed | critical / yes after 2 in a row | `rebook:job_failed:<job>:<run_id>` |
| `error/ai_unavailable` | all AI providers down | warning / yes if more than 24 h | `rebook:ai_unavailable:<LA date>` |
| `outcome/run_summary` | daily per job | info / no | `rebook:run_summary:<job>:<LA date>` |

- `title` is under 120 characters and readable on its own, e.g. "Rebook SMS + email sent: Kiara (Sew-In Maintenance)". Use the **first name only**; never a phone or email.
- `data` must have stable keys: `variant, cycle_type, service, touch, channels, reason, checks{...}, run_id`.
- When a `needs_review` message is approved or discarded, resolve its event.

## Roles

- **`hq_growth`** (this service):
  - owns schema `growth`;
  - SELECT on the tables above;
  - INSERT on `ops.events`, `ops.trace` and `public.ig_followup_sends`.
  - Password: `/root/secrets/hq_growth_db_password` on the VPS (the ops agent sets it).
  - Connection: `postgresql://hq_growth:<pw>@postgres:5432/hq_automations` from env `DATABASE_URL`.
- **`hq_dash_app`** (the dashboard): SELECT on all of `growth`; EXECUTE on the `ops.rb_*` functions ([08](08-dashboard.md)).

## Retention

- `ai_calls.prompt_text` and `ai_calls.output_text`: NULL them after 30 days (daily, in `track`).
- `runs`: keep 90 days.
- Everything else is kept.

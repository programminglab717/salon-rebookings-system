# 08 · Dashboard (work package D)

The HQ Ops Dashboard is live at `dash.hairqueenla.online`. Its source is the `dashboard/` folder of the private `hqla-vps` repo.

- **Stack:** Next.js 16 (App Router, server components), React 19, `pg`, zod. There's no ORM and no client data fetching: server components query Postgres as `hq_dash_app` (read-only, plus EXECUTE on approved `ops.*` functions).
- **Do this part only if you were given that folder.** Otherwise the ops agent builds it from this spec. The service must not depend on the dashboard.

Conventions to copy from the existing code:

| Need | Copy from |
|---|---|
| Flow adapter | `src/flows/maintenance.ts` (queries, KPIs, checks) |
| Flow components | `src/components/maintenance.tsx` |
| Server actions | `src/app/actions.ts`: `requireRole(['admin','operator'])`, call the `ops.*` function, `audit(...)`, `revalidatePath` |
| Event labels | `src/lib/labels.ts` (`FLOW_EVENT`) |
| Health | `src/lib/status.ts` |
| Navigation | `src/app/(app)/layout.tsx` |

- Phones are always shown as the **last 4 digits**.
- Copy is plain and friendly (no internal jargon). Times are in LA.

## Database side

- `migrations/002_growth_dashboard.sql` holds the action functions. `rb_upsert_week` and `rb_approve_message` are written out and were tested on the live database (rolled back): a valid week saved; a private color service was refused; a direct write by the dashboard role was refused.
- Write the other functions listed in that file the same way. The flow registry row `ops.flows('rebook')` comes from migration 001, so the flow appears in the sidebar automatically.

### Settings card

Settings are written with `ops.rb_set_setting` (operators) or `ops.rb_set_admin_setting` (admins only).

| Key | Who | Validation |
|---|---|---|
| `WINBACK_OFFER_ENABLED` | operator | `yes`/`no`. `yes` requires the text, and requires a code if the text mentions one |
| `WINBACK_OFFER_TEXT` | operator | ≤ 120 characters, e.g. `$25 off your next service` |
| `WINBACK_OFFER_CODE` | operator | `^[A-Z0-9_-]{3,30}$` or empty. The service checks it's ACTIVE in Shopify before using it |
| `WINBACK_OFFER_TERMS` | operator | ≤ 160 characters, e.g. `one use per client, salon services only` |
| `FEATURED_ENABLED` | operator | `yes`/`no` |
| `SEND_MODE` | admin | `shadow`/`live` |
| `EMAIL_ENABLED`, `VARIANT_A_ENABLED`, `VARIANT_B_ENABLED`, `ALLOW_UNCONFIRMED_STAGES` | admin | `yes`/`no` |
| `MAX_NEW_CYCLES_PER_DAY` (1–100), `MAX_SMS_PER_DAY` (1–150) | admin | integers |
| `SEND_DAYS` (subset of Mon–Sun), `SEND_START`/`SEND_END` (`HH:MM`, 09:00–20:00) | admin | |

## Pages

### 1. Marketing planner, `/marketing` (new sidebar item under the main group, for admins and operators; viewers see it read-only)

**Featured service by week**: one row per week for the current week and the next 7.

| Column | Contents |
|---|---|
| Week | "Dec 8 – Dec 14" |
| Service | Dropdown of bookable services (`service_catalog` where active, not private, family not null), grouped by category, showing the price |
| Theme | The angle, e.g. "Holiday glam" |
| Offer | Text and code |
| Terms | |
| Audience | All past clients / Recent clients (0–3 months) / Lapsed clients (3–12 months) |
| On | Active toggle |
| Actions | Save, Clear |

- Under each saved row, show "About **N** past clients fit this service". The count is the clients with a completed visit in the last 365 days, no future booking, not opted out of both channels, and `families_12m` overlapping `growth.family_audience.audience_families` of the service's family (`*` = everyone).
- Show a gentle warning when next week has no featured service: "No featured service for next week. Clients won't get a featured message that week; rebook and win-back messages continue."

**Win-back offer** card: the four operator settings, plus "Last checked in Shopify" with the result. That status comes from the latest `ops.events` warning or info row written by the service ([04](04-integrations.md#shopify-admin-graphql-consent-and-offer-codes-read-only)).

**Flow switches** card (admins only): the admin settings, each with a one-line explanation. `SEND_MODE` shows a confirm dialog: "Switch to live? Real texts and emails will be sent from the next send window."

### 2. Flow page, `/flows/rebook` (existing dynamic route; add an `isRebook` branch like the maintenance one)

1. **How it works**: one short sentence per step (sync → pick → write → check → send → track).
2. **Period KPIs** (7/30/90 days, compared with the previous period):
   - messages sent (SMS, email);
   - clients reached;
   - bookings within 21 days, with the **booking rate**;
   - booking value;
   - opt-outs;
   - waiting for review;
   - failed.
3. **Pipeline**:
   - clients by `flow_status`: eligible (recent / lapsed), in a cycle, resting, dormant, opted out, paused;
   - excluded, by reason: in wig maintenance, has a booking, staff/test, no-show.
4. **Needs your review** (needs_review messages): facts summary (name, last service, recommended service, price, offer), editable SMS, subject and body, and Approve / Discard buttons. Uses `rb_approve_message` and `rb_discard_message`.
5. **Coming up**: planned and ready messages for the next 3 days, with client first name, cycle type, service, touch and channels.
6. **Latest messages**: text, status, channel, and the decision reason in plain English, e.g. "Postponed: had an Instagram follow-up 2 days ago". Filters: mode (live / shadow), status.
7. **Clients**: a list with status tabs. Columns: name, last 4 of the phone, last service, last visit, variant, status, last message, booked since? A row action "Pause this client" calls `rb_pause_client`.
8. **Jobs**: the last run of each job (from `growth.runs`), and AI provider status (from `growth.ai_provider_state` plus the last 24 h of `growth.ai_calls`: calls, failures, provider used).

The page must render when the flow has **no n8n workflows**. This flow is a Python service, so `ops.workflows` has no rows for it: show the Jobs card instead of the workflow list.

### 3. Analytics, `/analytics?area=rebook` (add a third option to the existing `area` switch)

- Booking rate and value by **variant** (recent / win-back), **cycle type** (rebook / featured / win-back), **last service family**, **featured week**, and **converting touch** (booked after touch 1 vs touch 2).
- Messages per day (stacked SMS / email) with bookings per day.
- Why messages waited or were skipped: reasons grouped in plain language, from `messages.decision->>'rule'`.
- Opt-out rate per 100 SMS.
- AI: drafts that passed the first time, needed a rewrite, or needed review; provider mix (Codex vs fallback).

### 4. Overview card and health

- **Overview card** "Salon rebooking": sent in the last 7 days, booked in the last 7 days, due today, waiting for review.
- **Health checks** in `status.ts` for flow `rebook`. While `ops.flows.live = false`, issues show as "not live" instead of red, like the other flows.

| Check | Green | Warning | Red |
|---|---|---|---|
| Visit sync | `sync_visits` ok within 2 h | ok within 6 h | older, or the last 2 runs failed |
| Daily plan | ran ok today by 10:00 LA (send days) | ran late | not run by 12:00 |
| Sending | a `send` run in the last 30 min during the window | | none for 2 h in the window |
| AI | Codex up | fallback in use | all providers down for more than 6 h |
| Failed sends (7 days) | 0 | 1–3 | more than 3 |
| Waiting for review | 0 | more than 0 | more than 0 for longer than 48 h |
| Featured plan | next week set | next week empty on Thu–Sun | |
| Win-back code | valid, or the offer is off | invalid code with the offer on | |

- **Labels** (`labels.ts`, `FLOW_EVENT.rebook`): `sent` "Rebooking message sent", `shadow` "Rebooking draft (test mode)", `postponed` "Rebooking message postponed", `skipped` "Rebooking message skipped", `needs_review` "Rebooking draft needs review", `booked` "Client booked after a message", `failed` "Rebooking message failed", `set_week` "Featured service planned", `approve` "Rebooking draft approved".

## Tests for package D

- `npm run typecheck` passes.
- Every new SQL query runs as `hq_dash_app` on a database with migrations 001 and 002 applied and sample rows (provide a seed SQL in the service repo: `tests/seed_dashboard.sql`, fake data only).
- Actions refuse viewers.
- The planner refuses past weeks and private services, with a readable message.

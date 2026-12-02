# 05 · Contact policy (who, when, how often)

This decides whether a message is allowed. It belongs in `core/policy.py`, and later flows will use it too.

- **Pure core:** one function takes a `PolicyInput` (everything already read) and returns a `Decision`. No I/O inside, so every rule can be unit tested.
- **Separate loader:** a different function gathers the `PolicyInput` from the APIs and the DB.

```python
Decision(action: 'send' | 'postpone' | 'skip' | 'stop_cycle' | 'opt_out',
         sms_ok: bool, email_ok: bool, postpone_until: datetime | None,
         reason: str,              # plain English, shown on the dashboard
         rule: str,                # rule id below, e.g. 'P12'
         checks: dict)             # every count / flag that was read, stored in messages.decision
```

The policy runs **twice**:
1. **At plan time**, on every candidate, so the AI isn't spent on people who can't be messaged.
2. **Just in time**, right before every send. This one decides.

Rules are evaluated **in the order below**, and the first one that applies wins. Every rule needs at least one test that triggers it, and one that shows it doesn't trigger at the boundary (for example 6 vs 7 days).

## A. Never contact (no cycle; an open cycle is stopped)

| Rule | Condition | Result |
|---|---|---|
| P1 | `clients.excluded`. Set by sync when any of these is true: an email ends in `@hairqueenla.com` or `@hairqueenla.online`; any visit has the label `MODEL`; the phone or email is in setting `EXCLUDE_CONTACTS` (comma list) | skip, reason "staff / test / model" |
| P2 | `flow_status = 'paused'` (set by the dashboard) | skip |
| P3 | A **future booking** exists: an upcoming non-cancelled Acuity appointment for the phone or email. At send time this is checked **live** (04) | stop cycle. Reason "has a booking on Tue Dec 9". If the booking was created after this cycle's touch 1 was sent, `track` records it as `booked` |
| P4 | **Wig maintenance flow owns them**: `public.maint_clients` has a row matching the phone (`client_key` or `phone_e164`) or the email (case-insensitive) with `status = 'active'`, **or** `public.maint_sends` has `outcome='sent'` for that phone (`client_key = E.164`) in the last `MAINT_QUIET_DAYS` (30) | skip, reason "in wig maintenance reminders" |
| P5 | Both channels unusable: SMS opted out or no phone, **and** email opted out, no email, or email disabled | skip (or `opt_out` when caused by an opt-out) |
| P6 | Last appointment was a **no-show** in the last `NO_SHOW_QUIET_DAYS` (90) | skip |
| P7 | Last completed visit is more than `WINBACK_MAX_DAYS` (365) ago, or there's no completed visit | skip (not in any segment) |

## B. Not now (postpone)

| Rule | Condition | Postpone |
|---|---|---|
| P8 | An appointment was **cancelled** in the last `RECENT_CANCEL_DAYS` (7) | until cancel date + 7 days |
| P9 | **Open team issue**, any of:<br>• an `ops.events` row with `code='handover'`, `needs_action`, unresolved, from the last 30 days, whose `subject_id` = their GHL contact id or `data->>'email'`/`data->>'from_email'` = their email;<br>• a `public.email_reply_state` row for their email with `status IN ('handover','pending','processing','drafted')` and `updated_at` in the last 30 days | 3 days |
| P10 | **Instagram follow-up active** for their GHL contact id (`ig_followup_state`): `status IN ('pending','processing')`, **or** `followup_sent_at` in the last 3 days, **or** `status IN ('scheduled','sent')` with `next_followup_at` in the next 3 days | 2 days |
| P11 | **Any message from us in the last 24 h**, any of:<br>• a GHL outbound message (any type except `ACTIVITY`, `NO_SHOW` or `CALL`);<br>• an `ig_followup_sends` row whose address = SHA-256 of the phone, or = their email, or whose contact_id = their GHL id;<br>• a `maint_sends` row with `outcome='sent'` | 1 day |
| P12 | **Another flow messaged them in the last `OTHER_FLOW_GAP_DAYS` (3)**: an IG follow-up or a maintenance message (`ig_followup_sends` rows not starting with `rebook:`, or `maint_sends` sent) | until 3 days after that message |
| P13 | **SMS limit: 2 per 7 days (owner rule).** The SMS sent in the last 7 days count, from two sources (see the note below):<br>• SMS sent through GHL (outbound `TYPE_SMS`);<br>• `ig_followup_sends` SMS rows whose `contact_id` does **not** start with `maint:` or `rebook:`.<br>If the count is 2 or more, **and this touch includes an SMS** | 1 day |
| P14 | A read failed (GHL, Acuity, our DB), or Shopify consent is older than 14 days and Shopify can't be read | 1 day |
| P15 | Outside the send window or send days, or a daily cap is reached | next window; this isn't logged as a postpone event |

**Note on P13:** maintenance and rebook SMS are sent through GHL, so they already appear in GHL's history; counting their ledger rows too would count them twice. IG follow-up SMS go through Klaviyo and appear only in the ledger. The same rule is in the maintenance flow.

**Give up after too many postpones:**
- Touch 1 postponed in total more than `MAX_POSTPONE_DAYS` (10) after `planned_for`: the message is `skipped`, the cycle `discarded`, and the client goes back to `eligible`. They can be picked again after 7 days.
- Touch 2 postponed more than 4 days: `skipped`; the cycle ends normally.

## C. Channel choice (after A and B pass)

| Channel | Allowed when **all** of these hold |
|---|---|
| **SMS** | • a valid phone (US E.164, or international with `ALLOW_INTL_SMS=yes`)<br>• `sms_state != 'opted_out'`<br>• not in `growth.suppressions` (sms or all)<br>• GHL: not `dnd`, and `dndSettings.SMS.status` not `active`/`permanent`<br>• Shopify SMS state not `UNSUBSCRIBED` |
| **Email** | • `EMAIL_ENABLED=yes`, and `REACHINBOX_CAMPAIGN_ID` is set<br>• a syntactically valid email<br>• not suppressed<br>• Shopify email state not `UNSUBSCRIBED`<br>• GHL `dndSettings.Email.status` not `active`/`permanent`<br>• no `email_reply_state` row for the address with `status='unsubscribed'`<br>• **no IG follow-up email to this address in the last 3 days** (`ig_followup_sends` channel `email`) |

- **Touch 1** = every allowed channel; at least one is required, else P5.
- **Touch 2** = SMS if allowed, else email.

**Opt-outs:**
- An opt-out found at send time (GHL DND, Shopify UNSUBSCRIBED) sets `clients.sms_state` / `email_state` = `opted_out` permanently, and writes an `outcome/opted_out` event.
- A later "re-subscribe" is **not** handled automatically. The ops agent can reset a client by hand.

## D. Flow-level frequency

| Rule | |
|---|---|
| F1 | At most **one open cycle** per client (live). A unique index enforces it. |
| F2 | After a cycle ends (booked, no response, stopped): **`REST_DAYS` (30)** with no messages from this flow (`flow_status='resting'`, `rest_until`). |
| F3 | Featured cycles: at most one per `FEATURED_MIN_GAP_DAYS` (21) per client (`last_featured_at`). |
| F4 | **`MAX_CYCLES_PER_180D` (3)** cycles without a booking in 180 days → `dormant` for `DORMANT_DAYS` (180). A booking resets the count. |
| F5 | **Touch 2 is cancelled** if the client replied to touch 1. Check this in GHL: an **inbound** message after touch 1's `sent_at`. The team handles the reply in GHL. Record it as `skipped`, reason "client replied". |
| F6 | Hard daily throttles: `MAX_NEW_CYCLES_PER_DAY` (40), `MAX_SMS_PER_DAY` (60), `MAX_SENDS_PER_TICK` (8). |

## E. Freshness check before sending

Before sending a `ready` message, re-read the catalog, the weekly focus and the offer validity. If the service price, the service name, the link, the offer code's validity or the week's focus **changed** since drafting, the message goes back to `planned` and is redrafted at the next plan run. Old facts are never sent.

## Planner priority (new cycles, each day)

1. **Rebook** (variant A, service due; see [06](06-service-rules.md)). Most overdue first, but only while still within 90 days of the visit.
2. **Win-back** (variant B, never had a win-back cycle, or the last one was more than 180 days ago). Most recent lapse first; ties go to higher `spend_12m`.
3. **Featured** (the week's focus exists, and its family is relevant to the client: [06](06-service-rules.md) affinity). Variant A clients who aren't due, and variant B clients who already had their win-back; ordered by `spend_12m` descending.

Stop when `MAX_NEW_CYCLES_PER_DAY` is reached. Touch-2 messages don't count toward this cap.

## Reference SQL

This is what the live maintenance flow runs per client. Write the equivalent, extended with the `rebook:` exclusion and the maintenance-sends part. Parameters: `$1` phone E.164, `$2` email, `$3` GHL contact id, `$4` recent-IG days (3), `$5` open-issue days (30).

```sql
SELECT
  (SELECT count(*) FROM ig_followup_sends s WHERE s.channel = 'sms'
      AND s.contact_id NOT LIKE 'maint:%' AND s.contact_id NOT LIKE 'rebook:%'
      AND s.sent_at > now() - interval '7 days'
      AND s.address = encode(sha256(convert_to($1, 'UTF8')), 'hex'))::int AS ledger_sms_7d,
  (SELECT count(*) FROM ig_followup_sends s WHERE s.sent_at > now() - interval '24 hours'
      AND (s.address = encode(sha256(convert_to($1, 'UTF8')), 'hex')
           OR (nullif($2, '') IS NOT NULL AND s.address = lower($2))
           OR (nullif($3, '') IS NOT NULL AND s.contact_id = $3)))::int AS ours_24h,
  (SELECT max(s.sent_at) FROM ig_followup_sends s WHERE s.contact_id NOT LIKE 'rebook:%'
      AND (s.address = encode(sha256(convert_to($1, 'UTF8')), 'hex') OR (nullif($2, '') IS NOT NULL AND s.address = lower($2)))) AS other_flow_last,
  (SELECT max(m.created_at) FROM maint_sends m WHERE m.outcome = 'sent' AND m.client_key = $1) AS maint_last_sent,
  (SELECT count(*) FROM ig_followup_sends s WHERE s.channel = 'email' AND nullif($2, '') IS NOT NULL AND s.address = lower($2)
      AND s.sent_at > now() - make_interval(days => $4::int))::int AS ig_email_recent,
  (SELECT count(*) FROM ig_followup_state st WHERE nullif($3, '') IS NOT NULL AND st.contact_id = $3
      AND (st.followup_sent_at > now() - make_interval(days => $4::int)
           OR (st.status IN ('scheduled', 'sent') AND st.next_followup_at BETWEEN now() AND now() + make_interval(days => $4::int))
           OR st.status IN ('pending', 'processing')))::int AS ig_active,
  (SELECT count(*) FROM ops.events e WHERE e.code = 'handover' AND e.needs_action AND e.resolved_at IS NULL
      AND e.occurred_at > now() - make_interval(days => $5::int)
      AND ((nullif($3, '') IS NOT NULL AND e.subject_id = $3)
           OR (nullif($2, '') IS NOT NULL AND lower(coalesce(e.data->>'email', e.data->>'from_email', '')) = lower($2))))::int
  + (SELECT count(*) FROM email_reply_state r WHERE nullif($2, '') IS NOT NULL AND lower(r.lead_email) = lower($2)
      AND r.status IN ('handover', 'pending', 'processing', 'drafted') AND r.updated_at > now() - make_interval(days => $5::int))::int AS open_issue,
  (SELECT count(*) FROM email_reply_state r WHERE nullif($2, '') IS NOT NULL AND lower(r.lead_email) = lower($2)
      AND r.status = 'unsubscribed')::int AS email_unsubscribed,
  (SELECT count(*) FROM maint_clients mc WHERE mc.status = 'active'
      AND (mc.client_key = $1 OR mc.phone_e164 = $1 OR (nullif($2, '') IS NOT NULL AND lower(mc.email) = lower($2))))::int AS maint_active;
```

`ig_followup_state.status` also has the values `scheduled` and `sent`. The table has more columns than in the 2026-11-20 DDL; `next_followup_at` exists.

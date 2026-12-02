# 01 · Business scope

## The business

Hair Queen LA sells hair (wigs, bundles, extensions) online and in a Los Angeles store, and runs a salon (Hollywood) that is booked through **Acuity Scheduling**.

- **SMS:** sent through **GoHighLevel (GHL)**. STOP replies set the contact's do-not-disturb (DND) in GHL.
- **Email:** sent through **ReachInbox** campaigns. The campaign template adds the sign-off, address and unsubscribe line.
- **Salon payments:** rung up in **Shopify POS**, so Shopify discount codes work for salon services.

### What the salon data shows (Acuity, Dec 2025 – Nov 2026)

- **About 1,090 completed appointments** and 357 cancelled. Most frequent services:

  | Service | Bookings |
  |---|---|
  | Wig Install | 324 |
  | Traditional Sew-In | 144 |
  | Wig Maintenance | 75 |
  | Closure Sew-In | 53 |
  | Sew-In Maintenance | 43 |
  | Glueless Wig Install | 37 |
  | Quick Weave | 31 |
  | Wig Install & Makeup Combo, K-Tips, Tape-Ins (each) | 22 |

  Ponytails, silk press, makeup, microlinks and others are booked less often. The color services are set to **private** in Acuity.
- **Clients:** 724 clients. **544 came only once.**
- **Days to the next visit (repeat clients, median):**

  | Last service | Median days to next visit | Usually comes back for |
  |---|---|---|
  | Wig install | 20 | another install, or wig maintenance |
  | Sew-in | 49 | another sew-in, or sew-in maintenance |
  | Sew-in maintenance | 27 | |
  | Extensions | 35–56 | |

- **Clients with no future booking, by last visit:**

  | Last visit | Clients | With a phone | With an email |
  |---|---|---|---|
  | 0–3 months ago | 216 | 211 | 179 |
  | 3–6 months ago | 165 | | |
  | 6–9 months ago | 144 | | |
  | 9–12 months ago | 192 | | |

## Goal

**More salon bookings from past clients**, with messages that feel personal and relevant, without over-messaging anyone and without contradicting the other automations.

Success measures, shown on the dashboard:
- the share of messaged clients who **book within 21 days** (the attribution window);
- booking value;
- opt-out rate, which must stay low.

## Owner decisions (2026-12-02)

| # | Decision |
|---|---|
| D1 | **Two variants.** A "recent" = last completed visit 0–90 days ago. B "win-back" = 91–365 days ago, which **includes the 3–6 month group**. More than 365 days: not contacted. |
| D2 | **SMS consent: same rule as the existing maintenance flow.** Text every past client with a phone **unless** they opted out anywhere (GHL DND, Shopify SMS state `UNSUBSCRIBED`, our suppression list). Every SMS ends with "Reply STOP to end". The owner accepts the TCPA risk of texting without recorded consent. |
| D3 | **Weekly featured service is set on the HQ Ops Dashboard**, on a planner page: one row per week, filled 3–4 weeks ahead. |
| D4 | **Cadence: 2 touches per cycle, then rest.** Touch 1 = SMS + email. Touch 2, 6 days later if they haven't booked, is one short SMS (email if there's no SMS). Then **no messages from this flow for 30 days**. A weekly-featured message goes to a person at most once every 21 days. |
| D5 | **Offers.** Variant A gets **no discount**: a nudge, plus the weekly featured offer if one is set. Variant B gets a fixed **welcome-back offer** that the owner sets on the dashboard (amount, Shopify code, terms). |
| D6 | **Go-live:** about 5 days in shadow mode (drafts saved and shown on the dashboard, nothing sent). The ops agent reviews quality, the owner approves a sample, then `SEND_MODE=live`. |
| D7 | **No stylist names** in messages. |
| D8 | **AI = ChatGPT Codex CLI** on the owner's **ChatGPT Plus** login, with a **Google CLI as fallback** (Antigravity if it has a headless mode, otherwise Gemini CLI). No pay-per-token AI APIs. |
| D9 | **Never contact** anyone who: already has a future booking; is in the wig-maintenance reminder flow; or got any other message from our systems recently ([05](05-contact-policy.md)). |

Ops-agent decisions, made for safety and changeable in config:
- **The wig family belongs to the maintenance flow.** Variant A never sends wig rebook messages (the maintenance flow already reminds wig clients every 2 weeks). Wig clients can get win-back (B) or featured messages only when they are not active in the maintenance flow and haven't had a maintenance message for 30 days.
- **Max 3 cycles without a booking in 180 days**; then the client is `dormant` for 180 days.
- **Skipped:** clients whose last appointment was a no-show in the last 90 days, and clients who cancelled an appointment in the last 7 days (they may rebook themselves; postponed 7 days).
- **Send days:** Tuesday to Saturday, 10:30–18:00 Los Angeles time. **Cap:** at most 40 new cycles per day, so the first backlog of about 600 clients is spread over 2–3 weeks.
- **English only.**

## Cycles and touches

A **cycle** is one attempt to get one client to book, with one recommended service. Each cycle has a type:

| Cycle type | Who | Recommended service | Offer | Touches |
|---|---|---|---|---|
| `rebook` | Variant A, when their service is due ([06](06-service-rules.md) stages) | The stage's service (e.g. Sew-In Maintenance), live name/price/link from Acuity | Weekly featured offer only, and only if the featured service **is** the recommended service | 2 |
| `featured` | Variant A not due yet, or variant B after their win-back cycle, when this week's featured service is **relevant** to them ([06](06-service-rules.md) affinity) | This week's featured service | The week's offer, if set | 1 |
| `winback` | Variant B (first contact from this flow) | The week's featured service if relevant to them, else their family's main service | Welcome-back offer (D5), if configured and valid | 2 |

Life of a client in this flow:

```
eligible ──(planner picks, within daily cap)──> in_cycle: touch 1 (SMS+email) ──6 days──> touch 2 (SMS or email)
    ^                                              │ booked (new Acuity booking created after touch 1)
    │                                              v
    └──── resting (30 days) <──── cycle ends: booked | no_response | stopped (opt-out, policy)
           after 3 cycles without booking in 180 days: dormant (180 days)
```

- A **new booking** (an Acuity appointment created after touch 1 was sent, not cancelled) ends the cycle as `booked`, and nothing more is sent. The client is then outside every segment, because they have a future booking. After the visit they re-enter Variant A naturally.
- An **opt-out** (GHL DND, Shopify `UNSUBSCRIBED`, suppression) stops everything permanently for that channel.

## What a good message is

- **About the client:** greets them by first name if we have a clean one. It names **what they had** ("your sew-in", "your silk press") and **how long ago** ("about 5 weeks"), and recommends **one** service with its real price and booking link.
- **Short and warm,** written like a person at the salon would text a regular. No hype, no ALL CAPS, no emoji in SMS, no guilt ("we miss you!!!").
- **Only true facts.** No invented discounts, deadlines, stylists, product claims or results. "Openings this week" only if Acuity showed openings ([07](07-ai-writing.md)).
- **SMS:** starts with `Hair Queen LA:`, ends with `Reply STOP to end`, at most 2 segments (306 GSM-7 characters) including the link.
- **Email:** subject of at most 60 characters, body of 50–120 words, no sign-off.
- **Variety:** messages to different clients should not read identically. The AI varies wording within the rules.

Examples are in [07](07-ai-writing.md#examples).

## Out of scope for v1

- Instagram DMs. Instagram only allows messages within 24 h of the client's last message.
- Spanish or other languages.
- Booking on the client's behalf.
- Answering replies:
  - SMS replies land in the GHL inbox for the team.
  - Email replies land in ReachInbox, where the existing n8n email reply agent drafts answers.
- Online-store customers who never visited the salon. A later flow will cover them, in the same repo.

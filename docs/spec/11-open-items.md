# 11 · Open items

The build does **not** wait for any of these. Each one is a setting, a config value, or a deploy step with a safe default.

## Owner (before go-live, not before the build)

| # | Item | Default until then |
|---|---|---|
| O1 | **Confirm the rebook timings** in [06](06-service-rules.md#proposed-timings-owner-to-confirm-also-in-11). Also: which maintenance service fits **microlinks / hybrid / Brazilian knots**? | Stages are unconfirmed: used in shadow, not in live |
| O2 | **Win-back offer:** amount, a Shopify discount code (like WIGCARE50, usable in the salon POS), terms. Set them on the dashboard | No offer: win-back messages go without one |
| O3 | **Create the ReachInbox campaign "HQ Salon Rebooking"** by duplicating 163466, add one test lead, publish, and send the ID | SMS only (`REACHINBOX_CAMPAIGN_ID=SET_ME`) |
| O4 | **Send days and hours** (default Tue–Sat 10:30–18:00 LA). Which days is the salon open? | the default |
| O5 | **Featured services** for the first 4 weeks (dashboard planner) | no featured messages |
| O6 | **Codex login** on the server with the ChatGPT Plus account (device-code sign-in, about 2 minutes), and a **Google login** for the fallback | flow waits (`waiting_ai`) |
| O7 | Approve about 20 shadow messages on the dashboard | stays in shadow |
| O8 | Current **stylist names** to block (the default list comes from booking notes) | the default list |

## Ops agent (on receiving the repo)

| # | Item |
|---|---|
| A1 | Review the code against this pack, run the tests and the dry run, and fix gaps. |
| A2 | Update the maintenance flow (n8n `mt-send` *Our Recent Messages*): exclude `rebook:%` from `ig_sms_7d`, as it already excludes `maint:%`. Rebook SMS are already counted through GHL; without this they're counted twice, which is safe but over-strict. Also make the maintenance flow skip clients in an active rebook cycle, by reading `growth.cycles` (needs a SELECT grant to `hq_n8n`). |
| A3 | Check the IG follow-up 2C SMS limit query treats `rebook:` ledger rows the same way. |
| A4 | Replies to the new ReachInbox campaign reach the n8n email reply agent (Anthropic API credits, draft mode). Volume should be small. If credits are tight, add the campaign to the agent's ignore list and let the team reply in ReachInbox. |
| A5 | Create the `.env` from the existing n8n credentials, the `hq_growth` DB password, the compose service, and the backups. |
| A6 | Dashboard package D, if the builder didn't do it. |
| A7 | Documentation in the `hqla-vps` repo: HANDOVER.md, the flow registry (`n8n/docs/00-flow-registry.md`), change logs. |

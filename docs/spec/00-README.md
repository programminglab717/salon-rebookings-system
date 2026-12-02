# Salon Rebooking: build pack

Version 1.0, 2026-12-02. Written by the ops agent that runs Hair Queen LA's existing automations (n8n, the HQ Ops Dashboard, and the VPS). It is meant for the agent that will **build** the system. After the build, the repo goes back to the ops agent, who reviews it, connects it to the live accounts and deploys it.

## What you are building

You are building a Python service, **`hq-growth`**. It runs in Docker on the existing VPS and sends personalised SMS and emails to the salon's **past clients** to get them to book again.

- **Variant A, "recent":** the client's last completed salon visit was 0–90 days ago. They get a nudge when their service is due again, for example a Sew-In Maintenance about 3 weeks after a sew-in.
- **Variant B, "win-back":** the last visit was 91–365 days ago and the client has not booked since. They get a welcome-back message with an offer.
- **Weekly featured service:** each week the owner features one service on the dashboard. Clients for whom that service makes sense may get a message about it.
- **AI** writes the wording. It runs through the **ChatGPT Codex CLI** using the owner's ChatGPT Plus login, so there is no API billing. A Google CLI is the fallback. Code decides who gets a message, which service, which price, which link and which offer; the AI only writes the words.
- **The same repo will host later marketing flows.** Build the shared parts (contact policy, send ledger, AI runner, API clients) as reusable modules, not as rebooking-only code.

## Read in this order

| File | What it covers |
|---|---|
| [01-business-scope.md](01-business-scope.md) | Goals, owner decisions, segments, cycles, offers, what a good message is |
| [02-architecture.md](02-architecture.md) | Repo layout, runtime, jobs, LangGraph writing graph, AI runner (Codex + fallback) |
| [03-database.md](03-database.md) + [migrations/001_growth_schema.sql](migrations/001_growth_schema.sql) | Schema `growth`, the shared tables you read and write, roles and grants |
| [04-integrations.md](04-integrations.md) | Acuity, GoHighLevel, ReachInbox and Shopify: exact calls and response shapes |
| [05-contact-policy.md](05-contact-policy.md) | Who may be contacted, when and how often, across every flow. **The most important file.** |
| [06-service-rules.md](06-service-rules.md) + [config/service_rules.yaml](config/service_rules.yaml) | Service families, when each is due again, what to recommend |
| [07-ai-writing.md](07-ai-writing.md) | Facts given to the AI, prompts, JSON schemas, validation, examples |
| [08-dashboard.md](08-dashboard.md) | Weekly planner page, flow page, analytics, health (Next.js dashboard) |
| [09-testing-and-acceptance.md](09-testing-and-acceptance.md) | Tests, fixtures, dry run, shadow mode, definition of done |
| [10-deployment.md](10-deployment.md) | Dockerfile, compose service, env vars, CLI logins (the ops agent runs it) |
| [11-open-items.md](11-open-items.md) | Values the owner still has to give. Build with the defaults; they are all config |

`fixtures/` holds the real Acuity appointment types and about 480 real appointments of 300 clients, **anonymised**: fake names, `555` phones and `example.com` emails; notes and form answers removed. Dates, services, prices, cancellations and no-shows are real, so segment and timing logic can be tested against realistic data.

## Hard rules for the builder

1. **Never send anything without `SEND_MODE=live`.** The default is `shadow`: everything runs and is saved, but nothing goes to GHL or ReachInbox. In tests, the HTTP clients for sending are fakes.
2. **No live credentials are available to you, and you need none.** Use the fakes and fixtures. The ops agent connects the real accounts.
3. **Code decides facts; the AI writes words.** Prices, links, offer codes, dates and service names come from code. A draft that contains anything not in its facts is rejected ([07](07-ai-writing.md)).
4. **Every contact-policy check in [05](05-contact-policy.md) must be in code, with a unit test.** If a source can't be read (API error), the client is **postponed**, never treated as "no history".
5. **No retries on a send call** (SMS or email add-lead). A timeout must not cause a double text. Retries are fine on reads.
6. **Do not print or log** full phone numbers, emails, tokens or message bodies at INFO level. Use the last 4 digits of the phone. Message bodies go to the database, not to stdout.
7. **Pin every dependency version** (Python packages, the npm CLIs, the base image).
8. If something in this pack is ambiguous, **pick the safer option** (fewer messages, no send) and list it in `docs/BUILD_NOTES.md`. That file goes back to the ops agent with the repo.

## Deliverables

- [ ] The repo `hq-growth` as described in [02](02-architecture.md), with `README.md`, `docs/RUNBOOK.md` (how to run each job by hand, pause, change settings) and `docs/BUILD_NOTES.md` (decisions, deviations, anything unverified).
- [ ] `migrations/001_growth_schema.sql`, starting from the draft in this pack. You may extend it; list the changes in BUILD_NOTES.
- [ ] Tests passing: `pytest -q`. Also `python -m hqgrowth dry-run --fixtures` produces a readable report of who would get what and why ([09](09-testing-and-acceptance.md)).
- [ ] The Dockerfile builds; `docker compose run --rm hq_growth python -m hqgrowth selfcheck` passes with fakes.
- [ ] Dashboard work (work package D in [08](08-dashboard.md)), **only if** you were also given the `dashboard/` folder of the `hqla-vps` repo. Otherwise leave it; the ops agent does it.

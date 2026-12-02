# 09 · Testing and acceptance

## Test data

- `fixtures/acuity_appointment_types.json`: the real 50 Acuity services.
- `fixtures/acuity_appointments_anonymized.json`: 481 real appointments of 300 clients (Dec 2025 – Nov 2026, plus a few future bookings after Dec 2, 2026), anonymised. It includes cancelled appointments, "No Show" labels, one `MODEL` label if present, clients without an email (every 6th) and clients without a phone (every 23rd).
- **Freeze "now" at `2026-12-02T18:00:00Z`** in tests (10:00 LA, a Wednesday) unless a test needs another time.
- Make your own small fakes for GHL (contacts, DND, conversations, messages), ReachInbox (404 vs found lead), Shopify (consent states, discount status), and the other flows' tables (seed SQL: `maint_clients`, `maint_sends`, `ig_followup_state`, `ig_followup_sends`, `email_reply_state`, `ops.events`). Use the column lists in [03](03-database.md) and [05](05-contact-policy.md).
- **Postgres for tests:** a disposable container (`postgres:16-alpine`) via `docker compose -f compose.test.yml`, or `pytest-postgresql`. Create minimal versions of the external tables (`public.*`, `ops.events`, `ops.trace`, `ops.flows`) in `tests/sql/external_tables.sql`, then run the migrations.

## Unit tests (minimum)

| Area | Must prove |
|---|---|
| identity | Phone normalisation cases ([03](03-database.md)), the email fallback key, merging an email-only visit into a phone client, name cleaning (`"KIARA"` → Kiara, `"k"` → null, `"Test"` → null, `"Mary-Jane"` kept) |
| sync | Visit status mapping (cancelled, the No Show label, upcoming, completed); the `clients` rebuild keeps flow-state columns; retired types mapped by pattern; unknown type → family NULL plus one warning |
| segment | Variant bounds (90/91, 365/366 days); stage selection at each boundary; `same` / `last_in_family` / `next_install` resolution; wig family never gets a `rebook`; non-bookable service → not due; win-back service choice (featured relevant / main / fallback) |
| policy | **Every rule P1–P15 and F1–F6**, triggered and not triggered at the boundary; read failure → postpone; P13 counting doesn't double-count `maint:`/`rebook:` ledger rows; channel choice for touch 1 and touch 2; give-up after the postpone limit |
| plan | Priority order; the daily cap; touch-2 creation 6 days after a sent touch 1, cancelled if booked or replied; at most one open cycle; shadow cycles ignored for eligibility once live |
| validate | Each check S1–S4, A1–A5, E1–E3, T2 with a pass and a fail example (use the "not allowed" table in [07](07-ai-writing.md)) |
| graph | Pass first time; fail validate → rewrite → pass; fail twice → `needs_review`; a malformed batch is split; all providers down → `waiting_ai`; output with missing ids |
| runner | The provider chain, cooldown on a usage limit, schema enforcement, timeout, "never a paid API" (no such provider exists) |
| send | Shadow never calls send fakes; live sends SMS then email; the email error path; DND at upsert → opted_out; no retry on a send timeout (status `failed`, error text); ledger row written for SMS only; the freshness check redrafts |
| track | Booking created after touch 1 within 21 days → `booked` with value; booking before touch 1 → `stopped` (has booking); end of window → `no_response`, rest 30 days; 3 cycles → dormant |

## Dry run (the main hand-off check)

`python -m hqgrowth dry-run --fixtures --now 2026-12-02T18:00:00Z --ai fake|codex [--limit 30]` runs sync → segment → policy → plan → graph against the fixtures and fakes. It writes `out/dry_run_report.md`:

- **Counts:** clients per variant and status; excluded by rule; due by family and stage; how many new cycles would start today (with the cap).
- **For 30 sample messages:** the facts (no PII beyond the fake first name), the SMS and email, the validation result, the review verdict, and the policy reason.
- **AI stats:** calls, failures, rewrites, needs_review.

With `--ai codex`, the builder can try real wording if they have a Codex login locally. That's optional; the fake AI must also make the report.

## Acceptance (definition of done for the builder)

- [ ] `pytest -q` is green. Coverage of `core/policy.py`, `flows/rebook/validate.py`, `segment.py` and `plan.py` is at least 90%.
- [ ] The dry-run report exists, and its numbers look plausible against [01](01-business-scope.md). Expect roughly a third of recent clients to be wig clients and therefore excluded from rebook.
- [ ] No code path can send in `SEND_MODE=shadow` (a test asserts the real send methods are never called).
- [ ] No full phone number, email or token appears in logs (a test captures the logs of a full dry run and greps them).
- [ ] `docker build` works. `python -m hqgrowth selfcheck` checks the DB connection, migrations applied, settings loaded, each CLI found on PATH (`codex --version`, `gemini --version`), and each API reachable (a `--fake` flag skips the network).
- [ ] `docs/RUNBOOK.md` covers: start/stop, running one job, switching shadow/live, pausing one client, adding a suppression, re-logging in the Codex and Gemini CLIs, reading the logs.
- [ ] `docs/BUILD_NOTES.md` lists the verified CLI flags and versions, every assumption, and anything in this pack that you changed.

## Go-live (done by the ops agent, not the builder)

1. Apply the migrations (backup first) and deploy in **shadow**. The Codex and Gemini logins are done on the server.
2. **Shadow week** (about 5 days):
   - The ops agent reviews every draft daily: accuracy, tone, relevance, policy reasons. It tunes the prompts and `service_rules.yaml`.
   - The owner approves a sample of about 20 messages on the dashboard.
3. The owner confirms the timings ([11](11-open-items.md)), sets the win-back offer and the first 4 featured weeks, and the ReachInbox campaign is created.
4. `SEND_MODE=live` with `MAX_NEW_CYCLES_PER_DAY=15` for the first 3 days. Check opt-outs and replies, then go to 40.

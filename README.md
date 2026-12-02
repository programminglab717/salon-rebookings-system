# hq-growth

Python service that sends personalised SMS (GoHighLevel) and emails (ReachInbox) to Hair Queen LA's **past salon
clients** to get them to book again. It runs as one Docker container (`hq_growth`) next to the existing
`hqla-stack` services on the VPS and keeps its state in schema `growth` of `hq_automations`.

- **Variant A, "recent"** (last completed visit 0–90 days ago): a nudge when their service is due again
  (`config/service_rules.yaml`).
- **Variant B, "win-back"** (91–365 days): a welcome-back message, with the owner's offer if one is set.
- **Weekly featured service** (set on the dashboard): for clients it is relevant to.
- **AI writes the words** (Codex CLI on the owner's ChatGPT Plus login, Gemini CLI as fallback). **Code decides the
  facts**: who, which service, price, link, offer. Every draft is checked by code and by a second AI review.
- **Default is `SEND_MODE=shadow`**: everything runs and is saved, nothing is sent.

The build pack this was built from is in [`docs/spec/`](docs/spec/00-README.md). How to operate it:
[`docs/RUNBOOK.md`](docs/RUNBOOK.md). Decisions, deviations and anything unverified:
[`docs/BUILD_NOTES.md`](docs/BUILD_NOTES.md).

## Layout

```
src/hqgrowth/
  __main__.py      CLI: scheduler | job <name> | dry-run | selfcheck | explain <client_key>
  settings.py      defaults YAML -> env -> growth.settings (typed; SEND_MODE env is the floor)
  jobs.py          job runner: advisory locks, growth.runs heartbeat, failure events
  scheduler.py     APScheduler (LA time)
  db.py, log.py    psycopg 3 helpers; logging with PII masking
  clients/         Acuity, GHL, ReachInbox, Shopify (reads retry, sends never) + in-memory fakes
  core/            SHARED by every future flow: identity, contact policy, ledger, events, locks, send window
  ai/              runner (provider chain, cooldowns, schema validation), CLI providers, prompts, schemas
  flows/rebook/    catalog, sync, segment, plan, facts, graph (LangGraph), validate, send, track, dry_run
config/            settings.defaults.yaml, service_rules.yaml, seasons.yaml
migrations/        001_growth_schema.sql, 002_growth_dashboard.sql
tests/             pytest suite, fixtures (anonymised Acuity data), external-table stubs, dashboard seed
```

`core/` and `clients/` never import from `flows/`; a later flow (e.g. `flows/store_winback/`) reuses them.

## Quick start (development)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.lock && pip install --no-deps -e .
pytest -q                                   # needs PostgreSQL 16: see "Tests" below
python -m hqgrowth dry-run --fixtures       # -> out/dry_run_report.md (no DB, no network)
```

### Tests

The DB tests need a disposable PostgreSQL 16. Either:

```bash
docker compose -f compose.test.yml up -d
TEST_DATABASE_URL=postgresql://postgres:test@localhost:55432/postgres pytest -q
docker compose -f compose.test.yml down -v
```

or have the `postgresql-16` binaries installed (`/usr/lib/postgresql/16/bin`): the suite then starts a throwaway
cluster itself. The tests create a database named `hq_automations` on that server, apply
`tests/sql/external_tables.sql` (stand-ins for the other flows' tables) and both migrations, and run the service
code as the `hq_growth` role, so the grants are tested too. Without either, the DB tests are skipped.

### Dry run

```bash
python -m hqgrowth dry-run --fixtures --now 2026-12-02T18:00:00Z --ai fake --limit 30
python -m hqgrowth dry-run --fixtures --winback-offer "\$25 off your next service" --winback-code WELCOME25
python -m hqgrowth dry-run --fixtures --ai codex          # real wording, if `codex login` was done locally
```

The report shows counts per variant and status, exclusions by rule, who is due by family and stage, how many cycles
would start today (with the cap), 30 sample messages with their facts, checks, review and policy reason, and AI stats.

## Container

```bash
docker build -t hq-growth:latest .
docker compose run --rm hq_growth python -m hqgrowth selfcheck --fake
```

Deployment, CLI logins and the go-live steps are in [`docs/RUNBOOK.md`](docs/RUNBOOK.md) and
[`docs/spec/10-deployment.md`](docs/spec/10-deployment.md).

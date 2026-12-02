# 02 · Architecture

## Runtime

- **One Docker container**, `hq_growth`, in the existing compose project `/opt/hqla-stack` on the VPS: Ubuntu, 2 vCPU, 7.7 GB RAM, Docker.
  - It joins the `hqla-stack_backend` network and reaches Postgres at host `postgres:5432`, database `hq_automations`.
  - It needs outbound internet for the APIs and the AI CLIs. It has **no inbound ports**.
- **Python 3.12**. Pin every version in `pyproject.toml` (or `requirements.txt`).
  - Suggested packages: `langgraph`, `psycopg[binary]` 3, `httpx`, `pydantic` 2, `APScheduler` 3.x, `PyYAML`.
  - Tests: `pytest`, `respx` (httpx mocks), `freezegun` or `time-machine`.
- **Node 20 LTS** in the image, only for the AI CLIs (versions pinned):
  - `@openai/codex` (the Codex CLI);
  - `@google/gemini-cli`;
  - the Antigravity CLI, if it exists and has a non-interactive mode. See [AI runner](#ai-runner-codex-primary-google-fallback).
- **Timezone:** every business rule uses `America/Los_Angeles`, and the scheduler runs in LA time. Store timestamps as `timestamptz`.

## Repo layout

```
hq-growth/
  pyproject.toml            # pinned deps; console script `hqgrowth`
  Dockerfile
  compose.snippet.yml       # the service block the ops agent pastes into /opt/hqla-stack/docker-compose.yml
  .env.example              # every env var, no values
  migrations/001_growth_schema.sql
  config/
    settings.defaults.yaml  # defaults for every setting (overridable in growth.settings)
    service_rules.yaml      # families, stages, affinity (06)
    seasons.yaml            # dated occasions the AI may mention (07)
  src/hqgrowth/
    __main__.py             # CLI: scheduler | job <name> | dry-run | selfcheck | explain <client_key>
    settings.py             # env + defaults + DB overrides -> typed Settings (pydantic)
    db.py                   # psycopg pool, small query helpers, advisory locks
    log.py                  # logging with PII masking
    clients/                # thin, typed API clients (04); reads retry, sends never retry
      acuity.py  ghl.py  reachinbox.py  shopify.py
      fakes.py              # in-memory fakes used by tests, dry-run and SEND_MODE=shadow sends
    core/                   # SHARED by every future flow
      identity.py           # phone -> E.164, client_key, name cleaning
      policy.py             # contact policy (05): one function, returns a Decision with reasons
      ledger.py             # shared send ledger writes (ig_followup_sends, growth.message_log)
      events.py             # ops.events / ops.trace writers (dedupe keys)
      locks.py              # pg advisory locks so two jobs never overlap
    ai/
      runner.py             # provider chain, cooldowns, JSON validation, ai_calls log
      providers.py          # CodexProvider, GeminiProvider, CommandProvider (generic)
      prompts/              # writer.md, reviewer.md, rewrite.md (07)
      schemas/              # writer_output.json, reviewer_output.json
    flows/rebook/
      catalog.py            # Acuity appointment types -> growth.service_catalog (+ display names, families)
      sync.py               # Acuity appointments -> growth.salon_visits -> growth.clients
      segment.py            # variant A/B, due stage, affinity, priority
      plan.py               # picks new cycles (cap), creates touch-2 rows, builds facts
      facts.py              # the facts object per message (07)
      graph.py              # LangGraph writing graph
      validate.py           # deterministic draft checks (07)
      send.py               # just-in-time policy, GHL SMS, ReachInbox email, logging
      track.py              # bookings after messages, cycle ends, opt-out detection
    scheduler.py            # APScheduler jobs (below)
  tests/
    fixtures/               # copy of this pack's fixtures/ + fake GHL/ReachInbox/Shopify data
    test_identity.py  test_policy.py  test_segment.py  test_plan.py  test_validate.py
    test_graph.py  test_send.py  test_track.py  test_runner.py  test_dry_run.py
  docs/
    RUNBOOK.md  BUILD_NOTES.md
```

`core/` and `clients/` must not import from `flows/`. A future flow, e.g. `flows/store_winback/`, reuses them.

## Jobs (APScheduler, LA time)

| Job | When | What |
|---|---|---|
| `sync_catalog` | 06:00 daily and at startup | `GET /appointment-types` → `growth.service_catalog` (name, price, duration, active, private, family, link). It never deletes rows; it marks them `active=false`. |
| `sync_visits` | hourly at :17 | `GET /appointments`. The first run covers the last 400 days and the next 180. Later runs cover the last 7 days and the next 180, plus a **full 400-day refresh nightly at 03:30**. Upserts `growth.salon_visits`, then rebuilds `growth.clients` (one row per client). |
| `plan` | 08:30 on send days | **1.** End or advance cycles (booked, opted out). **2.** Create touch-2 rows that are due. **3.** Pick new cycles (priority order, daily cap). **4.** Build facts. **5.** Run the writing graph. **6.** Save drafts as `ready`, or `needs_review`. |
| `send` | every 10 min, 10:30–18:00, send days | Takes `ready` messages whose `planned_for` has passed. Sends at most `MAX_SENDS_PER_TICK` (8) per tick and `MAX_SMS_PER_DAY` per day. Re-runs the contact policy **just in time**, then sends, or postpones or skips. |
| `track` | hourly at :47 | Finds Acuity bookings created after a message → cycle `booked`, booking value. Finds GHL DND set after our SMS → `opted_out`. Ends cycles after the attribution window (`no_response`). Rest and dormancy. |
| `heartbeat` | after every job | Writes a `growth.runs` row (job, started, finished, ok, counts, error). Once a day per job, also writes an `ops.events` `run_summary` (the dashboard uses both). |

- Every job takes a **Postgres advisory lock**: a job never runs twice at once, and `send` never overlaps `plan`.
- Every job can also be run by hand: `python -m hqgrowth job plan`.
- A failed job writes `growth.runs.ok=false` and an `ops.events` `error/job_failed` event (`needs_action=true` after 2 failures in a row).

**Send days and window** are settings (`SEND_DAYS=Tue,Wed,Thu,Fri,Sat`, `SEND_START=10:30`, `SEND_END=18:00`). Nothing is ever sent outside 09:00–20:00 LA, even if the settings say otherwise (hard limit in code).

## The writing graph (LangGraph)

The graph runs once per **batch** of up to `AI_BATCH_SIZE` (10) messages of the same touch number. State is a list of items: `{message_id, facts, draft, problems, attempts, review}`.

```
build_prompt -> write(AI) -> normalize -> validate(code) --all failed--> rewrite? ...
                                              | passed items
                                              v
                                          review(AI) -> route
route: ok -> finalize(ready)
       problems and attempts < MAX_ATTEMPTS (2) -> rewrite(AI, with problems) -> normalize -> validate -> review -> route
       problems and attempts = MAX_ATTEMPTS -> finalize(needs_review)
AI unavailable (all providers down) -> finalize(waiting_ai): the messages stay unwritten, retried at the next plan run
```

- **normalize** (code only):
  - curly quotes → straight;
  - removes emoji from SMS;
  - collapses whitespace;
  - replaces the `[BOOKING_LINK]` placeholder with the real link;
  - trims.
- **validate** (code only): the full list is in [07](07-ai-writing.md#deterministic-validation). A failed check gives a problem string that the rewrite prompt receives.
- **review** (AI): a second, independent call that grades each draft against its facts. A draft that **validate** rejected never goes to review.
- Use the LangGraph `StateGraph` with conditional edges. No checkpointer is needed: results are saved in `finalize`, and a crash simply leaves the messages unwritten for the next run.
- **Item-level isolation:** one bad item never blocks the batch. A batch with a malformed AI response is retried once whole, then split into single items.

## AI runner: Codex primary, Google fallback

`ai/runner.py` exposes one function:

```python
run_json(task: str, prompt: str, schema: dict, *, timeout_s: int = 240) -> RunResult
# RunResult: ok, data (parsed + schema-validated JSON), provider, duration_ms, error
```

- **Provider chain** from settings: `AI_PROVIDERS=codex,gemini`. The runner tries them in order.
  - It moves to the next provider on: non-zero exit, timeout, output that is not JSON, JSON that fails the schema (after one retry on the same provider), or a usage-limit message.
- **Cooldown:** a provider that fails with a usage-limit or auth error is marked down in `growth.ai_provider_state` (`down_until = now + AI_COOLDOWN_MIN`, default 60). It is skipped until then.
  - When all are down: `RunResult(ok=False)`, an `ops.events` `error/ai_unavailable` event (warning; `needs_action` if this lasts more than 24 h), and no messages are written.
  - **Never** fall back to a pay-per-token API.
- **One AI call at a time** (a lock), to respect ChatGPT Plus limits.
- **Logging:** every call is written to `growth.ai_calls`:
  - task, provider, ok, duration, error class, prompt and output sizes;
  - the prompt hash.
  - The prompt and output text themselves are stored only if `AI_LOG_TEXT=yes` (default `yes` during shadow; the ops agent will set it to `no` later).
- **Isolation:** each call runs in a fresh, empty temp directory (the CLI's working directory). The CLI gets no repo, no env secrets except its own auth home, and a read-only sandbox.
- **Privacy:** prompts contain **only** first names, service history, dates and prices. Never send phone numbers, emails, last names, notes or client keys. Use opaque item ids (`m1`, `m2`, …) inside a batch and map them back in code.

### CodexProvider

- Runs `codex exec` non-interactively, with the prompt on stdin.
- Asks for JSON output that matches the schema: Codex `exec` has `--output-schema <file>` and `-o/--output-last-message <file>` in recent versions.
- **Verify the exact flags with `codex exec --help` for the version you pin, and write them down in BUILD_NOTES.**
- Expected shape:
  ```
  codex exec --skip-git-repo-check --sandbox read-only --output-schema /tmp/x/schema.json -o /tmp/x/out.json -
  ```
  Model and reasoning effort are settings (`CODEX_MODEL` empty = CLI default; `CODEX_REASONING=medium`), passed with `-m` and `-c model_reasoning_effort=…` if supported.
- Auth: `CODEX_HOME=/data/codex` (a volume). The ops agent logs in once with `codex login --device-auth` (or by copying `auth.json`). No API key.
- Detect a usage limit or auth failure from the exit code and stderr text (e.g. "usage limit", "rate limit", "log in"). Keep these patterns in one list in settings, so they can be updated.

### GeminiProvider (fallback)

- Gemini CLI headless mode:
  ```
  gemini -p "<instruction>" --output-format json
  ```
  The prompt body goes on stdin. The CLI returns a JSON envelope; the model's text is inside it (verify the field name for the pinned version, e.g. `response`).
  - The model must return the JSON object as text. Extract it: first `{` to last `}`. Then validate it against the schema in code, because Gemini CLI has no schema flag.
- Auth: the "Login with Google" cache in `/data/gemini` (a volume; `HOME` or `GEMINI_CLI_HOME` pointed at it, per the CLI docs). **No API key.**

### CommandProvider (generic, for Antigravity or anything else)

- Settings give a command template, e.g. `["antigravity", "exec", "--json"]`. The prompt goes on stdin and the output is parsed like Gemini's.
- If Antigravity has **no** documented non-interactive mode, leave it unconfigured and say so in BUILD_NOTES; Gemini CLI is the fallback.

**Tests:** fake providers that return canned JSON, malformed JSON, a usage-limit error, and a timeout. Prove the chain, cooldown, schema enforcement and "all down" behaviour.

## Settings

- Three layers, later wins:
  1. `config/settings.defaults.yaml`;
  2. env vars (secrets and infrastructure only);
  3. table `growth.settings` (business values the dashboard can edit).
- `Settings` is loaded at the start of every job, so a dashboard change applies on the next run without a restart.
- Keys the dashboard may edit are listed in [08](08-dashboard.md#settings-card). Everything else is env or defaults.

Main defaults (all in `settings.defaults.yaml`):

| Key | Default | Meaning |
|---|---|---|
| `SEND_MODE` | `shadow` | `shadow`: everything runs, nothing is sent. `live`: send |
| `EMAIL_ENABLED` | `yes` | `no` = SMS only |
| `VARIANT_A_ENABLED` / `VARIANT_B_ENABLED` / `FEATURED_ENABLED` | `yes` | Switches per cycle type |
| `RECENT_MAX_DAYS` / `WINBACK_MAX_DAYS` | 90 / 365 | Segment bounds (days since last completed visit) |
| `MAX_NEW_CYCLES_PER_DAY` | 40 | Daily cap on cycles started |
| `MAX_SMS_PER_DAY` / `MAX_SENDS_PER_TICK` | 60 / 8 | Send throttles |
| `TOUCH2_DELAY_DAYS` | 6 | Days after touch 1 |
| `REST_DAYS` | 30 | No messages from this flow after a cycle ends |
| `FEATURED_MIN_GAP_DAYS` | 21 | Minimum days between featured messages |
| `MAX_CYCLES_PER_180D` / `DORMANT_DAYS` | 3 / 180 | Cycles without a booking before dormancy |
| `ATTRIBUTION_DAYS` | 21 | A booking created this long after touch 1 counts as converted |
| `AI_PROVIDERS` / `AI_BATCH_SIZE` / `AI_MAX_ATTEMPTS` / `AI_COOLDOWN_MIN` | `codex,gemini` / 10 / 2 / 60 | |
| `REACHINBOX_CAMPAIGN_ID` | `SET_ME` | The new "HQ Salon Rebooking" campaign. Email is off while it is `SET_ME` |
| `GHL_TAG` | `salon-rebooking` | Added to a GHL contact on the first live SMS |
| `WINBACK_OFFER_ENABLED`, `WINBACK_OFFER_TEXT`, `WINBACK_OFFER_CODE`, `WINBACK_OFFER_TERMS` | `no`, empty | Owner sets these on the dashboard |
| Contact policy values | see [05](05-contact-policy.md) | |

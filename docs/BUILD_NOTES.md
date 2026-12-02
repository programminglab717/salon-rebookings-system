# Build notes (hand-back to the ops agent)

Built 2026-12-02 from build pack v1.0 (copied unchanged to `docs/spec/`). This file lists what was verified, the
exact versions and CLI flags, every schema change, every decision taken where the pack was silent or ambiguous
(always the safer option), and what is **not** verified.

## 1. Status

| Deliverable | State |
|---|---|
| Repo layout as in 02 | Done. The repo root **is** `hq-growth/` (copy it to `/opt/hqla-stack/growth`). |
| `pytest -q` | **332 passed** (local PostgreSQL 16; the DB tests connect as `hq_growth`, so the grants are exercised). |
| Coverage (09: >= 90 %) | `core/policy.py` 99 %, `flows/rebook/validate.py` 98 %, `segment.py` 100 %, `plan.py` 94 %; total 92 %. |
| `python -m hqgrowth dry-run --fixtures` | Works with the fake AI; sample report in `docs/samples/dry_run_report.md` (section 8). |
| `docker build` | Builds (Python 3.12.16-slim-bookworm by digest, Node 22.23.5, Codex CLI 0.173.0, Gemini CLI 0.72.0). |
| `docker compose run --rm hq_growth python -m hqgrowth selfcheck --fake` | Passes, run with `compose.snippet.yml` as written (read-only root FS, uid 10001) against Postgres 16 with migrations 001 + 002. The jobs `sync_catalog`, `sync_visits`, `plan` and the dry run were also run inside that container with fakes. |
| No send in shadow | `tests/test_send.py::test_shadow_never_calls_send_methods` (+ live-settings-but-shadow-cycle test). |
| No PII in logs | `tests/test_jobs.py` (full sync -> plan -> send -> track with fakes) and `tests/test_dry_run.py` capture all logs and grep for phones/emails. |
| Dashboard package D | **Not done**: the `dashboard/` folder of `hqla-vps` was not provided. The DB side is ready: all `ops.rb_*` functions (002) with tests run as `hq_dash_app`, and `tests/seed_dashboard.sql` (fake rows for every card). |

How it was verified in the build sandbox: the build environment only reaches the internet through an HTTPS proxy
with its own CA. The image was built from an identical copy of the Dockerfile with 4 extra lines that trust that CA
(not committed). Nothing in the committed Dockerfile depends on it.

## 2. Versions (everything pinned)

| Component | Version | Where |
|---|---|---|
| Base image | `python:3.12.16-slim-bookworm@sha256:44cf1793…8c64` | `Dockerfile` |
| Node.js | **22.23.5** (tarball, SHA-256 checked) | `Dockerfile` ARG `NODE_VERSION` |
| `@openai/codex` | 0.173.0 (`codex-cli 0.173.0`) | `Dockerfile` ARG |
| `@google/gemini-cli` | 0.72.0 | `Dockerfile` ARG |
| Python packages | `langgraph==1.2.25`, `psycopg[binary]==3.3.9`, `httpx==0.29.0`, `pydantic==2.14.4`, `APScheduler==3.11.3`, `PyYAML==6.0.4`, `jsonschema==4.26.0` | `pyproject.toml`; full tree in `requirements.lock` (image) and `requirements-dev.lock` (tests: `pytest==9.2.0`, `pytest-cov==7.1.0`, `respx==0.23.1`, `time-machine==3.6.0`) |

**Deviation: Node 22 instead of Node 20.** Node 20 reached end-of-life on 2026-04-30 (no security fixes). Both CLIs
declare `node >= 20` (`codex: >=16`, `gemini-cli: >=20`), and 22 is the current maintenance LTS. To go back to 20:
`--build-arg NODE_VERSION=20.20.2` plus that release's SHA-256 values for x64/arm64 from
`https://nodejs.org/dist/v20.20.2/SHASUMS256.txt`.

**No apt in the image.** `python:slim` already ships `ca-certificates` and `tzdata`; Node is fetched by
`docker/install_node.py` (checksum verified). So the image has no unpinned OS packages.

## 3. AI CLIs: verified flags and behaviour

Checked with the pinned versions, `--help` and real runs inside the built image (without a login: the owner logs in
on the server).

**Codex 0.173.0** (`ai/providers.py: CodexProvider`):

```
codex login status                       # exit 0 "Logged in using ChatGPT" / exit 1 "Not logged in"
codex exec --skip-git-repo-check --sandbox read-only --ephemeral --color never -C <empty tmp dir> \
           --output-schema <schema.json> -o <out.json> [-m <CODEX_MODEL>] -c model_reasoning_effort="medium" -
```

- Prompt on stdin (`-`). `--output-schema` and `-o/--output-last-message` exist in this version; the final answer is
  read from the `-o` file. `--ephemeral` = no session files. `-C` = the per-call empty working directory.
- All flags were accepted by the real binary. **Without a login, `codex exec` does not fail: it keeps reconnecting
  until it is killed.** So the provider first runs `codex login status` (local, fast); "not logged in" becomes an
  `auth` failure at once (cooldown 60 min, fallback to Gemini).
- In Docker, Codex warns that `bubblewrap` is not on PATH and uses its bundled copy. Our prompts need no tool or
  shell use, so the read-only sandbox doesn't matter for the output. *Verify* that a real call works under the
  container's default seccomp profile; if the bundled sandbox fails, `--sandbox` can be dropped safely (the CLI runs
  in an empty temp dir with no secrets in its environment).
- Auth: `CODEX_HOME=/data/codex`; `codex login --device-auth` exists in 0.173.0. No API key anywhere.

**Gemini CLI 0.72.0** (`GeminiProvider`):

```
gemini -p "<short instruction>" --output-format json [-m <GEMINI_MODEL>]     # prompt body on stdin
```

- Stdin is prepended to the `-p` text (per `--help`). The JSON envelope is `{session_id, response, stats, error?}`;
  the model text is in **`response`** (read from the CLI source). We extract first `{` to last `}` and validate
  against the schema in code (Gemini has no schema flag); the schema is appended to the prompt.
- Home: **`GEMINI_CLI_HOME`** replaces the home directory (settings and the OAuth cache go to
  `$GEMINI_CLI_HOME/.gemini/`). Set to `/data/gemini` in the image and the compose snippet.
- The provider sets **`GOOGLE_GENAI_USE_GCA=true`**, which the CLI maps to "Login with Google" (cached OAuth, no API
  key). Without a login it exits with **code 41** (`FatalAuthenticationError`, "Please set an Auth method…"); the
  provider reports that as an authentication failure -> cooldown.
- **Not verified:** a real headless call after the interactive Google login on the server.

**Antigravity:** no npm package and no documented non-interactive CLI mode were found, so it is not configured.
`CommandProvider` (setting `AI_COMMAND_TEMPLATE`, provider name `command`) is ready if one appears.

**Never a paid API:** `build_providers()` only knows `codex`, `gemini` and `command`; any other name in
`AI_PROVIDERS` is ignored (tested).

Defaults added to `AI_AUTH_PATTERNS`: `not logged in`, `authentication`, `auth method` (the pack's `log in` does not
match Codex's "Not logged in").

## 4. Schema changes (migration 001 and 002 vs. the pack's drafts)

Every addition is marked `-- [builder]` in the SQL. Nothing existing outside `growth` is changed beyond the pack's
own grants and the `ops.flows` row.

`001_growth_schema.sql`:

| Table | Change | Why |
|---|---|---|
| `growth.salon_visits` | + `first_name`, `phone_e164`, `email`, `canceled_at` | `clients` is rebuilt from visits (03), and an hourly sync only sees 7 days of appointments, so identity must be stored per visit. Acuity gives no cancellation time (see D10). |
| `growth.clients` | + `types_12m bigint[]` | `facts.recommend.is_their_usual` (07). |
| `growth.cycles` | + `offer_terms`, `service_is_suggestion`, `why` | The facts need the offer terms, the "suggestion" flag (06 variant B rule 3) and the stage `why` at drafting time. |
| `growth.cycles` | + unique index `cycles_one_active_shadow` | One open SHADOW cycle per client too, so the shadow week simulates the real cadence. |
| `growth.messages` | + `first_planned_for` | The give-up limits ("postponed more than 10 / 4 days after planned_for", 05) need the original date. |
| new `growth.schema_migrations` | version rows `001`, `002` | `selfcheck` "migrations applied". |

`002_growth_dashboard.sql`: the two given functions are unchanged except that approve/discard also resolve a
`needs_review` event raised at send time (`rebook:needs_review:<id>:send`). Added, same pattern (SECURITY DEFINER,
owner `hq_growth`, pinned `search_path`, EXECUTE only for `hq_dash_app`, input validation, `ops.events` 'action'
row with the actor): `rb_delete_week`, `rb_set_setting` (operator keys only), `rb_set_admin_setting` (admin keys
only), `rb_discard_message`, `rb_pause_client`, `rb_resume_client`, `rb_add_suppression`. Internal helpers
`rb__check_setting` / `rb__save_setting` are not executable by the dashboard. Validation follows 08 "Settings card".

## 5. Decisions where the pack was silent or ambiguous (safer option chosen)

D1. **`VARIANT_A_ENABLED` / `VARIANT_B_ENABLED` switch off every message to that variant**, featured included (the
pack lists them as "switches per cycle type").

D2. **Flow state per mode.** Eligibility (open cycle, rest, dormancy, last win-back, last featured) is computed from
the cycles of the *current* mode. The shadow week therefore behaves like live, and once live the shadow cycles are
ignored (09 "shadow cycles ignored for eligibility once live"). `clients.flow_status / rest_until / dormant_until`
are recomputed by `track` from the current mode's cycles; `paused` and `opted_out` are kept.
`clients.last_message_at / last_featured_at` are written by LIVE sends only. A message goes out live only if the
effective mode is live **and** its cycle was created live.

D3. **Rest and dormancy.** Rest = 30 days after any ended cycle (booked, no_response, stopped). A touch 1 that is
given up (postponed > 10 days) discards the cycle and the client can be picked again after 7 days. Dormancy counts
`no_response` cycles started in the last 180 days **after** the last booking (a booked cycle or a newer completed
visit resets it); dormant until the last of those ended + 180 days.

D4. **A failed send** (GHL/ReachInbox error or timeout) is never retried, the message is `failed`, an
`error/failed` event needs action, and the cycle is stopped (the client rests 30 days: a timeout may have delivered
the SMS). **If the SMS fails, the email of the same touch is not sent.** If only the email fails, the touch is
`sent` with `email_sent=false` and the error, plus a `failed` event.

D5. **P3 at send time** (live booking found): the message is skipped and `track.settle_cycle` runs at once, so the
cycle ends as `booked` (booking created after touch 1, within 21 days) or `stopped`.

D6. **Touch 2 channel** is chosen at plan time (SMS if touch 1 had SMS, else email) and the draft is written for that
channel only. At send time only that channel can be used; if it is no longer allowed, touch 2 is skipped (no redraft
for the other channel).

D7. **A1-A5 details:** service names given in the facts are masked before the offer-word check (so "Bestie Deal" is
a name, not a deal); the recommended service's own family label is allowed in A3; the generic family label
"appointment" (`special`) is not treated as a service name; a stylist name equal to the client's first name is
allowed; `hurry`, `last chance`, `limited`, `ends soon`, `only a few` are banned **always** (the pack only bans them
when `openings` is null); A3 checks that the recommended service is named in the SMS and the email body (not the
subject); T2 similarity is computed without the fixed `Hair Queen LA:` / `Reply STOP to end` and the link.

D8. **Occasions:** among occasions within 21 days, a single-day occasion wins over an ongoing season (otherwise
Mother's Day could never be chosen during prom season); then the nearest.

D9. **No-show rule (P6):** skip when the latest no-show is within 90 days **and** there is no completed visit after it.

D10. **Cancellation time (P8):** Acuity has no cancellation timestamp. We store `canceled_at = min(appointment
start, first time we saw it cancelled)`, the latest moment it can have happened. The first sync therefore treats
future appointments that are already cancelled as "cancelled just now" (7-day postpone).

D11. **Identity:** appointments with neither a usable phone nor an email are not stored (no client key; 7 in the
fixtures). An email-only client that later merges into a phone client keeps its row (FKs) but is marked
`excluded`, reason "merged into another client". US numbers need a 2-9 area code; the exchange is not checked (the
anonymised fixtures use `555 01xx`).

D12. **Read failures:** a missing API credential counts as a read failure (P14, postpone), like an API error. The
GHL contact is searched by phone, then by email. A phone-only client's future-booking check relies on the synced
visits being < 60 min old (`SYNC_FRESH_MINUTES`); older -> P14. The Acuity `phone=` filter is off
(`ACUITY_PHONE_FILTER=no`) until verified.

D13. **Shopify consent** is re-read at plan time if older than 24 h (touch 1) or 14 days (touch 2), and saved on
the client. "No customer found" = allowed (D2 of the pack).

D14. **Offer codes:** checked in Shopify when a cycle is planned and again just before sending (freshness). Not
usable -> the cycle continues without the offer and a warning event is written once a day
(`weekly_offer_invalid` / `winback_offer_invalid`). For a weekly offer on a `rebook` cycle the week's `audience`
must be `all` or `recent`.

D15. **Freshness (05 E):** a fingerprint of service id/name/price/link/bookable, the offer and the focus row is
stored in `messages.facts._meta`; any change, or dated facts (openings / occasion) drafted on another LA day, sends
the message back to `planned` and it is redrafted at the next plan run. This also applies to drafts a person
approved: their edit is lost rather than sending old facts.

D16. **AI outcomes:** an item the AI never produced a draft for (missing id twice, or every provider failing) ends as
`waiting_ai`, not `needs_review` (a person can't approve an empty draft). A reviewer answer without a verdict for an
item counts as "fix". `error/ai_unavailable` needs action when there was no successful AI call in the last 24 h.

D17. **The policy SQL uses the job's clock** (`now` parameter) instead of the database's `now()`, so plan/send/track
and tests use one clock. Same results in production.

D18. **Scheduler:** `plan` is scheduled daily at 08:30 and skips itself on non-send days (send days are a dashboard
setting); `send` ticks every 10 min from 09:00 to 19:50 and the job itself enforces `SEND_DAYS`,
`SEND_START`-`SEND_END` and the 09:00-20:00 hard limit. Locks: each job has its own advisory lock; `plan`, `send` and
`track` also share a `pipeline` lock.

D19. **`ops.trace` is not written.** The pack doesn't give its columns; the writer exists behind `TRACE_ENABLED=no`.

D20. **Compose snippet:** added `read_only: true`, `tmpfs: [/tmp]`, `GEMINI_CLI_HOME`, and `TMPDIR=/data/tmp` in the
image. The data folder must be owned by uid 10001. Drop `read_only` if a CLI turns out to need another writable path.

D21. **Healthcheck** (`selfcheck --quick`): DB reachable and a job finished within the last 3 hours (or no run yet).

D22. **The dry run** simulates the other flows: wig clients with a wig visit in the last 60 days count as active in
the maintenance flow (P4); no GHL history, DND or Shopify opt-outs; a sample featured week (Genie Ponytail, "Holiday
glam", no offer; `--no-featured` turns it off). `--winback-offer/--winback-code` simulate the owner's offer.

## 6. Not verified (needs the live accounts)

1. **Codex and Gemini real calls** after the logins (the flags and the "no login" behaviour are verified; the output
   with `--output-schema` from a real model is not). Run `selfcheck --ai`, then a dry run with `--ai codex`.
2. **Acuity** `GET /appointments?phone=` matching regardless of format (unused until verified).
3. **Shopify** `codeDiscountNodeByCode` on API version 2026-10 (query copied from the pack).
4. **ReachInbox** `GET /leads/details`: the lead id is read from `data.id` / `data.leadId` / `data.lead_id`
   (defensive); `POST /leads/add` response is not inspected.
5. **GHL** `/conversations/{id}/messages` shape: messages read from `messages.messages` or `messages` (both handled).
6. **Live table columns** assumed from the pack: `ops.events.occurred_at`, `ops.events.dedupe_key` unique,
   `public.ig_followup_sends.sent_at` default now() and `id` sequence `ig_followup_sends_id_seq`,
   `public.maint_purchases` exists (granted in the pack's 001). Test stand-ins: `tests/sql/external_tables.sql`.
7. The selfcheck API probes are reads with harmless inputs (GHL duplicate search for `+15555550100`, ReachInbox lead
   lookup for `selfcheck@example.com`, Shopify code `SELFCHECK-NONE`).
8. Codex's bundled sandbox under Docker's default seccomp profile (section 3).

## 7. Open items still with the owner (11)

All have safe defaults: unconfirmed stages are used in shadow only (O1; `microlinks` stage still `same` service),
no win-back offer (O2), email off while `REACHINBOX_CAMPAIGN_ID=SET_ME` (O3), Tue-Sat 10:30-18:00 (O4), no featured
weeks (O5), `waiting_ai` until the logins (O6), default stylist list (O8). Ops items A2 (maintenance flow must ignore
`rebook:` ledger rows in its 7-day SMS count and skip clients in an active rebook cycle) and A3 (IG follow-up 2C) are
outside this repo.

## 8. Dry run on the fixtures (fake AI, now = 2026-12-02 10:00 LA)

- 481 appointments -> 297 clients (email-only visits merged into phone clients; 7 appointments without phone or email).
- Variants: 66 recent, 157 win-back, 74 outside 0-365 days. Of the 66 recent clients, 26 (39 %) are wig clients
  (owned by the maintenance flow), 11 not due yet, 2 with no rebook timing, 27 due.
- Excluded: 5 (`MODEL` label); 5 with a future booking.
- Candidates: 26 rebook, 156 win-back, 28 featured; plan-time policy: 18 skipped by P4 (simulated maintenance flow).
- **40 new cycles today (cap 40): 26 rebook + 14 win-back**; 40 drafts `ready`.
- Full report: `docs/samples/dry_run_report.md` (regenerate with `python -m hqgrowth dry-run --fixtures`).

## 9. Where things are

- Contact policy (pure `evaluate()` + `load_policy_input()` loader + the reference SQL): `src/hqgrowth/core/policy.py`.
- Draft checks S1-S4, A1-A5, E1-E3, T2, B1: `src/hqgrowth/flows/rebook/validate.py`.
- Prompts: `src/hqgrowth/ai/prompts/` (tunable without code changes); schemas: `src/hqgrowth/ai/schemas/`.
- Rebook timings / families / affinity: `config/service_rules.yaml`; occasions: `config/seasons.yaml`.

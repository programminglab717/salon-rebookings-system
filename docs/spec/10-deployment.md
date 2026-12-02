# 10 · Deployment (for reference; the ops agent runs it)

## Image

- **Base:** `python:3.12-slim-bookworm` (pin by digest or exact tag). Add Node 20 LTS (NodeSource or the official tarball, pinned).
- **AI CLIs:** `npm install -g @openai/codex@<exact> @google/gemini-cli@<exact>`. Write the exact versions in BUILD_NOTES.
- **Runtime:** non-root user `app`. The working directory `/app` is read-only at runtime. `/data` is a volume holding:
  - `/data/codex` (`CODEX_HOME`): the Codex login;
  - `/data/gemini`: the Gemini login (set the env var the CLI uses for its home, per its docs);
  - `/data/tmp`: per-call temp folders.
- **Entrypoint:** `python -m hqgrowth scheduler`. **Healthcheck:** `python -m hqgrowth selfcheck --quick` (DB plus last-heartbeat age; no network calls).

## Compose service (`compose.snippet.yml`)

```yaml
  hq_growth:
    image: hq-growth:latest
    build: ./growth            # /opt/hqla-stack/growth = this repo
    container_name: hq_growth
    restart: unless-stopped
    env_file: ./growth/.env    # chmod 600, root-owned; never committed
    environment:
      TZ: America/Los_Angeles
      CODEX_HOME: /data/codex
    volumes:
      - ./growth/data:/data
    networks: [backend]
    mem_limit: 1g
    cpus: 1.0
    logging: { driver: json-file, options: { max-size: "10m", max-file: "5" } }
```

There are no ports. The network name must match the compose file's backend network (`hqla-stack_backend` externally).

## Environment (`.env.example`; names only)

```
DATABASE_URL=postgresql://hq_growth:<pw>@postgres:5432/hq_automations
ACUITY_USER_ID=
ACUITY_API_KEY=
GHL_TOKEN=
GHL_LOCATION_ID=
REACHINBOX_API_KEY=
SHOPIFY_STORE_DOMAIN=
SHOPIFY_CLIENT_ID=
SHOPIFY_CLIENT_SECRET=
SEND_MODE=shadow              # env value is the FLOOR: if env says shadow, the DB setting cannot make it live
LOG_LEVEL=INFO
```

`SEND_MODE` safety: **live only if both** the env and `growth.settings` say `live`. The env is the server-side kill switch.

## CLI logins (once, interactive, by the ops agent with the owner)

```bash
docker exec -it hq_growth codex login --device-auth     # owner opens the URL and signs in with the ChatGPT Plus account
docker exec -it hq_growth gemini                        # choose "Login with Google", complete the browser step, then /quit
docker exec hq_growth python -m hqgrowth selfcheck      # confirms both CLIs answer a tiny JSON prompt
```

- If device auth isn't available in the pinned Codex version: run `codex login` on a desktop, then copy `~/.codex/auth.json` to `/opt/hqla-stack/growth/data/codex/` (mode 600).
- `selfcheck --ai` sends one tiny prompt per provider, e.g. `Return {"ok":true}`, and reports which ones work.

## Release steps (ops agent)

1. Back up the DB: `pg_dump -Fc hq_automations`.
2. Apply migrations 001 and 002 as the superuser. Set the `hq_growth` password from `/root/secrets/hq_growth_db_password`.
3. Copy the repo to `/opt/hqla-stack/growth`. Create `.env` from the n8n credentials (never printed).
4. Add the compose service, then `docker compose build hq_growth && docker compose up -d hq_growth`. This is a new container; the existing ones are untouched.
5. CLI logins, then selfcheck.
6. Shadow week ([09](09-testing-and-acceptance.md#go-live-done-by-the-ops-agent-not-the-builder)).

**Rollback:** `docker compose stop hq_growth`. Its tables are separate. Remove its `ig_followup_sends` rows (`contact_id LIKE 'rebook:%'`) only if asked.

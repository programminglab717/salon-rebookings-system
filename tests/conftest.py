"""Shared fixtures.

Postgres: set TEST_DATABASE_URL to a disposable server (``docker compose -f compose.test.yml up -d``), or leave it
unset and, if PostgreSQL 16 binaries are installed, a throwaway cluster is started for the session. The tests
create a database named ``hq_automations`` there (the migrations reference that name), apply
tests/sql/external_tables.sql + migrations 001 and 002 as the superuser, and connect as ``hq_growth`` so the
grants are exercised too.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)   # 10:00 LA, a Wednesday

os.environ.setdefault("HQ_DATA_DIR", tempfile.mkdtemp(prefix="hqdata-"))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def pg_server() -> Iterator[str]:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        yield url
        return
    bindir = Path(os.environ.get("PG_BINDIR", "/usr/lib/postgresql/16/bin"))
    if not (bindir / "initdb").exists():
        pytest.skip("no PostgreSQL: set TEST_DATABASE_URL or install postgresql-16")
    tmp = Path(tempfile.mkdtemp(prefix="hqpg-"))
    data, logf = tmp / "data", tmp / "pg.log"
    as_user: list[str] = []
    if os.geteuid() == 0:
        shutil.chown(tmp, "postgres", "postgres")
        as_user = ["runuser", "-u", "postgres", "--"]
    port = _free_port()
    subprocess.run(as_user + [str(bindir / "initdb"), "-D", str(data), "-U", "postgres", "-A", "trust",
                              "--no-sync", "-E", "UTF8"], check=True, capture_output=True)
    subprocess.run(as_user + [str(bindir / "pg_ctl"), "-D", str(data), "-l", str(logf), "-w", "-o",
                              f"-p {port} -k {tmp} -c listen_addresses=127.0.0.1 -c fsync=off "
                              f"-c synchronous_commit=off -c full_page_writes=off", "start"],
                   check=True, capture_output=True)
    try:
        yield f"postgresql://postgres@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run(as_user + [str(bindir / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


def _with_db(url: str, dbname: str, user: str | None = None, password: str | None = None) -> str:
    u = urlparse(url)
    netloc = u.netloc
    if user:
        host = netloc.split("@")[-1]
        netloc = f"{user}:{password}@{host}" if password else f"{user}@{host}"
    return urlunparse(u._replace(netloc=netloc, path=f"/{dbname}"))


@pytest.fixture(scope="session")
def pg_urls(pg_server: str) -> dict[str, str]:
    with psycopg.connect(pg_server, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS hq_automations WITH (FORCE)")
        c.execute("CREATE DATABASE hq_automations")
    admin = _with_db(pg_server, "hq_automations")
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute((ROOT / "tests" / "sql" / "external_tables.sql").read_text())
        c.execute((ROOT / "migrations" / "001_growth_schema.sql").read_text())
        c.execute((ROOT / "migrations" / "002_growth_dashboard.sql").read_text())
        c.execute("ALTER ROLE hq_growth PASSWORD 'test'")
        c.execute("ALTER ROLE hq_dash_app PASSWORD 'test'")
    return {"admin": admin, "app": _with_db(pg_server, "hq_automations", "hq_growth", "test"),
            "dash": _with_db(pg_server, "hq_automations", "hq_dash_app", "test")}


TRUNCATE = """
TRUNCATE growth.messages, growth.cycles, growth.clients, growth.salon_visits, growth.service_catalog,
  growth.family_audience, growth.weekly_focus, growth.settings, growth.suppressions, growth.runs, growth.ai_calls,
  growth.ai_provider_state, public.maint_clients, public.maint_sends, public.ig_followup_state,
  public.ig_followup_sends, public.email_reply_state, ops.events, ops.trace RESTART IDENTITY CASCADE
"""


@pytest.fixture()
def admin(pg_urls: dict[str, str]) -> Iterator[psycopg.Connection]:
    c = psycopg.connect(pg_urls["admin"], autocommit=True, row_factory=dict_row)
    c.execute(TRUNCATE)
    yield c
    c.close()


@pytest.fixture()
def db(admin: psycopg.Connection, pg_urls: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """A connection as hq_growth (the service's role), after a clean truncate."""
    monkeypatch.setenv("DATABASE_URL", pg_urls["app"])
    from hqgrowth import db as dbmod

    c = dbmod.connect(pg_urls["app"])
    yield c
    c.close()


@pytest.fixture()
def settings_factory():
    from hqgrowth import settings as S

    def make(**over: Any) -> S.Settings:
        env = {"SEND_MODE": str(over.pop("ENV_SEND_MODE", over.get("SEND_MODE", "shadow")))}
        return S.resolve(S.load_defaults(), env, {k: str(v) if not isinstance(v, str) else v for k, v in over.items()})

    return make


@pytest.fixture()
def rules():
    from hqgrowth.flows.rebook.catalog import load_rules

    return load_rules()


@pytest.fixture()
def fixture_types() -> list[dict[str, Any]]:
    import json

    return json.loads((FIXTURES / "acuity_appointment_types.json").read_text())


@pytest.fixture()
def catalog(rules, fixture_types):
    from hqgrowth.flows.rebook.catalog import build_catalog

    cat, _ = build_catalog(fixture_types, rules)
    return cat


@pytest.fixture()
def world(db, rules, settings_factory, fixture_types):
    """make(appts, now=NOW, ai=None, **settings) -> plan.Ctx over a synced DB, fake APIs and the fake AI."""
    from hqgrowth.ai.runner import AiRunner
    from hqgrowth.clients import Apis
    from hqgrowth.clients.fakes import FakeAcuity, FakeGhl, FakeReachInbox, FakeShopify
    from hqgrowth.flows.rebook import sync
    from hqgrowth.flows.rebook.catalog import sync_catalog
    from hqgrowth.flows.rebook.fake_ai import fake_provider
    from hqgrowth.flows.rebook.graph import WritingGraph
    from hqgrowth.flows.rebook.plan import Ctx

    def make(appts, now=NOW, providers=None, availability=None, **over):
        s = settings_factory(**over)
        acu = FakeAcuity(types=fixture_types, appointments=appts, availability=availability or {})
        sync_catalog(db, acu, rules, now=now)
        sync.sync_visits(db, acu, rules, s, now=now)
        db.execute("INSERT INTO growth.runs (job, started_at, finished_at, ok) VALUES ('sync_visits', %s, %s, true)",
                   (now, now))
        apis = Apis(acu, FakeGhl(), FakeReachInbox(), FakeShopify(), fake=True)
        runner = AiRunner.from_settings(s, providers or [fake_provider()], conn=db, now=lambda: now)
        graph = WritingGraph(runner, max_attempts=s.AI_MAX_ATTEMPTS, review_touch2=s.AI_REVIEW_TOUCH2)
        return Ctx(conn=db, settings=s, apis=apis, rules=rules, now=now, run_id=None, graph=graph, runner=runner)

    return make

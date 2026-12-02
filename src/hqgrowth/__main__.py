"""CLI: scheduler | job <name> | dry-run | selfcheck | explain <client_key>"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import log as logmod


def _cmd_scheduler(_: argparse.Namespace) -> int:
    from .scheduler import main

    main()
    return 0


def _fake_apis():  # noqa: ANN202
    from .clients import Apis
    from .clients.fakes import FakeAcuity, FakeGhl, FakeReachInbox, FakeShopify
    from .settings import repo_root

    fx = Path(os.environ.get("HQ_FIXTURES_DIR") or repo_root() / "tests" / "fixtures")
    return Apis(FakeAcuity.from_fixtures(fx), FakeGhl(), FakeReachInbox(), FakeShopify(), fake=True)


def _cmd_job(a: argparse.Namespace) -> int:
    from .jobs import run_job

    providers = None
    if a.fake:
        from .flows.rebook.fake_ai import fake_provider

        providers = [fake_provider()]
    counts = run_job(a.name, apis=_fake_apis() if a.fake else None, providers=providers)
    print(json.dumps(counts, default=str, indent=1))
    return 1 if "error" in counts else 0


def _cmd_dry_run(a: argparse.Namespace) -> int:
    from .flows.rebook import dry_run
    from .settings import repo_root

    if not a.fixtures:
        print("dry-run currently runs against the fixtures only: add --fixtures", file=sys.stderr)
        return 2
    fx = Path(a.fixtures_dir or os.environ.get("HQ_FIXTURES_DIR") or repo_root() / "tests" / "fixtures")
    wb = (a.winback_offer, a.winback_code) if a.winback_offer else None
    res = dry_run.run(fixtures_dir=fx, now=dry_run.parse_now(a.now), ai=a.ai, limit=a.limit, out_path=Path(a.out),
                      featured_type=None if a.no_featured else a.featured, winback_offer=wb)
    c = res.counts
    print(f"dry run: {c['clients']} clients, {c['new_cycles']} new cycles (cap {c['cap']}), "
          f"drafts {c['outcomes']} -> {res.report_path}")
    return 0


def _check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'ok' if ok else 'FAIL'}] {name}{': ' + detail if detail else ''}")
    return ok


def _cmd_selfcheck(a: argparse.Namespace) -> int:
    from . import db, settings as settings_mod

    results: list[bool] = []
    conn = None
    try:
        s = settings_mod.load(None)
        results.append(_check("settings (defaults + env)", True, f"SEND_MODE={s.SEND_MODE}"))
    except Exception as e:
        results.append(_check("settings (defaults + env)", False, type(e).__name__))
        return 1
    if os.environ.get("DATABASE_URL"):
        try:
            conn = db.connect()
            conn.execute("SELECT 1")
            results.append(_check("database connection", True))
            s = settings_mod.load(conn)
            results.append(_check("settings (with growth.settings)", True, f"SEND_MODE={s.SEND_MODE}"))
            vers = {r["version"] for r in conn.execute("SELECT version FROM growth.schema_migrations").fetchall()}
            results.append(_check("migrations applied", {"001", "002"} <= vers, ",".join(sorted(vers)) or "none"))
            last = conn.execute("SELECT max(finished_at) AS at FROM growth.runs").fetchone()["at"]
            if a.quick:
                age_ok = last is None or last > datetime.now(timezone.utc) - timedelta(hours=3)
                results.append(_check("last heartbeat", age_ok, str(last) if last else "no runs yet"))
        except Exception as e:
            results.append(_check("database", False, logmod.mask(f"{type(e).__name__}: {e}")[:200]))
    else:
        results.append(_check("database connection", bool(a.fake), "skipped: DATABASE_URL not set"))
    if a.quick:
        return 0 if all(results) else 1

    from .ai.providers import build_providers

    for p in build_providers(s):
        cmd = p.version_cmd()
        if not cmd:
            continue
        found = shutil.which(cmd[0]) is not None
        detail = "not on PATH"
        ok = False
        if found:
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                ok, detail = out.returncode == 0, (out.stdout or out.stderr).strip().splitlines()[0][:80]
            except Exception as e:
                detail = type(e).__name__
        results.append(_check(f"AI CLI {p.name}", ok, detail))

    if a.ai:
        from .ai.runner import AiRunner

        schema = {"type": "object", "additionalProperties": False, "required": ["ok"],
                  "properties": {"ok": {"type": "boolean"}}}
        for p in build_providers(s):
            r = AiRunner([p], timeout_s=120, limit_patterns=s.AI_LIMIT_PATTERNS, auth_patterns=s.AI_AUTH_PATTERNS,
                         log_text=False).run_json("selfcheck", 'Return exactly this JSON: {"ok": true}', schema)
            results.append(_check(f"AI answers ({p.name})", bool(r.ok and r.data and r.data.get("ok")),
                                  r.error or f"{r.duration_ms} ms"))

    if a.fake:
        results.append(_check("APIs", True, "skipped (--fake)"))
    else:
        from .clients import build_real

        apis = build_real()
        probes = [
            ("Acuity", apis.acuity, lambda c: c.appointment_types()),
            ("GoHighLevel", apis.ghl, lambda c: c.find_contact(phone="+15555550100")),
            ("ReachInbox", apis.reachinbox, lambda c: c.find_lead(s.REACHINBOX_CAMPAIGN_ID
                                                                  if s.email_configured else "0",
                                                                  "selfcheck@example.com")),
            ("Shopify", apis.shopify, lambda c: c.discount_code("SELFCHECK-NONE")),
        ]
        for name, client, probe in probes:
            if client is None:
                results.append(_check(f"API {name}", False, "credentials not set"))
                continue
            try:
                probe(client)
                results.append(_check(f"API {name}", True, "reachable"))
            except Exception as e:
                results.append(_check(f"API {name}", False, logmod.mask(str(e))[:120]))
        apis.close()
    if conn is not None:
        conn.close()
    return 0 if all(results) else 1


def _cmd_explain(a: argparse.Namespace) -> int:
    """Why would / wouldn't this client get a message right now? (reads only)"""
    from . import db, settings as settings_mod
    from .clients import build_real
    from .core.policy import evaluate, load_policy_input
    from .flows.rebook import store
    from .flows.rebook.catalog import load_catalog, load_rules
    from .flows.rebook.plan import flow_block
    from .flows.rebook.segment import segment

    conn = db.connect()
    s = settings_mod.load(conn)
    now = datetime.now(timezone.utc)
    clients = store.load_clients(conn, [a.client_key])
    c = clients.get(a.client_key)
    if c is None:
        print("client not found")
        return 1
    rules, catalog = load_rules(), load_catalog(conn)
    hist = store.load_histories(conn, s.SEND_MODE, clients, now)[a.client_key]
    seg = segment(c, rules, catalog, s, now)
    print(f"client: {c.first_name or '-'} phone {logmod.last4(c.phone_e164)} email {'yes' if c.email else 'no'}")
    print(f"mode: {s.SEND_MODE}; flow_status: {c.flow_status}; excluded: {c.excluded} ({c.excluded_reason or '-'})")
    print(f"last visit: {c.last_type_name} ({c.last_family}) {seg.days} days ago -> variant {seg.variant}")
    print(f"due: {seg.due} {('stage ' + seg.stage.key + ' -> ' + seg.service.display_name) if seg.due else seg.not_due_reason}")
    print(f"cycle history ({s.SEND_MODE}): {hist}")
    print(f"flow block: {flow_block(c, hist, now, s) or 'none'}")
    apis = _fake_apis() if a.fake else build_real()
    lr = load_policy_input(conn=conn, contact=store.contact_for(c, s, store.visits_synced_at(conn)), settings=s,
                           now=now, touch=1, acuity=apis.acuity, ghl=apis.ghl, shopify=apis.shopify)
    d = evaluate(lr.input)
    print(f"policy now: {d.action} [{d.rule}] {d.reason}; channels {d.channels}")
    print(json.dumps({k: v for k, v in d.to_json()["checks"].items()}, default=str, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    logmod.setup()
    p = argparse.ArgumentParser(prog="hqgrowth")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scheduler", help="run the APScheduler loop (container entrypoint)")
    j = sub.add_parser("job", help="run one job now")
    j.add_argument("name", choices=["sync_catalog", "sync_visits", "sync_visits_full", "plan", "send", "track"])
    j.add_argument("--fake", action="store_true", help="fake APIs (fixtures) and fake AI; still uses DATABASE_URL")
    d = sub.add_parser("dry-run", help="sync -> segment -> policy -> plan -> graph on fixtures; writes a report")
    d.add_argument("--fixtures", action="store_true")
    d.add_argument("--fixtures-dir")
    d.add_argument("--now", default="2026-12-02T18:00:00Z")
    d.add_argument("--ai", choices=["fake", "codex", "gemini"], default="fake")
    d.add_argument("--limit", type=int, default=30)
    d.add_argument("--out", default="out/dry_run_report.md")
    d.add_argument("--featured", type=int, default=74055852, help="simulated featured service (appointment type id)")
    d.add_argument("--no-featured", action="store_true")
    d.add_argument("--winback-offer", help='simulated win-back offer text, e.g. "$25 off your next service"')
    d.add_argument("--winback-code", help="simulated win-back offer code, e.g. WELCOME25")
    sc = sub.add_parser("selfcheck", help="DB, migrations, settings, AI CLIs, APIs")
    sc.add_argument("--fake", action="store_true", help="skip the network checks")
    sc.add_argument("--quick", action="store_true", help="DB + last heartbeat only (container healthcheck)")
    sc.add_argument("--ai", action="store_true", help="send one tiny prompt to each AI provider")
    e = sub.add_parser("explain", help="why a client would / wouldn't be messaged now")
    e.add_argument("client_key")
    e.add_argument("--fake", action="store_true")
    a = p.parse_args(argv)
    return {"scheduler": _cmd_scheduler, "job": _cmd_job, "dry-run": _cmd_dry_run, "selfcheck": _cmd_selfcheck,
            "explain": _cmd_explain}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

"""Job runner: advisory locks, settings per run, growth.runs heartbeat, ops.events on failure / daily summary."""

from __future__ import annotations

import traceback
from datetime import datetime, timezone
from typing import Any, Callable

from psycopg.types.json import Jsonb

from . import db, log as logmod, settings as settings_mod
from .ai.providers import Provider, build_providers
from .ai.runner import AiRunner
from .clients import Apis, build_real
from .core import events, locks, window
from .flows.rebook import catalog as catalog_mod, plan, send, sync, track
from .flows.rebook.graph import WritingGraph

log = logmod.get("hqgrowth.jobs")
FLOW = "rebook"
JOBS = ("sync_catalog", "sync_visits", "sync_visits_full", "plan", "send", "track")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def build_ctx(conn: Any, s: Any, apis: Apis, now: datetime, run_id: int | None,
              providers: list[Provider] | None = None) -> plan.Ctx:
    rules = catalog_mod.load_rules()
    provs = providers if providers is not None else build_providers(s)
    runner = AiRunner.from_settings(s, provs, conn=conn)
    graph = WritingGraph(runner, max_attempts=s.AI_MAX_ATTEMPTS, review_touch2=s.AI_REVIEW_TOUCH2,
                         split_on_bad_batch=s.AI_SPLIT_ON_BAD_BATCH)
    return plan.Ctx(conn=conn, settings=s, apis=apis, rules=rules, now=now, run_id=run_id, graph=graph, runner=runner)


def _job_fn(name: str) -> Callable[[plan.Ctx], dict[str, Any]]:
    def sync_catalog_fn(ctx: plan.Ctx) -> dict[str, Any]:
        if ctx.apis.acuity is None:
            raise RuntimeError("Acuity is not configured (ACUITY_USER_ID / ACUITY_API_KEY)")
        return catalog_mod.sync_catalog(ctx.conn, ctx.apis.acuity, ctx.rules, now=ctx.now, run_id=ctx.run_id)

    def sync_visits_fn(ctx: plan.Ctx, full: bool = False) -> dict[str, Any]:
        if ctx.apis.acuity is None:
            raise RuntimeError("Acuity is not configured (ACUITY_USER_ID / ACUITY_API_KEY)")
        return sync.sync_visits(ctx.conn, ctx.apis.acuity, ctx.rules, ctx.settings, now=ctx.now, full=full)

    def plan_fn(ctx: plan.Ctx) -> dict[str, Any]:
        return plan.run_plan(ctx)

    return {
        "sync_catalog": sync_catalog_fn,
        "sync_visits": sync_visits_fn,
        "sync_visits_full": lambda ctx: sync_visits_fn(ctx, full=True),
        "plan": plan_fn,
        "send": send.run_send,
        "track": track.run_track,
    }[name]


def run_job(name: str, *, conn: Any | None = None, apis: Apis | None = None, now: datetime | None = None,
            providers: list[Provider] | None = None, require_send_day: bool = False) -> dict[str, Any]:
    if name not in JOBS:
        raise ValueError(f"unknown job {name!r}; one of {', '.join(JOBS)}")
    own_conn = conn is None
    conn = conn or db.connect()
    now = now or _now()
    record = "sync_visits" if name == "sync_visits_full" else name
    try:
        s = settings_mod.load(conn)
        if require_send_day and not window.is_send_day(now, s):
            return {"skipped": "not a send day"}
        with locks.advisory(conn, locks.locks_for(record)) as got:
            if not got:
                log.info("job %s skipped: another job holds the lock", name)
                return {"skipped": "another job is running"}
            run_id = conn.execute("INSERT INTO growth.runs (job, started_at) VALUES (%s, %s) RETURNING id",
                                  (record, now)).fetchone()["id"]
            the_apis = apis or build_real()
            try:
                ctx = build_ctx(conn, s, the_apis, now, run_id, providers)
                counts = _job_fn(name)(ctx)
                conn.execute("UPDATE growth.runs SET finished_at = now(), ok = true, counts = %s WHERE id = %s",
                             (Jsonb(_clean(counts)), run_id))
                log.info("job %s ok: %s", name, _short(counts))
                _daily_summary(conn, record, run_id, counts, now)
                return counts
            except Exception as e:
                err = logmod.mask(f"{type(e).__name__}: {e}")[:500]
                log.error("job %s failed: %s", name, err)
                log.debug(logmod.mask(traceback.format_exc()))
                conn.execute("UPDATE growth.runs SET finished_at = now(), ok = false, error = %s WHERE id = %s",
                             (err, run_id))
                prev = conn.execute("SELECT ok FROM growth.runs WHERE job = %s AND id < %s AND finished_at IS NOT NULL "
                                    "ORDER BY id DESC LIMIT 1", (record, run_id)).fetchone()
                twice = prev is not None and prev["ok"] is False
                events.emit(conn, flow_key=FLOW, kind="error", code="job_failed", severity="critical",
                            title=f"Rebook job {record} failed: {type(e).__name__}"[:119],
                            dedupe_key=f"rebook:job_failed:{record}:{run_id}", needs_action=twice,
                            body=err, data={"reason": err, "run_id": run_id})
                return {"error": err}
            finally:
                if apis is None:
                    the_apis.close()
    finally:
        if own_conn:
            conn.close()


def _daily_summary(conn: Any, job: str, run_id: int, counts: dict[str, Any], now: datetime) -> None:
    events.emit(conn, flow_key=FLOW, kind="outcome", code="run_summary", subject_type="job", subject_id=job,
                title=f"Rebook {job}: first run today ok", dedupe_key=f"rebook:run_summary:{job}:{events.la_date(now)}",
                data={"reason": _short(counts), "checks": _clean(counts), "run_id": run_id})


def _short(counts: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in counts.items() if not isinstance(v, dict))[:300]


def _clean(v: Any) -> Any:
    return events._clean(v)

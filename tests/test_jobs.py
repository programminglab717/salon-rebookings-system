import logging
import re
from datetime import timedelta

from conftest import FIXTURES, NOW
from hqgrowth import jobs
from hqgrowth.clients import Apis
from hqgrowth.clients.fakes import FakeAcuity, FakeGhl, FakeReachInbox, FakeShopify
from hqgrowth.core import locks
from hqgrowth.flows.rebook.fake_ai import fake_provider

NOON = NOW + timedelta(hours=2)


def apis():
    return Apis(FakeAcuity.from_fixtures(FIXTURES), FakeGhl(), FakeReachInbox(), FakeShopify(), fake=True)


def test_full_job_cycle_with_fakes_and_clean_logs(db, caplog):
    caplog.set_level(logging.DEBUG)
    a = apis()
    for name in ("sync_catalog", "sync_visits"):
        assert "error" not in jobs.run_job(name, conn=db, apis=a, now=NOW)
    counts = jobs.run_job("plan", conn=db, apis=a, now=NOW, providers=[fake_provider()])
    assert counts["new_cycles"] == 40 and counts["drafts"].get("ready", 0) >= 35
    db.execute("UPDATE growth.runs SET finished_at = %s WHERE job = 'sync_visits'", (NOON,))
    sent = jobs.run_job("send", conn=db, apis=a, now=NOON, providers=[fake_provider()])
    assert sent.get("shadow") == 8                              # MAX_SENDS_PER_TICK
    assert "send_sms" not in a.ghl.names() and not a.reachinbox.calls
    jobs.run_job("track", conn=db, apis=a, now=NOON + timedelta(minutes=30), providers=[fake_provider()])
    runs = db.execute("SELECT job, ok FROM growth.runs ORDER BY id").fetchall()
    assert all(r["ok"] for r in runs if r["job"] != "sync_visits" or r["ok"] is not None)
    assert db.execute("SELECT count(*) AS n FROM ops.events WHERE code = 'run_summary'").fetchone()["n"] >= 4
    for rx in (r"\+1\d{10}", r"\b\d{10}\b", r"[\w.+-]+@example\.com"):
        assert not re.search(rx, caplog.text), rx


def test_job_failure_writes_runs_and_event_and_needs_action_on_second(db):
    a = apis()
    a.acuity.fail_reads = RuntimeError("acuity down")
    out = jobs.run_job("sync_catalog", conn=db, apis=a, now=NOW)
    assert "error" in out
    r = db.execute("SELECT ok, error FROM growth.runs").fetchone()
    assert r["ok"] is False and "acuity down" in r["error"]
    jobs.run_job("sync_catalog", conn=db, apis=a, now=NOW)
    evs = db.execute("SELECT needs_action, severity FROM ops.events WHERE code = 'job_failed' ORDER BY id").fetchall()
    assert [e["needs_action"] for e in evs] == [False, True] and evs[0]["severity"] == "critical"


def test_lock_prevents_overlap(db, pg_urls):
    from hqgrowth import db as dbmod

    other = dbmod.connect(pg_urls["app"])
    try:
        with locks.advisory(other, ["pipeline"]) as got:
            assert got
            out = jobs.run_job("send", conn=db, apis=apis(), now=NOON)
            assert out == {"skipped": "another job is running"}
    finally:
        other.close()


def test_plan_skips_on_non_send_day(db):
    sunday = NOW + timedelta(days=4)
    assert jobs.run_job("plan", conn=db, apis=apis(), now=sunday, require_send_day=True) == {"skipped": "not a send day"}


def test_unknown_job():
    import pytest

    with pytest.raises(ValueError):
        jobs.run_job("nope")

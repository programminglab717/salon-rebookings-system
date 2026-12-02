"""The ops.rb_* dashboard functions (migration 002), called as hq_dash_app like the dashboard does."""

from datetime import timedelta

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import FIXTURES, NOW, ROOT
from hqgrowth import settings as S
from hqgrowth.clients.fakes import FakeAcuity
from hqgrowth.flows.rebook.catalog import sync_catalog

ACTOR = "owner@example.com"


@pytest.fixture()
def dash(pg_urls, db, rules):
    sync_catalog(db, FakeAcuity.from_fixtures(FIXTURES), rules, now=NOW)
    c = psycopg.connect(pg_urls["dash"], autocommit=True, row_factory=dict_row)
    yield c
    c.close()


def call(c, fn, *args):
    ph = ", ".join(["%s"] * len(args))
    return c.execute(f"SELECT ops.{fn}({ph}) AS r", args).fetchone()["r"]


def monday(c, weeks=0):
    return c.execute("""SELECT ((now() AT TIME ZONE 'America/Los_Angeles')::date
                         - (extract(isodow FROM (now() AT TIME ZONE 'America/Los_Angeles')::date)::int - 1)
                         + 7 * %s) AS d""", (weeks,)).fetchone()["d"]


def test_upsert_week_and_refusals(dash):
    wk = monday(dash, 1)
    assert call(dash, "rb_upsert_week", wk, 74055852, "Holiday glam", "$20 off this service", "glam20", None,
                "all", True, None, ACTOR) == "saved"
    row = dash.execute("SELECT * FROM growth.weekly_focus").fetchone()
    assert row["offer_code"] == "GLAM20" and row["updated_by"] == ACTOR
    with pytest.raises(psycopg.errors.RaiseException, match="not bookable"):
        call(dash, "rb_upsert_week", wk, 74871614, None, None, None, None, "all", True, None, ACTOR)   # private color
    with pytest.raises(psycopg.errors.RaiseException, match="past weeks"):
        call(dash, "rb_upsert_week", monday(dash, -1), 74055852, None, None, None, None, "all", True, None, ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="Monday"):
        call(dash, "rb_upsert_week", wk + timedelta(days=1), 74055852, None, None, None, None, "all", True, None, ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="describe the offer"):
        call(dash, "rb_upsert_week", wk, 74055852, None, None, "CODE1", None, "all", True, None, ACTOR)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        dash.execute("INSERT INTO growth.weekly_focus (week_start, appt_type_id) VALUES (%s, 74055852)", (wk,))
    assert call(dash, "rb_delete_week", wk, ACTOR) == "cleared"
    assert call(dash, "rb_delete_week", wk, ACTOR) == "nothing to clear"
    with pytest.raises(psycopg.errors.RaiseException, match="past weeks"):
        call(dash, "rb_delete_week", monday(dash, -1), ACTOR)


def test_operator_settings(dash, db):
    assert call(dash, "rb_set_setting", "WINBACK_OFFER_TEXT", "$25 off your next service with a code", ACTOR) == "saved"
    with pytest.raises(psycopg.errors.RaiseException, match="set the code first"):
        call(dash, "rb_set_setting", "WINBACK_OFFER_ENABLED", "yes", ACTOR)
    assert call(dash, "rb_set_setting", "WINBACK_OFFER_CODE", "welcome25", ACTOR) == "saved"
    assert call(dash, "rb_set_setting", "WINBACK_OFFER_ENABLED", "YES", ACTOR) == "saved"
    with pytest.raises(psycopg.errors.RaiseException, match="letters, digits"):
        call(dash, "rb_set_setting", "WINBACK_OFFER_CODE", "bad code!", ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="too long"):
        call(dash, "rb_set_setting", "WINBACK_OFFER_TERMS", "x" * 161, ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="operators cannot change SEND_MODE"):
        call(dash, "rb_set_setting", "SEND_MODE", "live", ACTOR)
    s = S.load(db, env={})
    assert s.WINBACK_OFFER_ENABLED and s.WINBACK_OFFER_CODE == "WELCOME25"
    assert dash.execute("SELECT count(*) AS n FROM ops.events WHERE code = 'set_setting'").fetchone()["n"] == 3


def test_admin_settings(dash, db):
    assert call(dash, "rb_set_admin_setting", "SEND_DAYS", "wed, tue,Sat", ACTOR) == "saved"
    assert dash.execute("SELECT value FROM growth.settings WHERE key = 'SEND_DAYS'").fetchone()["value"] == "Tue,Wed,Sat"
    with pytest.raises(psycopg.errors.RaiseException, match="between 09:00 and 20:00"):
        call(dash, "rb_set_admin_setting", "SEND_START", "08:00", ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="start before it ends"):
        call(dash, "rb_set_admin_setting", "SEND_START", "19:00", ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="1-100"):
        call(dash, "rb_set_admin_setting", "MAX_NEW_CYCLES_PER_DAY", "500", ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="not an admin setting"):
        call(dash, "rb_set_admin_setting", "WINBACK_OFFER_TEXT", "x", ACTOR)
    assert call(dash, "rb_set_admin_setting", "SEND_MODE", "live", ACTOR) == "saved"
    # the env is still the floor
    assert S.load(db, env={"SEND_MODE": "shadow"}).SEND_MODE == "shadow"
    assert S.load(db, env={"SEND_MODE": "live"}).SEND_MODE == "live"
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        dash.execute("SELECT ops.rb__save_setting('SEND_MODE', 'live', 'x', 'y')")


def _message(db, status="needs_review"):
    db.execute("""INSERT INTO growth.clients (client_key, first_name) VALUES ('+13235550001', 'Kiara')""")
    cid = db.execute("""INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, service_type_id, service_name,
                          service_link) VALUES ('+13235550001', 'live', 'recent', 'rebook', 87792196,
                          'Sew-In Maintenance', 'https://x') RETURNING id""").fetchone()["id"]
    mid = db.execute("""INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for, status,
                          sms_text) VALUES (%s, '+13235550001', 1, '{sms}', now(), %s, 'Hair Queen LA: Hi Kiara! x
                          Reply STOP to end') RETURNING id""", (cid, status)).fetchone()["id"]
    db.execute("""INSERT INTO ops.events (flow_key, kind, code, title, needs_action, dedupe_key)
                  VALUES ('rebook', 'outcome', 'needs_review', 't', true, %s)""", (f"rebook:needs_review:{mid}",))
    return cid, mid


def test_approve_and_discard_message(dash, db):
    _, mid = _message(db)
    with pytest.raises(psycopg.errors.RaiseException, match="must start with"):
        call(dash, "rb_approve_message", mid, "Hi Kiara", None, None, ACTOR)
    assert call(dash, "rb_approve_message", mid, "Hair Queen LA: Hi Kiara! Edited. Reply STOP to end", None, None,
                ACTOR) == "approved"
    m = db.execute("SELECT * FROM growth.messages WHERE id = %s", (mid,)).fetchone()
    assert m["status"] == "approved" and m["edited"] and m["approved_by"] == ACTOR
    ev = db.execute("SELECT resolved_at FROM ops.events WHERE dedupe_key = %s", (f"rebook:needs_review:{mid}",)).fetchone()
    assert ev["resolved_at"] is not None
    assert call(dash, "rb_discard_message", mid, ACTOR, "not needed") == "discarded"
    with pytest.raises(psycopg.errors.RaiseException, match="cannot be discarded"):
        call(dash, "rb_discard_message", mid, ACTOR, None)


def test_pause_resume_client(dash, db):
    cid, mid = _message(db, status="ready")
    assert call(dash, "rb_pause_client", "+13235550001", ACTOR, "asked") == "paused"
    assert db.execute("SELECT status FROM growth.cycles WHERE id = %s", (cid,)).fetchone()["status"] == "stopped"
    assert db.execute("SELECT status FROM growth.messages WHERE id = %s", (mid,)).fetchone()["status"] == "discarded"
    assert call(dash, "rb_pause_client", "+13235550001", ACTOR, None) == "already paused"
    assert call(dash, "rb_resume_client", "+13235550001", ACTOR) == "resumed"
    with pytest.raises(psycopg.errors.RaiseException, match="not paused"):
        call(dash, "rb_resume_client", "+13235550001", ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="not found"):
        call(dash, "rb_pause_client", "+19999999999", ACTOR, None)


def test_add_suppression(dash, db):
    assert call(dash, "rb_add_suppression", "sms", "(323) 555-0101", "asked", ACTOR) == "added"
    assert call(dash, "rb_add_suppression", "all", " Kiara@Example.com ", None, ACTOR) == "added"
    assert call(dash, "rb_add_suppression", "sms", "+1 323 555 0101", None, ACTOR) == "already on the list"
    rows = {(r["channel"], r["value"]) for r in db.execute("SELECT * FROM growth.suppressions").fetchall()}
    assert rows == {("sms", "+13235550101"), ("all", "kiara@example.com")}
    with pytest.raises(psycopg.errors.RaiseException, match="10-digit"):
        call(dash, "rb_add_suppression", "sms", "555-0101", None, ACTOR)
    with pytest.raises(psycopg.errors.RaiseException, match="cannot be suppressed for SMS"):
        call(dash, "rb_add_suppression", "sms", "x@example.com", None, ACTOR)


def test_dashboard_can_read_growth_and_seed_loads(admin, dash):
    admin.execute((ROOT / "tests" / "seed_dashboard.sql").read_text())
    for t in ("clients", "cycles", "messages", "weekly_focus", "runs", "ai_calls", "ai_provider_state",
              "service_catalog", "family_audience", "salon_visits", "settings", "suppressions"):
        dash.execute(f"SELECT count(*) FROM growth.{t}")
    n = dash.execute("SELECT count(*) AS n FROM growth.messages WHERE status = 'needs_review'").fetchone()["n"]
    assert n >= 1

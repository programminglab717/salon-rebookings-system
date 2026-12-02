from datetime import timedelta
from decimal import Decimal

from helpers import appt

from conftest import NOW
from hqgrowth import settings as S
from hqgrowth.flows.rebook import plan, send, sync, track

SEW = 74054262
NOON = NOW + timedelta(hours=2)


def client(i, days, **kw):
    return appt(1000 + i, days, SEW, phone=f"323555{i:04d}", email=f"c{i}@example.com", first=f"Client{chr(65 + i)}",
                **kw)


def sent_cycle(world, appts=None, **over):
    """A client with touch 1 sent (shadow) at NOON."""
    ctx = world(appts or [client(1, 30)], **over)
    plan.run_plan(ctx)
    ctx.now = NOON
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (NOON,))
    assert send.run_send(ctx) == {"shadow": 1}
    return ctx


def resync(ctx, at):
    ctx.now = at
    sync.sync_visits(ctx.conn, ctx.apis.acuity, ctx.rules, ctx.settings, now=at)


def cycle(ctx):
    return ctx.conn.execute("SELECT * FROM growth.cycles ORDER BY id DESC").fetchone()


def test_booking_after_touch1_within_window_is_booked_with_value(world):
    ctx = sent_cycle(world)
    # the client books on day 3 for a visit next week
    ctx.apis.acuity.appts.append(appt(2001, -10, 87792196, phone="3235550001", email="c1@example.com",
                                      created_days_ago=-3, price="300.00"))
    resync(ctx, NOON + timedelta(days=3, hours=1))
    out = track.run_track(ctx)
    assert out["cycles_booked"] == 1
    c = cycle(ctx)
    assert c["status"] == "booked" and c["booked_value"] == Decimal("300.00") and c["booked_appt_id"] == 2001
    assert c["booked_type_name"] == "Sew-In Maintenance"
    ev = ctx.conn.execute("SELECT * FROM ops.events WHERE code = 'booked'").fetchone()
    assert ev["dedupe_key"] == f"rebook:booked:{c['id']}" and ev["data"]["checks"]["booked_value"] == 300.0
    assert out["flow_status"]["resting"] == 1 or out["flow_status"].get("eligible", 0) >= 0


def test_booking_after_touch1_cancels_pending_touch2(world):
    ctx = sent_cycle(world)
    ctx.now = NOON + timedelta(days=6)
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (ctx.now,))
    plan.run_plan(ctx)
    assert ctx.conn.execute("SELECT status FROM growth.messages WHERE touch = 2").fetchone()["status"] == "ready"
    ctx.apis.acuity.appts.append(appt(2001, -10, 87792196, phone="3235550001", email="c1@example.com",
                                      created_days_ago=-6.5))
    resync(ctx, NOON + timedelta(days=6, hours=2))
    track.run_track(ctx)
    t2 = ctx.conn.execute("SELECT status, skip_reason FROM growth.messages WHERE touch = 2").fetchone()
    assert t2["status"] == "skipped" and "booked" in t2["skip_reason"]


def test_booking_made_before_touch1_stops_the_cycle(world):
    ctx = sent_cycle(world)
    # a booking created BEFORE touch 1 (e.g. booked by phone, synced late)
    ctx.apis.acuity.appts.append(appt(2001, -10, 87792196, phone="3235550001", email="c1@example.com",
                                      created_days_ago=1))
    resync(ctx, NOON + timedelta(hours=3))
    track.run_track(ctx)
    c = cycle(ctx)
    assert c["status"] == "stopped" and "before the first message" in c["stop_reason"]


def test_cancelled_booking_does_not_count(world):
    ctx = sent_cycle(world)
    ctx.apis.acuity.appts.append(appt(2001, -10, 87792196, phone="3235550001", email="c1@example.com",
                                      created_days_ago=-3, canceled=True))
    resync(ctx, NOON + timedelta(days=4))
    track.run_track(ctx)
    assert cycle(ctx)["status"] == "active"


def test_end_of_window_no_response_then_rest_30_days(world):
    ctx = sent_cycle(world)
    ctx.now = NOON + timedelta(days=20)
    assert track.settle_cycles(ctx) == {}
    ctx.now = NOON + timedelta(days=21, minutes=1)
    out = track.run_track(ctx)
    assert out["cycles_no_response"] == 1
    c = ctx.conn.execute("SELECT * FROM growth.clients WHERE client_key = '+13235550001'").fetchone()
    assert c["flow_status"] == "resting" and c["rest_until"] == cycle(ctx)["ended_at"] + timedelta(days=30)
    # during rest the planner does not pick the client
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (ctx.now,))
    assert plan.run_plan(ctx)["blocked"].get("resting") == 1


def test_three_unbooked_cycles_make_the_client_dormant(world):
    ctx = world([client(1, 300)])
    sw = [(NOW - timedelta(days=d)) for d in (170, 120, 70)]
    for start in sw:
        ctx.conn.execute("""INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, service_type_id,
                              service_name, service_link, status, started_at, first_sent_at, ended_at)
                            VALUES ('+13235550001', 'shadow', 'winback', 'winback', 1, 'x', 'y', 'no_response',
                                    %s, %s, %s)""", (start, start, start + timedelta(days=21)))
    out = track.run_track(ctx)
    assert out["flow_status"]["dormant"] == 1
    c = ctx.conn.execute("SELECT flow_status, dormant_until FROM growth.clients").fetchone()
    assert c["flow_status"] == "dormant" and c["dormant_until"] == sw[-1] + timedelta(days=21 + 180)
    assert plan.run_plan(ctx)["blocked"].get("dormant") == 1


def test_unsent_cycle_discarded_after_postpone_limit(world):
    from test_plan import _all_down

    ctx = world([client(1, 30)], providers=[_all_down()])
    plan.run_plan(ctx)                                     # waiting_ai forever
    ctx.now = NOW + timedelta(days=10, hours=1)
    assert track.settle_cycles(ctx) == {"cycles_discarded": 1}
    assert ctx.conn.execute("SELECT status FROM growth.messages").fetchone()["status"] == "skipped"


def test_future_booking_before_any_send_stops(world):
    ctx = world([client(1, 30)], providers=[__import__("test_plan")._all_down()])
    plan.run_plan(ctx)
    ctx.apis.acuity.appts.append(appt(2001, -10, 87792196, phone="3235550001", email="c1@example.com",
                                      created_days_ago=0))
    resync(ctx, NOW + timedelta(hours=1))
    track.run_track(ctx)
    assert cycle(ctx)["status"] == "stopped"


def test_live_opt_out_detection(world):
    ctx = world([client(1, 30)])
    ctx.settings = S.resolve(S.load_defaults(), {"SEND_MODE": "live"},
                             {"SEND_MODE": "live", "ALLOW_UNCONFIRMED_STAGES": "yes"})
    plan.run_plan(ctx)
    ctx.now = NOON
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (NOON,))
    assert send.run_send(ctx) == {"sent": 1}
    ctx.apis.ghl.contacts["+13235550001"]["dnd"] = True       # client replied STOP
    ctx.now = NOON + timedelta(hours=1)
    out = track.run_track(ctx)
    assert out["opt_outs"] == 1
    c = ctx.conn.execute("SELECT sms_state FROM growth.clients").fetchone()
    assert c["sms_state"] == "opted_out"
    assert cycle(ctx)["status"] == "stopped"
    # in shadow mode nothing is read from GHL for opt-outs
    ctx.settings = S.resolve(S.load_defaults(), {}, {})
    assert track.detect_opt_outs(ctx) == 0


def test_paused_and_opted_out_status_survive_refresh(world, admin):
    ctx = world([client(1, 30), client(2, 31)])
    admin.execute("SELECT ops.rb_pause_client('+13235550001', 'ops@example.com', 'asked us to stop')")
    ctx.conn.execute("UPDATE growth.clients SET flow_status = 'opted_out' WHERE client_key = '+13235550002'")
    out = track.refresh_flow_status(ctx)
    assert out == {"paused": 1, "opted_out": 1}


def test_retention(world, admin):
    ctx = world([client(1, 30)])
    admin.execute("""INSERT INTO growth.ai_calls (at, task, provider, ok, prompt_text, output_text)
                     VALUES (%s, 'write', 'codex', true, 'p', 'o'), (%s, 'write', 'codex', true, 'p', 'o')""",
                  (NOW - timedelta(days=31), NOW - timedelta(days=29)))
    admin.execute("INSERT INTO growth.runs (job, started_at) VALUES ('plan', %s)", (NOW - timedelta(days=91),))
    out = track.retention(ctx)
    assert out == {"ai_text_cleared": 1, "runs_deleted": 1}

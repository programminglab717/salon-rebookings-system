import hashlib
from datetime import timedelta

from helpers import appt

from conftest import NOW
from hqgrowth import settings as S
from hqgrowth.clients.base import ApiError, SendTimeout
from hqgrowth.flows.rebook import plan, send

SEW = 74054262
NOON = NOW + timedelta(hours=2)          # Wed 12:00 LA, inside the window


def client(i, days, email="default", **kw):
    email = f"c{i}@example.com" if email == "default" else email
    return appt(1000 + i, days, SEW, phone=f"323555{i:04d}", email=email, first=f"Client{chr(65 + i)}", **kw)


def live(ctx, **over):
    ctx.settings = S.resolve(S.load_defaults(), {"SEND_MODE": "live"},
                             {"SEND_MODE": "live", "ALLOW_UNCONFIRMED_STAGES": "yes",
                              "REACHINBOX_CAMPAIGN_ID": "999", **over})
    return ctx


def planned(world, appts=None, live_mode=False, **over):
    ctx = world(appts or [client(1, 30)], REACHINBOX_CAMPAIGN_ID="999", **over)
    if live_mode:
        live(ctx, **over)
    plan.run_plan(ctx)
    ctx.now = NOON
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s WHERE job = 'sync_visits'", (NOON,))
    return ctx


def msg(ctx, touch=1):
    return ctx.conn.execute("SELECT * FROM growth.messages WHERE touch = %s ORDER BY id", (touch,)).fetchone()


# ---------------------------------------------------------------- shadow
def test_shadow_never_calls_send_methods(world):
    ctx = planned(world)
    counts = send.run_send(ctx)
    assert counts == {"shadow": 1}
    assert "upsert_contact" not in ctx.apis.ghl.names() and "send_sms" not in ctx.apis.ghl.names()
    assert "add_tags" not in ctx.apis.ghl.names()
    assert ctx.apis.reachinbox.calls == []
    m = msg(ctx)
    assert m["status"] == "shadow" and not m["sms_sent"] and not m["email_sent"] and m["sent_at"] == NOON
    calls = [c["call"] for c in m["decision"]["shadow_calls"]]
    assert "send_sms" in calls and "find_lead/delete_lead/add_lead" in calls
    assert m["decision"]["rule"] == "OK"
    assert ctx.conn.execute("SELECT count(*) AS n FROM public.ig_followup_sends").fetchone()["n"] == 0
    cyc = ctx.conn.execute("SELECT * FROM growth.cycles").fetchone()
    assert cyc["touches_sent"] == 1 and cyc["first_sent_at"] == NOON
    ev = ctx.conn.execute("SELECT * FROM ops.events WHERE code = 'shadow'").fetchone()
    assert ev["dedupe_key"] == f"rebook:shadow:{m['id']}" and "ClientB" in ev["title"] and "555" not in ev["title"]
    assert set(ev["data"]) >= {"variant", "cycle_type", "service", "touch", "channels", "reason", "checks", "run_id"}
    c = ctx.conn.execute("SELECT last_message_at FROM growth.clients WHERE client_key = '+13235550001'").fetchone()
    assert c["last_message_at"] is None                      # only live sends count


def test_live_settings_but_shadow_cycle_stays_shadow(world):
    ctx = planned(world)
    live(ctx)
    send.run_send(ctx)
    assert msg(ctx)["status"] == "shadow" and "send_sms" not in ctx.apis.ghl.names()


def test_outside_window_nothing_happens(world):
    ctx = planned(world)
    ctx.now = NOW + timedelta(days=4)          # Sunday
    assert send.run_send(ctx) == {"skipped": "outside the send window"}
    ctx.now = NOW - timedelta(hours=2)         # 08:00 LA
    assert send.run_send(ctx) == {"skipped": "outside the send window"}
    assert msg(ctx)["status"] == "ready"


# ---------------------------------------------------------------- live
def test_live_sends_sms_then_email_and_writes_ledger(world):
    ctx = planned(world, live_mode=True)
    assert send.run_send(ctx) == {"sent": 1}
    names = ctx.apis.ghl.names()
    assert names.index("upsert_contact") < names.index("send_sms") < names.index("add_tags")
    assert names.count("send_sms") == 1
    up = [c for c in ctx.apis.ghl.calls if c[0] == "upsert_contact"][0][1]
    assert up == {"phone": "+13235550001", "first_name": "ClientB"}          # new contact: first name sent
    assert ctx.apis.reachinbox.names() == ["find_lead", "add_lead"]
    add = [c for c in ctx.apis.reachinbox.calls if c[0] == "add_lead"][0][1]
    assert add["campaign_id"] == "999" and add["body_html"].startswith("<p>Hi ClientB,")
    m = msg(ctx)
    assert m["status"] == "sent" and m["sms_sent"] and m["email_sent"] and m["ghl_message_id"]
    led = ctx.conn.execute("SELECT * FROM public.ig_followup_sends").fetchall()
    assert len(led) == 1 and led[0]["channel"] == "sms" and led[0]["contact_id"] == "rebook:+13235550001"
    assert led[0]["address"] == hashlib.sha256(b"+13235550001").hexdigest()
    c = ctx.conn.execute("SELECT last_message_at FROM growth.clients WHERE client_key = '+13235550001'").fetchone()
    assert c["last_message_at"] == NOON
    assert ctx.conn.execute("SELECT count(*) AS n FROM ops.events WHERE code = 'sent'").fetchone()["n"] == 1


def test_existing_ghl_contact_is_not_changed(world):
    ctx = planned(world, live_mode=True)
    ctx.apis.ghl.contacts["+13235550001"] = {"id": "g-1", "firstName": "Someone", "dnd": False, "dndSettings": {}}
    send.run_send(ctx)
    up = [c for c in ctx.apis.ghl.calls if c[0] == "upsert_contact"][0][1]
    assert up["first_name"] is None
    assert ctx.conn.execute("SELECT ghl_contact_id FROM growth.clients WHERE client_key = '+13235550001'"
                            ).fetchone()["ghl_contact_id"] == "g-1"


def test_email_error_does_not_block_sms(world):
    ctx = planned(world, live_mode=True)
    ctx.apis.reachinbox.fail_sends = ApiError("reachinbox", 500, "boom")
    send.run_send(ctx)
    m = msg(ctx)
    assert m["status"] == "sent" and m["sms_sent"] and not m["email_sent"] and "ReachInbox error 500" in m["error"]
    ev = ctx.conn.execute("SELECT * FROM ops.events WHERE code = 'failed'").fetchone()
    assert ev["needs_action"]


def test_send_timeout_is_failed_and_never_retried(world):
    ctx = planned(world, live_mode=True)
    ctx.apis.ghl.fail_sends = SendTimeout("ghl", None, "timeout (may have been sent)", timeout=True)
    assert send.run_send(ctx) == {"failed": 1}
    assert ctx.apis.ghl.names().count("send_sms") == 1
    m = msg(ctx)
    assert m["status"] == "failed" and "timeout (may have been sent)" in m["error"] and not m["email_sent"]
    assert ctx.apis.reachinbox.calls == []                    # email held back when the SMS failed
    assert ctx.conn.execute("SELECT count(*) AS n FROM public.ig_followup_sends").fetchone()["n"] == 0
    assert ctx.conn.execute("SELECT status FROM growth.cycles").fetchone()["status"] == "stopped"
    # a later tick does not pick it up again
    assert send.run_send(ctx) == {}
    assert ctx.apis.ghl.names().count("send_sms") == 1


def test_dnd_on_upsert_marks_opted_out(world):
    ctx = planned(world, live_mode=True)
    ctx.apis.ghl.upsert_contact_result = {"id": "g-9", "dnd": False, "dndSettings": {"SMS": {"status": "active"}}}
    send.run_send(ctx)
    assert "send_sms" not in ctx.apis.ghl.names()
    c = ctx.conn.execute("SELECT sms_state FROM growth.clients WHERE client_key = '+13235550001'").fetchone()
    assert c["sms_state"] == "opted_out"
    m = msg(ctx)
    assert m["status"] == "sent" and m["email_sent"] and not m["sms_sent"]           # email still allowed
    assert ctx.conn.execute("SELECT count(*) AS n FROM ops.events WHERE code = 'opted_out'").fetchone()["n"] == 1


def test_phone_only_client_with_stale_sync_is_postponed(world):
    ctx = world([client(1, 30, email=None)])
    plan.run_plan(ctx)
    ctx.now = NOON                                   # visits synced 2 h ago, no email for a live Acuity check
    assert send.run_send(ctx) == {"postponed": 1}
    assert msg(ctx)["decision"]["rule"] == "P14"


def test_dnd_on_upsert_sms_only_is_skipped(world):
    ctx = world([client(1, 30, email=None)])
    live(ctx)
    plan.run_plan(ctx)
    ctx.now = NOON
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s WHERE job = 'sync_visits'", (NOON,))
    ctx.apis.ghl.upsert_contact_result = {"id": "g-9", "dnd": True}
    send.run_send(ctx)
    m = msg(ctx)
    assert m["status"] == "skipped" and not m["sms_sent"]
    assert ctx.conn.execute("SELECT status FROM growth.cycles").fetchone()["status"] == "stopped"


# ---------------------------------------------------------------- policy at send time
def test_postpone_p11_then_give_up_after_limit(world, admin):
    ctx = planned(world)
    sha = hashlib.sha256(b"+13235550001").hexdigest()
    admin.execute("INSERT INTO public.ig_followup_sends (contact_id, channel, address, sent_at) "
                  "VALUES ('maint:+13235550001', 'sms', %s, %s)", (sha, NOON - timedelta(hours=3)))
    assert send.run_send(ctx) == {"postponed": 1}
    m = msg(ctx)
    assert m["status"] == "postponed" and m["planned_for"] == NOON + timedelta(days=1)
    assert m["decision"]["rule"] == "P11"
    ev = ctx.conn.execute("SELECT dedupe_key FROM ops.events WHERE code = 'postponed'").fetchone()
    assert ev["dedupe_key"].endswith(":2026-12-02")
    # 13 days later it is still blocked (a fresh ledger row every day): touch 1 gives up, the cycle is discarded
    later = NOON + timedelta(days=13)          # Tue Dec 15
    admin.execute("INSERT INTO public.ig_followup_sends (contact_id, channel, address, sent_at) "
                  "VALUES ('ig:x', 'sms', %s, %s)", (sha, later - timedelta(hours=1)))
    ctx.conn.execute("UPDATE growth.messages SET planned_for = %s", (later - timedelta(minutes=1),))
    ctx.now = later
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (later,))
    ctx.conn.execute("UPDATE growth.messages SET facts = jsonb_set(facts, '{_meta,drafted_on}', '\"2026-12-15\"')")
    assert send.run_send(ctx) == {"skipped": 1}
    m = msg(ctx)
    assert m["status"] == "skipped" and "postponed for more than 10 days" in m["skip_reason"]
    if True:
        assert ctx.conn.execute("SELECT status FROM growth.cycles").fetchone()["status"] == "discarded"


def test_p3_booking_at_send_time_stops(world):
    ctx = planned(world)
    ctx.apis.acuity.appts.append(client(1, -5, created_days_ago=0))   # new future booking (not yet synced)
    assert send.run_send(ctx) == {"skipped": 1}
    m = msg(ctx)
    assert m["decision"]["rule"] == "P3" and "Has a booking" in m["skip_reason"]


def test_p13_sms_limit_postpones(world, admin):
    ctx = planned(world)
    sha = hashlib.sha256(b"+13235550001").hexdigest()
    for h in (30, 50):
        admin.execute("INSERT INTO public.ig_followup_sends (contact_id, channel, address, sent_at) "
                      "VALUES ('ig:1', 'sms', %s, %s)", (sha, NOON - timedelta(hours=h + 72)))
    ctx.settings = S.resolve(S.load_defaults(), {}, {"REACHINBOX_CAMPAIGN_ID": "999", "OTHER_FLOW_GAP_DAYS": "0"})
    send.run_send(ctx)
    assert msg(ctx)["decision"]["rule"] == "P13"


def test_daily_sms_cap_postpones_without_event(world):
    ctx = planned(world, MAX_SMS_PER_DAY="1")
    ctx.conn.execute("""INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, service_type_id,
                          service_name, service_link) VALUES ('+13235550001', 'live', 'recent', 'rebook', 1, 'x', 'y')
                        RETURNING id""")
    cid = ctx.conn.execute("SELECT max(id) AS id FROM growth.cycles").fetchone()["id"]
    ctx.conn.execute("""INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for, status,
                          sms_sent, sent_at) VALUES (%s, '+13235550001', 1, '{sms}', %s, 'sent', true, %s)""",
                     (cid, NOON, NOON - timedelta(hours=1)))
    ctx.conn.execute("UPDATE growth.cycles SET status = 'stopped' WHERE id = %s", (cid,))
    assert send.run_send(ctx) == {"postponed": 1}
    m = msg(ctx)
    assert m["decision"]["rule"] == "P15" and m["planned_for"].astimezone(S_LA()).strftime("%a %H:%M") == "Thu 10:30"
    assert ctx.conn.execute("SELECT count(*) AS n FROM ops.events WHERE code = 'postponed'").fetchone()["n"] == 0


def S_LA():
    from zoneinfo import ZoneInfo

    return ZoneInfo("America/Los_Angeles")


# ---------------------------------------------------------------- freshness + validation
def test_freshness_price_change_redrafts(world):
    ctx = planned(world)
    ctx.conn.execute("UPDATE growth.service_catalog SET price = 325 WHERE appt_type_id = 87792196")
    assert send.run_send(ctx) == {"redraft": 1}
    m = msg(ctx)
    assert m["status"] == "planned" and m["sms_text"] is None and "changed" in m["validation"]["redraft"]


def test_freshness_dated_facts_from_another_day(world):
    ctx = planned(world, availability={87792196: ["2026-12-03", "2026-12-05"]})
    assert msg(ctx)["facts"]["openings"]
    ctx.now = NOON + timedelta(days=1)
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (ctx.now,))
    assert send.run_send(ctx) == {"redraft": 1}


def test_edited_approved_draft_failing_checks_goes_back_to_review(world, admin):
    ctx = planned(world)
    ctx.conn.execute("UPDATE growth.messages SET status = 'needs_review' WHERE id = %s", (msg(ctx)["id"],))
    m = msg(ctx)
    admin.execute("SELECT ops.rb_approve_message(%s, %s, %s, %s, 'ops@example.com')",
                  (m["id"], "Hair Queen LA: Hi ClientB! Only 2 spots left this week! " + m["sms_text"].split(": ", 1)[1],
                   m["email_subject"], m["email_body_text"]))
    assert msg(ctx)["status"] == "approved" and msg(ctx)["edited"]
    assert send.run_send(ctx) == {"needs_review": 1}
    m2 = msg(ctx)
    assert m2["status"] == "needs_review" and any(p.startswith("A4") for p in m2["validation"]["problems"])


def test_touch2_replied_is_skipped_cycle_continues(world):
    ctx = planned(world)
    send.run_send(ctx)
    sent_at = msg(ctx)["sent_at"]
    ctx.now = NOON + timedelta(days=6)
    ctx.conn.execute("UPDATE growth.runs SET finished_at = %s", (ctx.now,))
    plan.run_plan(ctx)
    assert msg(ctx, 2)["status"] == "ready"
    ctx.apis.ghl.contacts["+13235550001"] = {"id": "g-1", "dnd": False}
    ctx.apis.ghl.messages["g-1"] = [{"direction": "inbound", "messageType": "TYPE_SMS",
                                     "dateAdded": (sent_at + timedelta(hours=2)).isoformat()}]
    assert send.run_send(ctx) == {"skipped": 1}
    m2 = msg(ctx, 2)
    assert m2["decision"]["rule"] == "F5"
    assert ctx.conn.execute("SELECT status FROM growth.cycles").fetchone()["status"] == "active"


def test_crash_in_one_message_does_not_block_others(world, monkeypatch):
    ctx = planned(world, [client(1, 30), client(2, 31)])
    real = send.process_message
    seen = []

    def boom(c, m, cat, synced):
        seen.append(m["id"])
        if len(seen) == 1:
            raise RuntimeError("bad row")
        return real(c, m, cat, synced)

    monkeypatch.setattr(send, "process_message", boom)
    assert send.run_send(ctx) == {"error": 1, "shadow": 1}

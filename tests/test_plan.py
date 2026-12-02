from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from helpers import appt

from conftest import NOW
from hqgrowth.ai.providers import FakeProvider, ProviderResult
from hqgrowth.flows.rebook import plan
from hqgrowth.flows.rebook.facts import Offer
from hqgrowth.flows.rebook.models import Client, CycleHistory, Visit
from hqgrowth.flows.rebook.segment import Focus

# ------------------------------------------------------------------------------------------- pure


def C(key, days, tid, fam, spend=300, **kw):
    last = NOW - timedelta(days=days)
    c = Client(client_key=key, first_name="Kiara", phone_e164=key, last_visit_at=last, last_type_id=tid,
               last_family=fam, types_12m=[tid], families_12m=[fam], spend_12m=Decimal(spend), visits_12m=1, **kw)
    c.history = [Visit(1, key, tid, "x", fam, last, None, Decimal(spend), "completed")]
    return c


def pick(clients, s, catalog, rules, hists=None, focus=None, weekly=None, winback=None, now=NOW):
    return plan.pick_candidates(clients, hists or {}, rules, catalog, s, now, focus=focus, weekly_offer=weekly,
                                winback_offer=winback)


def test_priority_rebook_then_winback_then_featured(settings_factory, catalog, rules):
    s = settings_factory()
    cs = [C("+13235550001", 200, 74054262, "sew_in", spend=900),        # winback
          C("+13235550002", 10, 74054569, "silk_press", spend=100),     # recent, not due -> featured
          C("+13235550003", 30, 74054262, "sew_in"),                    # rebook, overdue 9
          C("+13235550004", 50, 74054262, "sew_in"),                    # rebook, overdue 8 (new_install from 42)
          C("+13235550005", 120, 74054569, "silk_press", spend=50)]     # winback, more recent lapse
    focus = Focus(date(2026, 11, 30), 74055852, angle="Holiday glam")
    got = pick(cs, s, catalog, rules, focus=focus)
    assert [c.client.client_key[-1] for c in got.candidates] == ["3", "4", "5", "1", "2"]
    assert [c.cycle_type for c in got.candidates] == ["rebook", "rebook", "winback", "winback", "featured"]
    feat = got.candidates[-1]
    assert feat.service.appt_type_id == 74055852 and feat.uses_focus and feat.is_suggestion


def test_featured_equal_to_due_service_becomes_rebook_with_weekly_offer(settings_factory, catalog, rules):
    s = settings_factory()
    focus = Focus(date(2026, 11, 30), 87792196, offer_text="$20 off this service", offer_code="SEW20")
    weekly = Offer("weekly", "$20 off this service", "SEW20", None)
    got = pick([C("+13235550003", 30, 74054262, "sew_in")], s, catalog, rules, focus=focus, weekly=weekly)
    c = got.candidates[0]
    assert c.cycle_type == "rebook" and c.offer == weekly and c.uses_focus
    # a due client whose stage service differs from the focus: rebook without offer
    got = pick([C("+13235550004", 50, 74054262, "sew_in")], s, catalog, rules, focus=focus, weekly=weekly)
    assert got.candidates[0].offer is None and not got.candidates[0].uses_focus


def test_winback_offer_and_repeat_window(settings_factory, catalog, rules):
    s = settings_factory()
    wb = Offer("winback", "$25 off your next service", "WELCOME25", None)
    c = C("+13235550001", 200, 74054262, "sew_in")
    got = pick([c], s, catalog, rules, winback=wb)
    assert got.candidates[0].cycle_type == "winback" and got.candidates[0].offer == wb
    recent_wb = CycleHistory(last_winback_at=NOW - timedelta(days=100))
    got = pick([c], s, catalog, rules, hists={c.client_key: recent_wb}, winback=wb)
    assert not got.candidates and got.blocked["had a win-back in the last 180 days"] == 1
    old_wb = CycleHistory(last_winback_at=NOW - timedelta(days=181))
    assert pick([c], s, catalog, rules, hists={c.client_key: old_wb}).candidates[0].cycle_type == "winback"


def test_featured_for_winback_after_their_winback_and_gap_f3(settings_factory, catalog, rules):
    s = settings_factory()
    focus = Focus(date(2026, 11, 30), 79843393)   # quick weave: relevant to sew-in
    c = C("+13235550001", 200, 74054262, "sew_in")
    h = CycleHistory(last_winback_at=NOW - timedelta(days=60))
    got = pick([c], s, catalog, rules, hists={c.client_key: h}, focus=focus)
    assert got.candidates[0].cycle_type == "featured"
    h.last_featured_at = NOW - timedelta(days=20)                 # F3: 21-day gap
    got = pick([c], s, catalog, rules, hists={c.client_key: h}, focus=focus)
    assert not got.candidates and got.blocked["featured message in the last 21 days"] == 1
    h.last_featured_at = NOW - timedelta(days=21)
    assert pick([c], s, catalog, rules, hists={c.client_key: h}, focus=focus).candidates


def test_featured_audience_and_switches(settings_factory, catalog, rules):
    c = C("+13235550002", 10, 74054569, "silk_press")
    focus_recent = Focus(date(2026, 11, 30), 74055852, audience="winback")
    assert not pick([c], settings_factory(), catalog, rules, focus=focus_recent).candidates
    focus = Focus(date(2026, 11, 30), 74055852)
    assert not pick([c], settings_factory(FEATURED_ENABLED="no"), catalog, rules, focus=focus).candidates
    assert not pick([c], settings_factory(), catalog, rules, focus=replace(focus, active=False)).candidates
    irrelevant = Focus(date(2026, 11, 30), 74054323)               # tape-ins: not for silk press clients
    assert not pick([c], settings_factory(), catalog, rules, focus=irrelevant).candidates


def test_variant_switches(settings_factory, catalog, rules):
    a = C("+13235550003", 30, 74054262, "sew_in")
    b = C("+13235550001", 200, 74054262, "sew_in")
    got = pick([a, b], settings_factory(VARIANT_A_ENABLED="no"), catalog, rules)
    assert [x.cycle_type for x in got.candidates] == ["winback"] and got.blocked["variant A switched off"] == 1
    got = pick([a, b], settings_factory(VARIANT_B_ENABLED="no"), catalog, rules)
    assert [x.cycle_type for x in got.candidates] == ["rebook"]


@pytest.mark.parametrize("hist,client_kw,reason", [
    (CycleHistory(has_active=True), {}, "in a cycle"),                                              # F1
    (CycleHistory(last_ended_at=NOW - timedelta(days=29)), {}, "resting"),                           # F2
    (CycleHistory(last_discarded_at=NOW - timedelta(days=6)), {}, "resting"),
    (CycleHistory(unbooked_180d=3, last_no_response_end=NOW - timedelta(days=10)), {}, "dormant"),   # F4
    (CycleHistory(), {"excluded": True}, "excluded (staff / test / model)"),
    (CycleHistory(), {"flow_status": "paused"}, "paused"),
    (CycleHistory(), {"flow_status": "opted_out"}, "opted out"),
    (CycleHistory(), {"next_booking_at": NOW + timedelta(days=3)}, "has a booking"),
])
def test_flow_blocks(settings_factory, hist, client_kw, reason):
    c = C("+13235550003", 30, 74054262, "sew_in", **client_kw)
    assert plan.flow_block(c, hist, NOW, settings_factory()) == reason


@pytest.mark.parametrize("hist", [
    CycleHistory(last_ended_at=NOW - timedelta(days=30)),
    CycleHistory(last_discarded_at=NOW - timedelta(days=7)),
    CycleHistory(unbooked_180d=2, last_no_response_end=NOW - timedelta(days=10)),
    CycleHistory(unbooked_180d=3, last_no_response_end=NOW - timedelta(days=180)),
])
def test_flow_blocks_boundaries_pass(settings_factory, hist):
    assert plan.flow_block(C("+13235550003", 30, 74054262, "sew_in"), hist, NOW, settings_factory()) is None


def test_history_from_rows_counts_and_booking_reset():
    from hqgrowth.flows.rebook.store import history_from_rows

    c = C("+13235550003", 300, 74054262, "sew_in")
    rows = [{"status": "no_response", "cycle_type": "rebook", "started_at": NOW - timedelta(days=d),
             "ended_at": NOW - timedelta(days=d - 21), "first_sent_at": None, "booked_at": None} for d in (150, 100, 60)]
    h = history_from_rows(rows, c, NOW)
    assert h.unbooked_180d == 3 and h.last_no_response_end == NOW - timedelta(days=39)
    rows.append({"status": "booked", "cycle_type": "winback", "started_at": NOW - timedelta(days=90),
                 "ended_at": NOW - timedelta(days=85), "first_sent_at": NOW - timedelta(days=90),
                 "booked_at": NOW - timedelta(days=85)})
    h = history_from_rows(rows, c, NOW)
    assert h.unbooked_180d == 1 and h.last_winback_at == NOW - timedelta(days=90)
    rows.append({"status": "discarded", "cycle_type": "featured", "started_at": NOW - timedelta(days=2),
                 "ended_at": NOW - timedelta(days=1), "first_sent_at": None, "booked_at": None})
    rows.append({"status": "active", "cycle_type": "featured", "started_at": NOW, "ended_at": None,
                 "first_sent_at": NOW, "booked_at": None})
    h = history_from_rows(rows, c, NOW)
    assert h.has_active and h.last_discarded_at == NOW - timedelta(days=1) and h.last_featured_at == NOW


def test_touch1_planned_for_window(settings_factory):
    s = settings_factory()
    assert plan.touch1_planned_for(NOW, s).hour == 10                 # Wed 10:00 LA -> 10:30 today
    sunday = NOW + timedelta(days=4)
    assert plan.touch1_planned_for(sunday, s).strftime("%a") == "Tue"


# ------------------------------------------------------------------------------------------- DB job
SEW = 74054262


def sew_client(i, days, **kw):
    return appt(1000 + i, days, SEW, phone=f"323555{i:04d}", email=f"c{i}@example.com", first=f"Client{chr(65 + i)}",
                **kw)


def test_run_plan_creates_cycles_and_ready_drafts(world):
    ctx = world([sew_client(1, 30), sew_client(2, 200), appt(9, 30, 73797595, phone="3235559999", email=None)],
                REACHINBOX_CAMPAIGN_ID="999")
    counts = plan.run_plan(ctx)
    assert counts["new_cycles"] == 2
    cyc = {r["cycle_type"]: r for r in ctx.conn.execute("SELECT * FROM growth.cycles").fetchall()}
    assert set(cyc) == {"rebook", "winback"} and cyc["rebook"]["mode"] == "shadow"
    assert cyc["rebook"]["service_type_id"] == 87792196 and cyc["rebook"]["stage_key"] == "sew_in:maintenance"
    msgs = ctx.conn.execute("SELECT * FROM growth.messages ORDER BY id").fetchall()
    assert [m["status"] for m in msgs] == ["ready", "ready"]
    m = msgs[0]
    assert m["channels"] == ["sms", "email"] and m["sms_text"].startswith("Hair Queen LA: ")
    assert "https://HairQueenLA.as.me/?appointmentType=" in m["sms_text"] and "[BOOKING_LINK]" not in m["sms_text"]
    assert m["email_body_html"].startswith("<p>") and m["facts"]["_meta"]["fingerprint"]
    st = ctx.conn.execute("SELECT flow_status FROM growth.clients WHERE client_key = '+13235550001'").fetchone()
    assert st["flow_status"] == "in_cycle"
    calls = ctx.conn.execute("SELECT task, ok FROM growth.ai_calls ORDER BY id").fetchall()
    assert [c["task"] for c in calls] == ["write", "review"]
    # one open cycle per client: a second run the same day adds nothing
    assert plan.run_plan(ctx)["new_cycles"] == 0


def test_daily_cap_counts_cycles_started_today(world):
    ctx = world([sew_client(i, 30 + i) for i in range(5)], MAX_NEW_CYCLES_PER_DAY="3")
    assert plan.run_plan(ctx)["new_cycles"] == 3
    assert plan.run_plan(ctx)["cap"] == 0


def test_plan_time_policy_skips_maintenance_and_email_only_channel(world, admin):
    ctx = world([sew_client(1, 30), appt(2, 30, SEW, phone=None, email="only@example.com", first="Ema")],
                REACHINBOX_CAMPAIGN_ID="999")
    admin.execute("INSERT INTO public.maint_clients (client_key, phone_e164, status) VALUES "
                  "('+13235550001', '+13235550001', 'active')")
    counts = plan.run_plan(ctx)
    assert counts["new_cycles"] == 1 and any(k.startswith("P4") for k in counts["plan_policy"])
    m = ctx.conn.execute("SELECT channels, email_subject, sms_text FROM growth.messages").fetchone()
    assert m["channels"] == ["email"] and m["sms_text"] is None and m["email_subject"]


def test_featured_cycle_with_invalid_offer_code_goes_without_offer(world, admin):
    ctx = world([appt(1, 10, 74054569, first="Nia")])
    admin.execute("""INSERT INTO growth.weekly_focus (week_start, appt_type_id, angle, offer_text, offer_code)
                     VALUES ('2026-11-30', 74055852, 'Holiday glam', '$20 off this service', 'GLAM20')""")
    counts = plan.run_plan(ctx)
    assert counts["new_cycles"] == 1
    cyc = ctx.conn.execute("SELECT * FROM growth.cycles").fetchone()
    assert cyc["cycle_type"] == "featured" and cyc["offer_kind"] == "none" and cyc["focus_week"] == date(2026, 11, 30)
    ev = ctx.conn.execute("SELECT title FROM ops.events WHERE code = 'weekly_offer_invalid'").fetchone()
    assert "GLAM20" in ev["title"]
    m = ctx.conn.execute("SELECT facts FROM growth.messages").fetchone()["facts"]
    assert m["featured"] == {"angle": "Holiday glam"} and m["offer"] is None


def test_featured_cycle_with_valid_offer(world, admin):
    ctx = world([appt(1, 10, 74054569, first="Nia")])
    ctx.apis.shopify.codes["GLAM20"] = {"status": "ACTIVE", "endsAt": None}
    admin.execute("""INSERT INTO growth.weekly_focus (week_start, appt_type_id, angle, offer_text, offer_code)
                     VALUES ('2026-11-30', 74055852, 'Holiday glam', '$20 off this service', 'GLAM20')""")
    plan.run_plan(ctx)
    cyc = ctx.conn.execute("SELECT * FROM growth.cycles").fetchone()
    assert cyc["offer_kind"] == "weekly" and cyc["offer_code"] == "GLAM20"
    m = ctx.conn.execute("SELECT status, sms_text FROM growth.messages").fetchone()
    assert m["status"] == "ready" and "GLAM20" in m["sms_text"]


def test_winback_offer_from_settings(world, admin):
    ctx = world([sew_client(1, 200)], WINBACK_OFFER_ENABLED="yes", WINBACK_OFFER_TEXT="$25 off your next service",
                WINBACK_OFFER_CODE="WELCOME25")
    ctx.apis.shopify.codes["WELCOME25"] = {"status": "ACTIVE", "endsAt": "2026-12-05T00:00:00Z"}   # ends too soon
    plan.run_plan(ctx)
    assert ctx.conn.execute("SELECT offer_kind FROM growth.cycles").fetchone()["offer_kind"] == "none"
    assert ctx.conn.execute("SELECT count(*) AS n FROM ops.events WHERE code = 'winback_offer_invalid'").fetchone()["n"] == 1


def _all_down():
    return FakeProvider("codex", lambda p, s: ProviderResult(False, error_class="exit_code", error="exit 1",
                                                             raw_stderr="You've hit your usage limit"))


def test_ai_down_leaves_messages_waiting(world):
    ctx = world([sew_client(1, 30)], providers=[_all_down()])
    counts = plan.run_plan(ctx)
    assert counts["drafts"] == {"waiting_ai": 1}
    m = ctx.conn.execute("SELECT status, sms_text FROM growth.messages").fetchone()
    assert m["status"] == "waiting_ai" and m["sms_text"] is None
    ev = ctx.conn.execute("SELECT * FROM ops.events WHERE code = 'ai_unavailable'").fetchone()
    assert ev and ev["needs_action"] is True            # no successful AI call in the last 24 h
    st = ctx.conn.execute("SELECT down_until FROM growth.ai_provider_state WHERE provider = 'codex'").fetchone()
    assert st["down_until"] > NOW
    # next plan run with AI back: the waiting message is written
    from hqgrowth.flows.rebook.fake_ai import fake_provider
    from hqgrowth.ai.runner import AiRunner
    from hqgrowth.flows.rebook.graph import WritingGraph

    ctx.runner = AiRunner.from_settings(ctx.settings, [fake_provider("gemini")], conn=ctx.conn, now=lambda: NOW)
    ctx.graph = WritingGraph(ctx.runner)
    plan.run_plan(ctx)
    assert ctx.conn.execute("SELECT status FROM growth.messages").fetchone()["status"] == "ready"


def test_needs_review_event_when_drafts_keep_failing(world):
    bad = FakeProvider("codex", lambda p, s: '{"items":[{"id":"m1","sms":"Hi there! Book now",'
                                             '"email_subject":null,"email_body":null}]}' if "ITEMS" in p and
                       not p.startswith("You check") else '{"items":[]}')
    ctx = world([sew_client(1, 30)], providers=[bad])
    counts = plan.run_plan(ctx)
    assert counts["drafts"] == {"needs_review": 1}
    m = ctx.conn.execute("SELECT status, validation FROM growth.messages").fetchone()
    assert m["status"] == "needs_review" and m["validation"]["problems"]
    ev = ctx.conn.execute("SELECT * FROM ops.events WHERE code = 'needs_review'").fetchone()
    assert ev["needs_action"] and ev["data"]["cycle_type"] == "rebook" and "+1323" not in ev["title"]


def test_create_touch2_after_delay_and_not_when_cycle_ended(world):
    ctx = world([sew_client(1, 30), sew_client(2, 31)])
    plan.run_plan(ctx)
    sent_at = NOW - timedelta(days=6)
    ctx.conn.execute("UPDATE growth.messages SET status = 'shadow', sent_at = %s", (sent_at,))
    ctx.conn.execute("UPDATE growth.cycles SET first_sent_at = %s, touches_sent = 1", (sent_at,))
    # client 2's cycle ended (booked): no touch 2 for it
    ctx.conn.execute("UPDATE growth.cycles SET status = 'booked', ended_at = %s WHERE client_key = '+13235550002'",
                     (NOW,))
    assert plan.create_touch2(ctx) == 1
    t2 = ctx.conn.execute("SELECT * FROM growth.messages WHERE touch = 2").fetchone()
    assert t2["client_key"] == "+13235550001" and t2["channels"] == ["sms"] and t2["planned_for"] >= NOW
    assert plan.create_touch2(ctx) == 0                       # idempotent
    # five days after touch 1: not yet
    ctx.conn.execute("DELETE FROM growth.messages WHERE touch = 2")
    ctx.conn.execute("UPDATE growth.messages SET sent_at = %s", (NOW - timedelta(days=4),))
    assert plan.create_touch2(ctx) == 0


def test_touch2_is_drafted_as_a_follow_up(world):
    ctx = world([sew_client(1, 30)])
    plan.run_plan(ctx)
    sent_at = NOW - timedelta(days=6)
    ctx.conn.execute("UPDATE growth.messages SET status = 'shadow', sent_at = %s", (sent_at,))
    ctx.conn.execute("UPDATE growth.cycles SET first_sent_at = %s, touches_sent = 1", (sent_at,))
    plan.run_plan(ctx)
    t2 = ctx.conn.execute("SELECT * FROM growth.messages WHERE touch = 2").fetchone()
    assert t2["status"] == "ready" and t2["facts"]["previous_touch"]["sent_text"] == "Nov 26"
    assert len(t2["sms_text"]) <= 230


def test_shadow_cycles_ignored_for_eligibility_once_live(world):
    ctx = world([sew_client(1, 30)])
    plan.run_plan(ctx)                                        # shadow cycle is active
    assert plan.run_plan(ctx)["new_cycles"] == 0
    from hqgrowth import settings as S

    ctx.settings = S.resolve(S.load_defaults(), {"SEND_MODE": "live"},
                             {"SEND_MODE": "live", "ALLOW_UNCONFIRMED_STAGES": "yes"})
    counts = plan.run_plan(ctx)
    assert counts["new_cycles"] == 1
    modes = sorted(r["mode"] for r in ctx.conn.execute("SELECT mode FROM growth.cycles").fetchall())
    assert modes == ["live", "shadow"]


def test_service_no_longer_bookable_discards_cycle(world):
    ctx = world([sew_client(1, 30)], providers=[_all_down()])
    plan.run_plan(ctx)                                         # waiting_ai
    ctx.conn.execute("UPDATE growth.service_catalog SET active = false WHERE appt_type_id = 87792196")
    counts = plan.run_plan(ctx)
    assert counts["draft_skipped"] == 1
    assert ctx.conn.execute("SELECT status FROM growth.cycles").fetchone()["status"] == "discarded"
    assert ctx.conn.execute("SELECT status FROM growth.messages").fetchone()["status"] == "skipped"

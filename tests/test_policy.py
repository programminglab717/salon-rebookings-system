"""Contact policy (05): every rule triggered and not triggered at its boundary, channel choice, the loader and
the reference SQL against a real database."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from hqgrowth.clients.base import ApiError
from hqgrowth.clients.fakes import FakeAcuity, FakeGhl, FakeShopify
from hqgrowth.core import policy as P
from hqgrowth.core.policy import Contact, PolicyInput, evaluate, load_policy_input

from conftest import NOW

PHONE = "+13235550101"
EMAIL = "kiara@example.com"


def clear(**kw) -> PolicyInput:
    """An 'all clear' input: every rule passes; tests change one thing."""
    base = PolicyInput(
        now=NOW, touch=1, phone_e164=PHONE, phone_sms_capable=True, email=EMAIL, sms_state="ok", email_state="ok",
        last_visit_at=NOW - timedelta(days=40), consent_checked_at=NOW - timedelta(hours=1), email_enabled=True,
    )
    return replace(base, **kw)


def test_all_clear_sends_both_channels():
    d = evaluate(clear())
    assert d.action == "send" and d.rule == "OK"
    assert d.sms_ok and d.email_ok and d.channels == ["sms", "email"]
    assert d.reason == "Allowed: SMS + email"


# ------------------------------------------------------------------ A. never contact
def test_p1_excluded():
    d = evaluate(clear(excluded=True, excluded_reason="model"))
    assert (d.action, d.rule) == ("skip", "P1") and "model" in d.reason
    assert evaluate(clear(excluded=False)).rule == "OK"


def test_p1_wins_over_booking():
    d = evaluate(clear(excluded=True, has_future_booking=True))
    assert d.rule == "P1"


def test_p2_paused_and_order_over_opt_out():
    assert evaluate(clear(flow_status="paused")).rule == "P2"
    d = evaluate(clear(flow_status="paused", sms_state="opted_out", email_state="opted_out"))
    assert d.rule == "P2"
    assert evaluate(clear(flow_status="eligible")).rule == "OK"


def test_p3_future_booking_message():
    d = evaluate(clear(has_future_booking=True, next_booking_at=datetime(2026, 12, 8, 19, tzinfo=timezone.utc)))
    assert (d.action, d.rule) == ("stop_cycle", "P3")
    assert d.reason == "Has a booking on Tue Dec 8"
    assert evaluate(clear(has_future_booking=True)).reason == "Has a booking"
    # not read (None) is not "has a booking": P14 decides instead
    assert evaluate(clear(has_future_booking=None)).rule == "OK"
    assert evaluate(clear(has_future_booking=False)).rule == "OK"


def test_f5_replied_only_touch2():
    d = evaluate(clear(touch=2, replied_after_touch1=True))
    assert (d.action, d.rule) == ("skip", "F5")
    assert evaluate(clear(touch=1, replied_after_touch1=True)).rule == "OK"
    assert evaluate(clear(touch=2, replied_after_touch1=False)).rule == "OK"


def test_p4_maintenance():
    assert evaluate(clear(maint_active=True)).rule == "P4"
    assert evaluate(clear(maint_last_sent_at=NOW - timedelta(days=29))).rule == "P4"
    assert evaluate(clear(maint_last_sent_at=NOW - timedelta(days=30))).rule == "OK"
    assert evaluate(clear(maint_last_sent_at=NOW - timedelta(days=31))).rule == "OK"


def test_p5_no_channel_skip_vs_opt_out():
    d = evaluate(clear(phone_e164=None, phone_sms_capable=False, email=None))
    assert (d.action, d.rule) == ("skip", "P5")
    assert "SMS: no usable phone" in d.reason and "email: no valid email" in d.reason
    d = evaluate(clear(sms_state="opted_out", email=None))
    assert (d.action, d.rule) == ("opt_out", "P5")
    d = evaluate(clear(ghl_sms_dnd=True, email=None))
    assert d.action == "opt_out" and d.opted_out_channels == ("sms",)
    # one channel left: not P5
    assert evaluate(clear(sms_state="opted_out")).rule == "OK"


def test_p6_no_show():
    old = NOW - timedelta(days=100)
    assert evaluate(clear(last_visit_at=old, last_no_show_at=NOW - timedelta(days=90))).rule == "P6"
    assert evaluate(clear(last_visit_at=old, last_no_show_at=NOW - timedelta(days=91))).rule == "OK"
    # a completed visit after the no-show: not the last appointment
    assert evaluate(clear(last_visit_at=NOW - timedelta(days=10), last_no_show_at=NOW - timedelta(days=20))).rule == "OK"
    assert evaluate(clear(last_visit_at=None, last_no_show_at=NOW - timedelta(days=5))).rule == "P6"


def test_p7_outside_segment():
    assert evaluate(clear(last_visit_at=NOW - timedelta(days=366))).rule == "P7"
    assert evaluate(clear(last_visit_at=NOW - timedelta(days=365))).rule == "OK"
    assert evaluate(clear(last_visit_at=None)).rule == "P7"


# ------------------------------------------------------------------ B. not now
def test_p8_recent_cancel():
    c = NOW - timedelta(days=6, hours=23)
    d = evaluate(clear(last_canceled_at=c))
    assert (d.action, d.rule) == ("postpone", "P8") and d.postpone_until == c + timedelta(days=7)
    assert evaluate(clear(last_canceled_at=NOW - timedelta(days=7))).rule == "OK"


def test_p9_open_issue():
    d = evaluate(clear(open_issue=1))
    assert d.rule == "P9" and d.postpone_until == NOW + timedelta(days=3)
    assert evaluate(clear(open_issue=0)).rule == "OK"


def test_p10_instagram():
    d = evaluate(clear(ig_active=1))
    assert d.rule == "P10" and d.postpone_until == NOW + timedelta(days=2)
    assert evaluate(clear(ig_active=0)).rule == "OK"


def test_p11_any_message_24h():
    for kw in ({"ours_24h_ledger": 1}, {"ghl_outbound_24h": 1}):
        d = evaluate(clear(**kw))
        assert d.rule == "P11" and d.postpone_until == NOW + timedelta(days=1)
    assert evaluate(clear(ours_24h_ledger=0, ghl_outbound_24h=0)).rule == "OK"


def test_p12_other_flow():
    at = NOW - timedelta(days=2, hours=23)
    d = evaluate(clear(other_flow_last_at=at))
    assert d.rule == "P12" and d.postpone_until == at + timedelta(days=3)
    assert "another flow 3 days ago" in d.reason
    assert evaluate(clear(other_flow_last_at=NOW - timedelta(days=3))).rule == "OK"
    d = evaluate(clear(other_flow_last_at=NOW - timedelta(hours=30)))
    assert "1 day ago" in d.reason


def test_p13_sms_limit():
    d = evaluate(clear(ghl_sms_7d=1, ledger_sms_7d=1))
    assert d.rule == "P13" and "2 texts" in d.reason and d.postpone_until == NOW + timedelta(days=1)
    assert evaluate(clear(ghl_sms_7d=1)).rule == "OK"
    # this touch has no SMS -> P13 doesn't apply
    d = evaluate(clear(ghl_sms_7d=2, planned_channels=("email",)))
    assert d.rule == "OK" and d.channels == ["email"]
    d = evaluate(clear(ghl_sms_7d=3, phone_e164=None, phone_sms_capable=False))
    assert d.rule == "OK" and d.channels == ["email"]


def test_p14_read_failures_and_consent():
    d = evaluate(clear(read_failures=("GoHighLevel",)))
    assert d.rule == "P14" and "GoHighLevel" in d.reason and d.postpone_until == NOW + timedelta(days=1)
    d = evaluate(clear(consent_checked_at=None, shopify_read_ok=False))
    assert d.rule == "P14" and "Shopify" in d.reason
    d = evaluate(clear(consent_checked_at=NOW - timedelta(days=15), shopify_read_ok=False))
    assert d.rule == "P14"
    # fresh consent: Shopify being down doesn't matter
    assert evaluate(clear(consent_checked_at=NOW - timedelta(days=13), shopify_read_ok=False)).rule == "OK"
    assert evaluate(clear(consent_checked_at=None, shopify_read_ok=True)).rule == "OK"


def test_p15_window_and_cap():
    nxt = NOW + timedelta(days=1)
    d = evaluate(clear(check_window=True, in_window=False, next_window_at=nxt))
    assert (d.rule, d.postpone_until, d.reason) == ("P15", nxt, "Outside the send window")
    d = evaluate(clear(check_window=True, daily_cap_reached=True, next_window_at=nxt))
    assert d.rule == "P15" and d.reason == "Daily limit reached"
    assert evaluate(clear(check_window=True)).rule == "OK"
    # window not checked at plan time
    assert evaluate(clear(check_window=False, in_window=False)).rule == "OK"


def test_rule_order_b_section():
    d = evaluate(clear(last_canceled_at=NOW - timedelta(days=1), open_issue=1, ig_active=1, ours_24h_ledger=1))
    assert d.rule == "P8"
    assert evaluate(clear(open_issue=1, ig_active=1)).rule == "P9"
    assert evaluate(clear(ig_active=1, ours_24h_ledger=1)).rule == "P10"
    # A wins over B
    assert evaluate(clear(maint_active=True, open_issue=1)).rule == "P4"


# ------------------------------------------------------------------ C. channel choice
@pytest.mark.parametrize("kw,why", [
    ({"phone_e164": None, "phone_sms_capable": False}, "no usable phone"),
    ({"phone_e164": "+447700900123", "phone_sms_capable": False}, "no usable phone"),
    ({"sms_state": "opted_out"}, "opted out of SMS"),
    ({"suppressed_sms": True}, "do-not-contact list (SMS)"),
    ({"ghl_sms_dnd": True}, "do-not-disturb in GoHighLevel"),
    ({"shopify_sms_state": "UNSUBSCRIBED"}, "unsubscribed from SMS in Shopify"),
])
def test_sms_conditions(kw, why):
    d = evaluate(clear(**kw))
    assert d.action == "send" and d.channels == ["email"]
    assert why in d.checks["channels_why_not"]["sms"]


@pytest.mark.parametrize("kw,why", [
    ({"email_enabled": False}, "email is turned off"),
    ({"email": None}, "no valid email"),
    ({"email_state": "opted_out"}, "opted out of email"),
    ({"suppressed_email": True}, "do-not-contact list (email)"),
    ({"shopify_email_state": "UNSUBSCRIBED"}, "unsubscribed from email in Shopify"),
    ({"ghl_email_dnd": True}, "email do-not-disturb"),
    ({"email_unsubscribed": True}, "unsubscribed via an email reply"),
    ({"ig_email_recent": 1}, "Instagram follow-up email"),
])
def test_email_conditions(kw, why):
    d = evaluate(clear(**kw))
    assert d.action == "send" and d.channels == ["sms"]
    assert why in d.checks["channels_why_not"]["email"]


def test_shopify_subscribed_and_unknown_are_allowed():
    for st in ("SUBSCRIBED", "NOT_SUBSCRIBED", None):
        assert evaluate(clear(shopify_sms_state=st, shopify_email_state=st)).channels == ["sms", "email"]


def test_email_configured_setting(settings_factory):
    assert not settings_factory().email_configured              # REACHINBOX_CAMPAIGN_ID = SET_ME
    assert settings_factory(REACHINBOX_CAMPAIGN_ID="123").email_configured
    assert not settings_factory(REACHINBOX_CAMPAIGN_ID="123", EMAIL_ENABLED="no").email_configured


def test_touch2_single_channel_and_planned_restricts():
    assert evaluate(clear(touch=2)).channels == ["sms"]
    assert evaluate(clear(touch=2, sms_state="opted_out")).channels == ["email"]
    assert evaluate(clear(touch=1, planned_channels=("sms",))).channels == ["sms"]
    d = evaluate(clear(touch=1, planned_channels=("sms",), sms_state="opted_out"))
    assert d.rule == "P5"


def test_detected_opt_outs():
    assert P.detected_opt_outs(clear()) == ()
    assert P.detected_opt_outs(clear(shopify_sms_state="UNSUBSCRIBED", email_unsubscribed=True)) == ("sms", "email")
    assert P.detected_opt_outs(clear(ghl_email_dnd=True)) == ("email",)
    assert P.detected_opt_outs(clear(sms_state="opted_out", ghl_sms_dnd=True)) == ()  # already persisted
    assert P.detected_opt_outs(clear(phone_e164=None, ghl_sms_dnd=True)) == ()


def test_decision_to_json_serialisable():
    d = evaluate(clear(last_canceled_at=NOW - timedelta(days=1), other_flow_last_at=NOW - timedelta(days=1),
                       ghl_sms_dnd=True))
    j = d.to_json()
    s = json.dumps(j)
    assert j["postpone_until"].startswith("2026-12") and "checks" in s
    assert j["opted_out_channels"] == ["sms"]
    assert P._jsonable((NOW, [1])) == [NOW.isoformat(), [1]]
    assert evaluate(clear()).to_json()["postpone_until"] is None


def test_why_suffix_empty():
    assert P._why_suffix({}) == ""


# ------------------------------------------------------------------ GHL helpers
def test_ghl_dnd():
    assert P.ghl_dnd(None) == (False, False)
    assert P.ghl_dnd({"dnd": True}) == (True, True)
    assert P.ghl_dnd({"dndSettings": {"SMS": {"status": "active"}}}) == (True, False)
    assert P.ghl_dnd({"dndSettings": {"SMS": {"status": "permanent"}, "Email": {"status": "Active"}}}) == (True, True)
    assert P.ghl_dnd({"dndSettings": {"SMS": {"status": "inactive"}, "Email": None}}) == (False, False)


def test_summarize_ghl_messages():
    t1 = NOW - timedelta(days=3)
    msgs = [
        {"direction": "outbound", "messageType": "TYPE_SMS", "dateAdded": (NOW - timedelta(hours=2)).isoformat()},
        {"direction": "inbound", "messageType": "TYPE_SMS", "dateAdded": (NOW - timedelta(days=2)).isoformat()},
        {"direction": "outbound", "messageType": "TYPE_ACTIVITY_CONTACT", "dateAdded": NOW.isoformat()},
        {"direction": "outbound", "messageType": "TYPE_CALL", "dateAdded": NOW.isoformat()},
        {"direction": "outbound", "messageType": "TYPE_NO_SHOW", "dateAdded": NOW.isoformat()},
        {"direction": "outbound", "messageType": "TYPE_SMS", "dateAdded": int((NOW - timedelta(days=5)).timestamp() * 1000)},
        {"direction": "outbound", "messageType": "TYPE_SMS", "dateAdded": "2026-11-20T10:00:00Z"},
        {"direction": "outbound", "messageType": "TYPE_EMAIL", "dateAdded": (NOW - timedelta(hours=5)).isoformat()},
        {"direction": "outbound", "type": "TYPE_SMS", "dateAdded": "not a date"},
        {"direction": "outbound", "messageType": "TYPE_SMS"},
    ]
    out = P.summarize_ghl_messages(list(reversed(msgs)), NOW, t1)
    assert out["outbound_24h"] == 2          # SMS 2h ago + email 5h ago
    assert out["sms_7d"] == 2                # 2h and 5 days ago (Nov 20 is older than 7 days)
    assert out["replied_after"] is True
    assert out["last_outbound_at"] == NOW - timedelta(hours=2)
    assert P.summarize_ghl_messages(msgs, NOW, None)["replied_after"] is False
    assert P.summarize_ghl_messages(msgs, NOW, NOW - timedelta(days=1))["replied_after"] is False


def test_parse_dt_variants():
    assert P._parse_dt(None) is None
    assert P._parse_dt("2026-12-02T18:00:00Z") == NOW
    assert P._parse_dt(int(NOW.timestamp() * 1000)) == NOW
    assert P._parse_dt(NOW.timestamp()) == NOW
    assert P._parse_dt(datetime(2026, 12, 2, 18)) == NOW
    assert P._parse_dt("2026-12-02T18:00:00") == NOW
    assert P._parse_dt("garbage") is None
    assert P._parse_acuity("2026-12-09T10:00:00-0800") == datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
    assert P._parse_acuity("2026-12-09T18:00:00+00:00") == datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
    assert P._parse_acuity(None) is None


def test_phone_sha_and_la_date_text():
    assert P.phone_sha(None) is None
    assert P.phone_sha(PHONE) == hashlib.sha256(PHONE.encode()).hexdigest()


# ------------------------------------------------------------------ loader
@pytest.fixture()
def s(settings_factory):
    return settings_factory(REACHINBOX_CAMPAIGN_ID="123")


def contact(**kw) -> Contact:
    base = Contact(key=PHONE, phone_e164=PHONE, phone_sms_capable=True, email=EMAIL, sms_state="ok",
                   email_state="ok", last_visit_at=NOW - timedelta(days=40),
                   consent_checked_at=NOW - timedelta(hours=2), visits_synced_at=NOW - timedelta(minutes=10))
    return replace(base, **kw)


def no_counts(phone, email, ghl_id):
    return {}


def load(s, c=None, *, touch=1, acuity=None, ghl=None, shopify=None, db_counts=no_counts, **kw):
    return load_policy_input(conn=None, contact=c or contact(), settings=s, now=NOW, touch=touch,
                             acuity=acuity if acuity is not None else FakeAcuity(),
                             ghl=ghl if ghl is not None else FakeGhl(),
                             shopify=shopify if shopify is not None else FakeShopify(), db_counts=db_counts, **kw)


def test_loader_all_clear(s):
    lr = load(s)
    assert lr.input.read_failures == ()
    assert evaluate(lr.input).action == "send"
    assert lr.consent_update is None and lr.ghl_contact is None


def test_loader_ghl_error_postpones(s):
    g = FakeGhl()
    g.fail_reads = ApiError("ghl", 500, "boom")
    lr = load(s, ghl=g)
    assert "GoHighLevel" in lr.input.read_failures
    assert evaluate(lr.input).rule == "P14"


def test_loader_ghl_none_is_failure(s):
    lr = load_policy_input(conn=None, contact=contact(), settings=s, now=NOW, touch=1, acuity=FakeAcuity(),
                           ghl=None, shopify=FakeShopify(), db_counts=no_counts)
    assert "GoHighLevel (not configured)" in lr.input.read_failures


def test_loader_acuity_none_is_failure(s):
    lr = load_policy_input(conn=None, contact=contact(), settings=s, now=NOW, touch=1, acuity=None,
                           ghl=FakeGhl(), shopify=FakeShopify(), db_counts=no_counts)
    assert "Acuity (not configured)" in lr.input.read_failures


def test_loader_future_booking_by_email(s):
    acu = FakeAcuity(appointments=[
        {"id": 1, "email": EMAIL.upper(), "datetime": "2026-12-09T10:00:00-0800", "canceled": False},
        {"id": 2, "email": EMAIL, "datetime": "2026-12-05T10:00:00-0800", "canceled": True},
    ])
    lr = load(s, acuity=acu)
    assert lr.input.has_future_booking is True
    d = evaluate(lr.input)
    assert d.rule == "P3" and d.reason == "Has a booking on Wed Dec 9"


def test_loader_synced_booking_skips_live_check(s):
    acu = FakeAcuity()
    lr = load(s, contact(next_booking_at=NOW + timedelta(days=3)), acuity=acu)
    assert lr.input.has_future_booking is True and acu.calls == []


def test_loader_acuity_error(s):
    acu = FakeAcuity()
    acu.fail_reads = ApiError("acuity", None, "timeout", timeout=True)
    lr = load(s, acuity=acu)
    assert "Acuity" in lr.input.read_failures
    assert evaluate(lr.input).rule == "P14"


def test_loader_phone_only_stale_sync(s):
    c = contact(email=None, visits_synced_at=NOW - timedelta(hours=2))
    lr = load(s, c)
    assert "Acuity (synced visits are stale)" in lr.input.read_failures
    lr = load(s, replace(c, visits_synced_at=NOW - timedelta(minutes=30)))
    assert lr.input.read_failures == ()
    lr = load(s, replace(c, visits_synced_at=None))
    assert "Acuity (synced visits are stale)" in lr.input.read_failures


def test_loader_phone_filter_setting(settings_factory):
    s2 = settings_factory(ACUITY_PHONE_FILTER="yes")
    acu = FakeAcuity()
    lr = load(s2, contact(email=None, visits_synced_at=None), acuity=acu)
    assert lr.input.read_failures == ()
    assert ("future_appointments", {"email": None, "phone": PHONE}) in acu.calls


def test_loader_no_live_check(s):
    lr = load(s, contact(email=None, visits_synced_at=None), live_booking_check=False)
    assert lr.input.read_failures == ()


def test_loader_shopify_consent_refresh(s):
    shop = FakeShopify(consents={PHONE: {"sms": "UNSUBSCRIBED", "email": "SUBSCRIBED"}})
    # touch 1: consent older than 24 h -> re-read
    lr = load(s, contact(consent_checked_at=NOW - timedelta(days=2)), shopify=shop)
    assert lr.consent_update == {"sms": "UNSUBSCRIBED", "email": "SUBSCRIBED", "checked_at": NOW}
    d = evaluate(lr.input)
    assert d.channels == ["email"] and d.opted_out_channels == ("sms",)
    # touch 2 within 14 days -> not re-read
    shop2 = FakeShopify(consents={PHONE: {"sms": "UNSUBSCRIBED"}})
    lr = load(s, contact(consent_checked_at=NOW - timedelta(days=2), shopify_sms_consent="SUBSCRIBED"), touch=2,
              shopify=shop2)
    assert lr.consent_update is None and shop2.calls == []
    assert lr.input.shopify_sms_state == "SUBSCRIBED"
    # not found = unknown = allowed
    lr = load(s, contact(consent_checked_at=None), shopify=FakeShopify())
    assert lr.consent_update["sms"] is None and evaluate(lr.input).action == "send"


def test_loader_shopify_error_with_stale_consent(s):
    shop = FakeShopify()
    shop.fail_reads = ApiError("shopify", 503, "down")
    lr = load(s, contact(consent_checked_at=NOW - timedelta(days=2)), shopify=shop)
    assert lr.input.shopify_read_ok is False
    assert evaluate(lr.input).rule == "P14"
    # touch 2 with a 10-day-old check: not stale, no read needed
    lr = load(s, contact(consent_checked_at=NOW - timedelta(days=10)), touch=2, shopify=shop)
    assert evaluate(lr.input).action == "send"


def test_loader_shopify_none(s):
    lr = load_policy_input(conn=None, contact=contact(consent_checked_at=None), settings=s, now=NOW, touch=1,
                           acuity=FakeAcuity(), ghl=FakeGhl(), shopify=None, db_counts=no_counts)
    assert lr.input.shopify_read_ok is False and evaluate(lr.input).rule == "P14"


def test_loader_ghl_email_fallback_dnd_and_reread(s):
    g = FakeGhl(contacts={EMAIL: {"id": "ghl-9", "dndSettings": {"Email": {"status": "active"}}}},
                messages={"ghl-9": [{"direction": "outbound", "messageType": "TYPE_SMS",
                                     "dateAdded": (NOW - timedelta(hours=3)).isoformat()}]})
    seen = []

    def reader(phone, email, ghl_id):
        seen.append(ghl_id)
        return {"ig_active": 1} if ghl_id == "ghl-9" else {"ours_24h": 0}

    lr = load(s, ghl=g, db_counts=reader)
    assert lr.ghl_contact["id"] == "ghl-9"
    assert seen == [None, "ghl-9"]                  # re-read with the GHL id once it is known
    assert lr.input.ghl_email_dnd and lr.input.ig_active == 1 and lr.input.ghl_outbound_24h == 1
    assert [c[0] for c in g.calls] == ["find_contact", "find_contact", "recent_messages"]
    assert evaluate(lr.input).rule == "P10"


def test_loader_db_reader_errors(s):
    def boom(phone, email, ghl_id):
        raise RuntimeError("db down")

    lr = load(s, db_counts=boom)
    assert "our database" in lr.input.read_failures and evaluate(lr.input).rule == "P14"

    calls = []

    def second_fails(phone, email, ghl_id):
        calls.append(ghl_id)
        if ghl_id:
            raise RuntimeError("db down")
        return {"ours_24h": 0}

    g = FakeGhl(contacts={PHONE: {"id": "ghl-1"}})
    lr = load(s, ghl=g, db_counts=second_fails)
    assert lr.input.read_failures == ("our database",)


def test_loader_counts_mapping(s):
    other = NOW - timedelta(days=5)
    maint = NOW - timedelta(days=2)

    def reader(phone, email, ghl_id):
        return {"ledger_sms_7d": 1, "ours_24h": 1, "maint_24h": 1, "other_flow_last": other,
                "maint_last_sent": maint, "ig_email_recent": 1, "email_unsubscribed": 1, "suppressed_sms": 1,
                "suppressed_email": 0, "open_issue": 2, "maint_active": 0}

    pi = load(s, db_counts=reader).input
    assert pi.ours_24h_ledger == 2 and pi.ledger_sms_7d == 1 and pi.open_issue == 2
    assert pi.other_flow_last_at == maint and pi.maint_last_sent_at == maint
    assert pi.suppressed_sms and pi.email_unsubscribed and not pi.suppressed_email


def test_loader_touch2_replied(s):
    t1 = NOW - timedelta(days=6)
    g = FakeGhl(contacts={PHONE: {"id": "ghl-1"}},
                messages={"ghl-1": [{"direction": "inbound", "messageType": "TYPE_SMS",
                                     "dateAdded": (NOW - timedelta(days=5)).isoformat()}]})
    lr = load(s, touch=2, ghl=g, touch1_sent_at=t1, planned_channels=("sms",))
    assert lr.input.replied_after_touch1 is True
    assert evaluate(lr.input).rule == "F5"
    lr = load(s, touch=1, ghl=g, touch1_sent_at=t1)
    assert lr.input.replied_after_touch1 is False


def test_loader_window(s):
    nxt = NOW + timedelta(hours=20)
    lr = load(s, window=(False, nxt, False))
    d = evaluate(lr.input)
    assert d.rule == "P15" and d.postpone_until == nxt


def test_loader_no_address_skips_ghl(s):
    g = FakeGhl()
    lr = load(s, contact(phone_e164=None, phone_sms_capable=False, email=None), ghl=g)
    assert g.calls == [] and evaluate(lr.input).rule == "P5"


# ------------------------------------------------------------------ reference SQL (real DB)
# These tests seed timestamps from the real clock: POLICY_SQL compares with now().
def _sha(p: str) -> str:
    return hashlib.sha256(p.encode()).hexdigest()


def test_policy_sql_counts(db, admin):
    NOW = datetime.now(timezone.utc)  # the SQL uses the database clock
    sha = _sha(PHONE)
    ins = "INSERT INTO public.ig_followup_sends (contact_id, channel, address, sent_at) VALUES (%s, %s, %s, %s)"
    # ledger SMS in the last 7 days: only the IG (Klaviyo) row counts; maint:/rebook: rows are counted via GHL
    admin.execute(ins, ("maint:" + PHONE, "sms", sha, NOW - timedelta(days=2)))
    admin.execute(ins, ("rebook:" + PHONE, "sms", sha, NOW - timedelta(hours=20)))
    admin.execute(ins, ("ig:123", "sms", sha, NOW - timedelta(days=4)))
    admin.execute(ins, ("ig:123", "sms", sha, NOW - timedelta(days=9)))
    admin.execute(ins, ("ig:other", "sms", _sha("+13235550199"), NOW - timedelta(days=1)))
    # email row by address, and a GHL-id row in the last 24 h
    admin.execute(ins, ("ig:123", "email", EMAIL, NOW - timedelta(days=2)))
    admin.execute(ins, ("ghl-77", "sms", "somethingelse", NOW - timedelta(hours=3)))
    admin.execute("INSERT INTO public.maint_sends (client_key, outcome, created_at) VALUES (%s, 'sent', %s), "
                  "(%s, 'failed', %s)", (PHONE, NOW - timedelta(days=10), PHONE, NOW - timedelta(days=1)))
    admin.execute("INSERT INTO public.maint_clients (client_key, phone_e164, email, status) VALUES "
                  "('shopify:1', NULL, 'KIARA@Example.com', 'active')")
    admin.execute("INSERT INTO public.ig_followup_state (contact_id, status, next_followup_at) VALUES "
                  "('ghl-77', 'scheduled', %s)", (NOW + timedelta(days=1),))
    admin.execute("INSERT INTO ops.events (flow_key, kind, code, needs_action, subject_id, data, dedupe_key) VALUES "
                  "('ig', 'handover', 'handover', true, 'ghl-77', '{}', 'h1'), "
                  "('email', 'handover', 'handover', true, 'x', %s, 'h2'), "
                  "('email', 'handover', 'handover', false, 'ghl-77', '{}', 'h3')",
                  (json.dumps({"from_email": EMAIL.upper()}),))
    admin.execute("INSERT INTO public.email_reply_state (lead_email, status, updated_at) VALUES "
                  "(%s, 'drafted', now()), (%s, 'unsubscribed', now()), (%s, 'drafted', now() - interval '40 days')",
                  (EMAIL, EMAIL, EMAIL))
    admin.execute("INSERT INTO growth.suppressions (channel, value) VALUES ('sms', %s), ('all', %s)", (PHONE, EMAIL))

    r = P.read_db_counts(db, PHONE, EMAIL, "ghl-77", 3, 30)
    assert r["ledger_sms_7d"] == 1                       # no double counting of maint:/rebook:
    # 24 h: rebook row (address = phone sha) + GHL-id row; other phone not counted
    assert r["ours_24h"] == 2
    assert r["other_flow_last"] is not None
    assert abs(r["other_flow_last"] - (NOW - timedelta(days=2))) < timedelta(seconds=1)   # maint: row, not rebook:
    assert abs(r["maint_last_sent"] - (NOW - timedelta(days=10))) < timedelta(seconds=1)  # 'failed' ignored
    assert r["ig_email_recent"] == 1
    assert r["ig_active"] == 1
    assert r["open_issue"] == 3                          # 2 open handovers + 1 recent drafted thread
    assert r["email_unsubscribed"] == 1
    assert r["maint_active"] == 1                        # matched by email, case-insensitive
    assert r["suppressed_sms"] == 1 and r["suppressed_email"] == 1

    # without the GHL id the id-keyed parts don't match
    r2 = P.read_db_counts(db, PHONE, EMAIL, None, 3, 30)
    assert r2["ours_24h"] == 1 and r2["ig_active"] == 0 and r2["open_issue"] == 2

    # other client: nothing
    r3 = P.read_db_counts(db, "+13235550123", "other@example.com", None, 3, 30)
    assert all(not v for k, v in r3.items())


def test_policy_sql_maint_match_by_phone(db, admin):
    admin.execute("INSERT INTO public.maint_clients (client_key, phone_e164, email, status) VALUES "
                  "(%s, NULL, NULL, 'active'), ('shopify:2', %s, NULL, 'active'), (%s, NULL, NULL, 'paused')",
                  (PHONE, "+13235550102", "+13235550103"))
    assert P.read_db_counts(db, PHONE, None, None, 3, 30)["maint_active"] == 1
    assert P.read_db_counts(db, "+13235550102", None, None, 3, 30)["maint_active"] == 1
    assert P.read_db_counts(db, "+13235550103", None, None, 3, 30)["maint_active"] == 0
    # email-only client (no phone)
    r = P.read_db_counts(db, None, EMAIL, None, 3, 30)
    assert r["maint_active"] == 0 and r["ledger_sms_7d"] == 0


def test_loader_against_real_db(db, admin, s):
    admin.execute("INSERT INTO public.ig_followup_state (contact_id, status) VALUES ('ghl-1', 'pending')")
    g = FakeGhl(contacts={PHONE: {"id": "ghl-1"}})
    lr = load_policy_input(conn=db, contact=contact(), settings=s, now=NOW, touch=1, acuity=FakeAcuity(), ghl=g,
                           shopify=FakeShopify())
    assert lr.input.ig_active == 1 and evaluate(lr.input).rule == "P10"

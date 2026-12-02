from datetime import date, timedelta
from decimal import Decimal

import pytest

from conftest import NOW
from hqgrowth.flows.rebook.models import Client, Visit
from hqgrowth.flows.rebook.segment import (Focus, days_since, featured_relevant, resolve_service, segment,
                                           variant_for, winback_service)


def client(days: int, type_id: int, family: str, *, types=None, families=None, history=None, **kw) -> Client:
    last = NOW - timedelta(days=days)
    c = Client(client_key="+13235550101", first_name="Kiara", phone_e164="+13235550101", last_visit_at=last,
               last_type_id=type_id, last_family=family, types_12m=types or [type_id],
               families_12m=families or [family], spend_12m=Decimal(300), visits_12m=1, **kw)
    c.history = history or [Visit(1, c.client_key, type_id, "x", family, last, None, Decimal(300), "completed")]
    return c


@pytest.mark.parametrize("days,variant", [(0, "recent"), (90, "recent"), (91, "winback"), (365, "winback"),
                                          (366, None), (None, None), (-1, None)])
def test_variant_bounds(settings_factory, days, variant):
    assert variant_for(days, settings_factory()) == variant


def test_days_since_uses_la_dates():
    # 2026-12-02 07:00Z is Dec 1 in LA; NOW is Dec 2 10:00 LA
    from datetime import datetime, timezone

    assert days_since(datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc), NOW) == 1
    assert days_since(None, NOW) is None


@pytest.mark.parametrize("days,stage,service", [
    (20, None, None), (21, "maintenance", 87792196), (41, "maintenance", 87792196),
    (42, "new_install", 74054262), (90, "new_install", 74054262),
])
def test_sew_in_stage_boundaries(settings_factory, rules, catalog, days, stage, service):
    seg = segment(client(days, 74054262, "sew_in"), rules, catalog, settings_factory(), NOW)
    if stage is None:
        assert not seg.due and seg.not_due_reason == "not due yet"
    else:
        assert seg.due and seg.stage.key == stage and seg.service.appt_type_id == service


def test_past_last_stage_is_variant_b(settings_factory, rules, catalog):
    seg = segment(client(91, 74054262, "sew_in"), rules, catalog, settings_factory(), NOW)
    assert seg.variant == "winback" and not seg.due


def test_wig_family_never_rebook(settings_factory, rules, catalog):
    seg = segment(client(30, 73797595, "wig"), rules, catalog, settings_factory(), NOW)
    assert not seg.due and "maintenance" in seg.not_due_reason


def test_family_without_stages_and_unknown_family(settings_factory, rules, catalog):
    assert segment(client(30, 74054914, "makeup"), rules, catalog, settings_factory(), NOW).not_due_reason == \
        "no rebook timing for this service"
    assert not segment(client(30, 1, None), rules, catalog, settings_factory(), NOW).due


def test_resolution_same_last_in_family_next_install(rules):
    c = client(30, 74056479, "sew_in")
    assert resolve_service("same", c, rules) == 74056479
    assert resolve_service(87792196, c, rules) == 87792196
    assert resolve_service("87792196", c, rules) == 87792196
    m = client(30, 87792196, "sew_in_maintenance", history=[
        Visit(1, "k", 87792196, "m", "sew_in_maintenance", NOW - timedelta(days=30), None, None, "completed"),
        Visit(2, "k", 74056479, "c", "sew_in", NOW - timedelta(days=80), None, None, "completed")])
    assert resolve_service("last_in_family:sew_in|74054262", m, rules) == 74056479
    m.history = m.history[:1]
    assert resolve_service("last_in_family:sew_in|74054262", m, rules) == 74054262
    td = client(10, 86803913, "take_down")
    assert resolve_service("next_install", td, rules) == 74054262
    assert resolve_service(None, td, rules) is None
    assert resolve_service("weird", td, rules) is None


def test_take_down_stage(settings_factory, rules, catalog):
    seg = segment(client(7, 86803913, "take_down"), rules, catalog, settings_factory(), NOW)
    assert seg.due and seg.service.appt_type_id == 74054262


def test_non_bookable_stage_service_is_not_due(settings_factory, rules, catalog):
    catalog[87792196].active = False
    seg = segment(client(30, 74054262, "sew_in"), rules, catalog, settings_factory(), NOW)
    assert not seg.due and seg.unbookable_type == 87792196


def test_retired_type_same_is_not_bookable(settings_factory, rules, catalog):
    seg = segment(client(50, 74055027, "microlinks"), rules, catalog, settings_factory(), NOW)
    assert not seg.due and seg.unbookable_type == 74055027


def test_unconfirmed_stages_skipped_in_live_only(settings_factory, rules, catalog):
    live = settings_factory(SEND_MODE="live", ENV_SEND_MODE="live")
    assert not segment(client(30, 74054262, "sew_in"), rules, catalog, live, NOW).due
    allow = settings_factory(SEND_MODE="live", ENV_SEND_MODE="live", ALLOW_UNCONFIRMED_STAGES="yes")
    assert segment(client(30, 74054262, "sew_in"), rules, catalog, allow, NOW).due
    assert segment(client(30, 74054262, "sew_in"), rules, catalog, settings_factory(), NOW).due


def test_featured_relevance(rules):
    assert featured_relevant("sew_in", ["quick_weave"], rules)
    assert not featured_relevant("tape_ins", ["sew_in"], rules)
    assert featured_relevant("makeup", ["color"], rules)          # '*'
    assert not featured_relevant(None, ["sew_in"], rules)


def _focus(tid, audience="all", active=True):
    return Focus(week_start=date(2026, 11, 30), appt_type_id=tid, audience=audience, active=active)


def test_winback_service_featured_when_relevant(settings_factory, rules, catalog):
    c = client(200, 74054262, "sew_in")
    svc, sugg, uses = winback_service(c, _focus(79843393), catalog[79843393], rules, catalog, settings_factory())
    assert svc.appt_type_id == 79843393 and uses and sugg


def test_winback_service_main_when_featured_irrelevant_or_recent_only(settings_factory, rules, catalog):
    c = client(200, 74054262, "sew_in")
    s = settings_factory()
    svc, sugg, uses = winback_service(c, _focus(74054323), catalog[74054323], rules, catalog, s)
    assert svc.appt_type_id == 74054262 and not uses and not sugg        # main_service: same
    svc, _, uses = winback_service(c, _focus(79843393, "recent"), catalog[79843393], rules, catalog, s)
    assert svc.appt_type_id == 74054262 and not uses


def test_winback_fallback_for_color(settings_factory, rules, catalog):
    c = client(200, 74871614, "color")
    svc, sugg, uses = winback_service(c, None, None, rules, catalog, settings_factory())
    assert svc.appt_type_id == 73797595 and sugg and not uses


def test_winback_no_service_when_fallback_unbookable(settings_factory, rules, catalog):
    catalog[73797595].active = False
    c = client(200, 74871614, "color")
    assert winback_service(c, None, None, rules, catalog, settings_factory())[0] is None


def test_focus_helpers():
    f = Focus.from_row({"week_start": date(2026, 11, 30), "appt_type_id": 1, "audience": "winback"})
    assert f.allows("winback") and not f.allows("recent")
    assert f.fingerprint() != _focus(1).fingerprint()

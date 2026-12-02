import json
from datetime import date, timedelta
from decimal import Decimal

from conftest import NOW
from hqgrowth.clients.fakes import FakeAcuity
from hqgrowth.flows.rebook.facts import (OpeningsCache, Offer, ai_view, build_facts, fingerprint, load_occasions,
                                         occasion_for, openings_text)
from hqgrowth.flows.rebook.models import Client


def test_openings_text():
    today = date(2026, 12, 2)  # Wednesday
    assert openings_text([date(2026, 12, 3), date(2026, 12, 5), date(2026, 12, 8)], today) == \
        "openings this Thursday and Saturday"
    assert openings_text([date(2026, 12, 5)], today) == "openings this Saturday"
    assert openings_text([date(2026, 12, 8)], today) == "openings next week"
    assert openings_text([date(2026, 12, 2)], today) is None             # today does not count
    assert openings_text([date(2026, 12, 10)], today) is None            # beyond 7 days
    assert openings_text([], today) is None


def test_openings_cache_and_failure():
    acu = FakeAcuity(availability={87792196: ["2026-12-03", "2026-12-05"]})
    oc = OpeningsCache(acu, date(2026, 12, 2))
    assert oc.text(87792196) == "openings this Thursday and Saturday"
    oc.text(87792196)
    assert acu.names().count("availability_dates") == 1                   # cached per type per run
    acu2 = FakeAcuity()
    acu2.fail_reads = RuntimeError("down")
    assert OpeningsCache(acu2, date(2026, 12, 2)).text(1) is None        # never invented


def test_occasions():
    occ = load_occasions()
    assert occasion_for(date(2026, 12, 2), occ) is None                   # Christmas is 23 days away (> 21)
    assert occasion_for(date(2026, 12, 4), occ) == {"name": "Christmas", "date_text": "Dec 25"}
    assert occasion_for(date(2026, 12, 26), occ)["name"] == "New Year's Eve"
    assert occasion_for(date(2027, 1, 10), occ) is None
    assert occasion_for(date(2027, 1, 30), occ)["name"] == "Valentine's Day"
    assert occasion_for(date(2026, 4, 20), occ)["name"] == "Mother's Day"     # single day beats a season
    assert occasion_for(date(2026, 6, 5), occ)["name"] == "graduation season"
    assert occasion_for(date(2026, 3, 20), occ)["name"] == "Easter"           # Easter 2026 = Apr 5
    assert occasion_for(date(2026, 5, 11), occ)["name"] == "prom season"      # ongoing season
    mday = occasion_for(date(2026, 5, 8), occ)
    assert mday["name"] == "Mother's Day" and mday["date_text"] == "May 10"
    tg = occasion_for(date(2026, 11, 10), occ)
    assert tg["name"] == "Thanksgiving" and tg["date_text"] == "Nov 26"


def test_build_facts_shape_and_privacy(catalog, rules):
    c = Client(client_key="+13235550101", first_name="Kiara", phone_e164="+13235550101", email="k@example.com",
               last_visit_at=NOW - timedelta(days=35), last_type_id=74054262, last_type_name="Traditional Sew In",
               last_family="sew_in", visits_12m=3, spend_12m=Decimal(700), types_12m=[74054262])
    f = build_facts(item_id="m1", touch=1, channels=["sms", "email"], cycle_type="rebook", variant="recent",
                    client=c, service=catalog[87792196], is_suggestion=True, why="keeps it neat",
                    offer=Offer("weekly", "$20 off this service", "HOLIDAY20", None), featured_angle="Holiday glam",
                    openings="openings this Thursday", occasion={"name": "Christmas", "date_text": "Dec 25"},
                    previous_touch=None, catalog=catalog, rules=rules, now=NOW)
    assert f["client"] == {"first_name": "Kiara", "visits_12m": 3, "is_regular": True}
    assert f["last_visit"] == {"service": "Traditional Sew-In", "family_label": "sew-in", "date_text": "Oct 28",
                               "weeks_ago": 5, "months_ago": 1}
    assert f["recommend"]["service"] == "Sew-In Maintenance" and f["recommend"]["price_text"] == "$300"
    assert f["recommend"]["is_their_usual"] is False
    assert f["offer"] == {"kind": "weekly", "text": "$20 off this service", "code": "HOLIDAY20", "terms": None}
    view = json.dumps(ai_view(f))
    assert "_meta" not in view
    for secret in ("+1323", "k@example.com", "Example", "client_key", "no_show", "cancel"):
        assert secret not in view
    assert f["_meta"]["link"].endswith("87792196")


def test_price_text_and_fingerprint(catalog):
    e = catalog[87792196]
    assert e.price_text == "$300"
    e2 = catalog[74054262]
    fp1 = fingerprint(e2, None, None)
    e2.price = Decimal("375.50")
    assert e2.price_text == "$375.50"
    assert fingerprint(e2, None, None) != fp1

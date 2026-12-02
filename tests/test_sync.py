from datetime import timedelta
from decimal import Decimal

import pytest
from helpers import appt

from conftest import FIXTURES, NOW
from hqgrowth.clients.fakes import FakeAcuity
from hqgrowth.flows.rebook import sync
from hqgrowth.flows.rebook.catalog import sync_catalog


def _visit(a, rules, now=NOW):
    return sync.visit_from_appointment(a, rules, now)


# ---------------------------------------------------------------- status mapping
def test_status_canceled(rules):
    assert _visit(appt(1, 3, 74054262, canceled=True), rules).status == "canceled"


def test_status_no_show_label_and_field(rules):
    assert _visit(appt(1, 3, 74054262, labels=["No Show"]), rules).status == "no_show"
    a = appt(2, 3, 74054262)
    a["noShow"] = True
    assert _visit(a, rules).status == "no_show"


def test_status_upcoming_and_completed(rules):
    assert _visit(appt(1, -5, 74054262), rules).status == "upcoming"
    assert _visit(appt(1, 5, 74054262), rules).status == "completed"


def test_cancelled_label_on_live_appointment_is_ignored(rules):
    assert _visit(appt(1, 5, 74054262, labels=["Cancelled"]), rules).status == "completed"


def test_canceled_at_is_conservative(rules):
    past = _visit(appt(1, 20, 74054262, canceled=True), rules)
    assert past.canceled_at == past.starts_at               # latest possible time = its start
    fut = _visit(appt(2, -20, 74054262, canceled=True), rules)
    assert fut.canceled_at == NOW                            # future appointment cancelled: assume just now
    kept = sync.visit_from_appointment(appt(3, -20, 74054262, canceled=True), rules, NOW,
                                       prev_canceled_at=NOW - timedelta(days=30))
    assert kept.canceled_at == NOW - timedelta(days=30)


# ---------------------------------------------------------------- families
def test_retired_type_mapped_by_pattern(rules):
    v = _visit(appt(1, 5, 74055027, type_name="Extension Maintenance + Bundle Wash (Per Bundle)"), rules)
    assert v.family == "microlinks"


def test_unknown_type_has_no_family(rules):
    assert _visit(appt(1, 5, 99999999, type_name="Mystery"), rules).family is None


def test_every_fixture_type_is_mapped(rules, fixture_types):
    from hqgrowth.flows.rebook.catalog import build_catalog

    _, unmapped = build_catalog(fixture_types, rules)
    assert unmapped == [], [e.name for e in unmapped]


def test_new_unmapped_type_warns_not_crashes(db, rules):
    types = [{"id": 123, "name": "Brand New Service", "active": True, "private": False, "price": "99.00",
              "duration": 60, "category": " New", "schedulingUrl": ""}]
    counts = sync_catalog(db, FakeAcuity(types=types), rules, now=NOW)
    assert counts["unmapped"] == 1
    ev = db.execute("SELECT * FROM ops.events WHERE code = 'unmapped_type'").fetchall()
    assert len(ev) == 1 and ev[0]["severity"] == "warning"
    row = db.execute("SELECT * FROM growth.service_catalog WHERE appt_type_id = 123").fetchone()
    assert row["family"] is None and row["category"] == "New"
    assert row["link"] == "https://HairQueenLA.as.me/?appointmentType=123"
    # never deleted: a type that disappears is marked inactive
    sync_catalog(db, FakeAcuity(types=[]), rules, now=NOW)
    assert db.execute("SELECT active FROM growth.service_catalog WHERE appt_type_id = 123").fetchone()["active"] is False


def test_catalog_display_names_and_audience(db, rules, fixture_types):
    sync_catalog(db, FakeAcuity(types=fixture_types), rules, now=NOW)
    r = db.execute("SELECT display_name, price FROM growth.service_catalog WHERE appt_type_id = 74056365").fetchone()
    assert r["display_name"] == "Wig Maintenance" and r["price"] == Decimal("275.00")
    r = db.execute("SELECT display_name FROM growth.service_catalog WHERE appt_type_id = 87792196").fetchone()
    assert r["display_name"] == "Sew-In Maintenance"
    aud = db.execute("SELECT audience_families FROM growth.family_audience WHERE family = 'makeup'").fetchone()
    assert aud["audience_families"] == ["*"]


# ---------------------------------------------------------------- clients
def test_build_clients_basic(rules):
    appts = [appt(1, 40, 74054262, price="350.00"), appt(2, 200, 74054569, price="200.00"),
             appt(3, 3, 74054262, canceled=True), appt(4, -9, 87792196), appt(5, 60, 74054262, labels=["No Show"])]
    visits = [_visit(a, rules) for a in appts]
    sync.assign_client_keys(visits)
    c = sync.build_clients(visits, rules, now=NOW)["+13235550101"]
    assert c.first_name == "Kiara" and c.email == "kiara@example.com"
    assert c.last_family == "sew_in" and c.last_type_id == 74054262
    assert c.visits_12m == 2 and c.spend_12m == Decimal("550.00")
    assert c.families_12m == ["sew_in", "silk_press"]
    assert c.next_booking_at is not None and c.last_canceled_at is not None and c.last_no_show_at is not None


def test_take_down_uses_matching_install(rules):
    appts = [appt(1, 30, 86803913, type_name="Sew In Take Down"), appt(2, 31, 74054262)]
    visits = [_visit(a, rules) for a in appts]
    sync.assign_client_keys(visits)
    c = sync.build_clients(visits, rules, now=NOW)["+13235550101"]
    assert c.last_family == "sew_in" and c.last_type_id == 74054262
    # without an install nearby the take-down stays
    visits = [_visit(appt(1, 30, 86803913), rules)]
    sync.assign_client_keys(visits)
    assert sync.build_clients(visits, rules, now=NOW)["+13235550101"].last_family == "take_down"


def test_exclusions(rules):
    appts = [appt(1, 30, 74054262, phone="3235550111", email="staff@hairqueenla.com", first="Staff"),
             appt(2, 30, 74054262, phone="3235550112", email="m@example.com", labels=["MODEL"]),
             appt(3, 30, 74054262, phone="3235550113", email="x@example.com"),
             appt(4, 30, 74054262, phone="3235550114", email="ok@example.com")]
    visits = [_visit(a, rules) for a in appts]
    sync.assign_client_keys(visits)
    cl = sync.build_clients(visits, rules, now=NOW, exclude_contacts=["+13235550113"],
                            exclude_domains=["hairqueenla.com", "hairqueenla.online"])
    assert cl["+13235550111"].excluded and "staff" in cl["+13235550111"].excluded_reason
    assert cl["+13235550112"].excluded and cl["+13235550112"].excluded_reason == "model"
    assert cl["+13235550113"].excluded
    assert not cl["+13235550114"].excluded


def test_email_only_visit_merges(rules):
    appts = [appt(1, 30, 74054262), appt(2, 10, 74054569, phone=None)]
    visits = [_visit(a, rules) for a in appts]
    sync.assign_client_keys(visits)
    assert {v.client_key for v in visits} == {"+13235550101"}


# ---------------------------------------------------------------- DB: sync + rebuild keeps flow state
def test_sync_visits_db_rebuild_keeps_flow_state(db, rules, settings_factory):
    s = settings_factory()
    acu = FakeAcuity(appointments=[appt(1, 30, 74054262), appt(2, 10, 74054569, phone=None),
                                   appt(3, 30, 74054262, phone="+44 20 7946 0958", email=None, first="Ann"),
                                   appt(4, 20, 74054262, phone=None, email=None)])
    counts = sync.sync_visits(db, acu, rules, s, now=NOW)
    assert counts["first_run"] == 1 and counts["clients"] == 2
    db.execute("""UPDATE growth.clients SET flow_status = 'resting', rest_until = now() + interval '9 days',
                  last_message_at = now(), last_featured_at = now(), sms_state = 'opted_out',
                  ghl_contact_id = 'g1', consent_checked_at = now(), shopify_sms_consent = 'UNSUBSCRIBED'
                  WHERE client_key = '+13235550101'""")
    acu.appts.append(appt(5, 2, 87792196, price="300.00"))
    counts = sync.sync_visits(db, acu, rules, s, now=NOW)
    assert counts["first_run"] == 0
    c = db.execute("SELECT * FROM growth.clients WHERE client_key = '+13235550101'").fetchone()
    assert c["flow_status"] == "resting" and c["rest_until"] is not None and c["last_message_at"] is not None
    assert c["last_featured_at"] is not None and c["ghl_contact_id"] == "g1"
    assert c["sms_state"] == "opted_out"                    # never downgraded
    assert c["shopify_sms_consent"] == "UNSUBSCRIBED" and c["consent_checked_at"] is not None
    assert c["last_family"] == "sew_in_maintenance" and c["visits_12m"] == 3
    intl = db.execute("SELECT sms_state FROM growth.clients WHERE client_key = '+442079460958'").fetchone()
    assert intl["sms_state"] == "no_phone"


def test_sync_upcoming_becomes_completed_and_merge_excludes_old_key(db, rules, settings_factory):
    s = settings_factory()
    acu = FakeAcuity(appointments=[appt(1, -1, 74054262, phone=None, email="z@example.com")])
    sync.sync_visits(db, acu, rules, s, now=NOW)
    assert db.execute("SELECT count(*) AS n FROM growth.clients").fetchone()["n"] == 1
    # later: the same email appears with a phone -> the email-only client merges into the phone client
    acu.appts.append(appt(2, -3, 74054569, phone="3235550199", email="z@example.com"))
    later = NOW + timedelta(days=2)
    sync.sync_visits(db, acu, rules, s, now=later)
    rows = {r["client_key"]: r for r in db.execute("SELECT * FROM growth.clients").fetchall()}
    assert rows["email:z@example.com"]["excluded_reason"] == "merged into another client"
    assert rows["+13235550199"]["last_visit_at"] is not None       # visit 1 is now completed and merged
    st = db.execute("SELECT status, client_key FROM growth.salon_visits WHERE appt_id = 1").fetchone()
    assert st["status"] == "completed" and st["client_key"] == "+13235550199"


def test_sync_range():
    lo, hi = sync.sync_range(NOW, first_run=True, full=False)
    assert (hi - lo).days == 580
    lo, hi = sync.sync_range(NOW, first_run=False, full=False)
    assert (hi - lo).days == 187


def test_full_fixture_sync(db, rules, settings_factory, fixture_types):
    s = settings_factory()
    acu = FakeAcuity.from_fixtures(FIXTURES)
    sync_catalog(db, acu, rules, now=NOW)
    counts = sync.sync_visits(db, acu, rules, s, now=NOW)
    assert counts["appointments"] == 481
    assert 280 <= counts["clients"] <= 300
    n_excl = db.execute("SELECT count(*) AS n FROM growth.clients WHERE excluded").fetchone()["n"]
    assert n_excl >= 1


@pytest.mark.parametrize("raw", ["2026-11-14T10:00:00-0800", "2026-11-14T10:00:00"])
def test_parse_acuity_dt(raw):
    assert sync.parse_acuity_dt(raw) is not None
    assert sync.parse_acuity_dt("") is None and sync.parse_acuity_dt("nonsense") is None

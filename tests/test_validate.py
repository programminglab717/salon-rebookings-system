"""Deterministic validation (07): every check with a passing and a failing example."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from hqgrowth.flows.rebook import validate as V
from hqgrowth.flows.rebook.facts import Offer, build_facts
from hqgrowth.flows.rebook.models import Client
from hqgrowth.flows.rebook.plan import validation_context

from .conftest import NOW

LINK = "https://HairQueenLA.as.me/?appointmentType=87792196"

GOOD_SMS = ("Hair Queen LA: Hi Kiara! It's been about 5 weeks since your sew-in, a good time for a Sew-In "
            "Maintenance ($300) to keep it neat. We have openings this Thursday and Saturday: [BOOKING_LINK] "
            "Reply STOP to end")
GOOD_SUBJECT = "Time to refresh your sew-in, Kiara"
GOOD_BODY = ("Hi Kiara,\n\nIt's been about 5 weeks since your Traditional Sew-In with us. A maintenance visit a few "
             "weeks in keeps a sew-in neat and fresh.\n\nOur Sew-In Maintenance is $300, and we have openings this "
             "Thursday and Saturday. You can book here: [BOOKING_LINK]\n\nWe'd love to see you again soon.")


@pytest.fixture()
def mk(catalog, rules, settings_factory):
    s = settings_factory()

    def make(*, first_name="Kiara", rec=87792196, last_type=74054262, last_family="sew_in", offer=None,
             openings="openings this Thursday and Saturday", occasion=None, touch=1, previous=None,
             featured_name=None, is_suggestion=True, days=35, stylists=None):
        c = Client(client_key="+13235550101", first_name=first_name, last_visit_at=NOW - timedelta(days=days),
                   last_type_id=last_type, last_type_name="Traditional Sew In", last_family=last_family,
                   visits_12m=2, types_12m=[last_type])
        facts = build_facts(item_id="m1", touch=touch, channels=["sms", "email"], cycle_type="rebook",
                            variant="recent", client=c, service=catalog[rec], is_suggestion=is_suggestion,
                            why="a maintenance visit a few weeks in keeps a sew-in neat and fresh", offer=offer,
                            featured_angle=None, openings=openings, occasion=occasion, previous_touch=previous,
                            catalog=catalog, rules=rules, now=NOW)
        ctx = validation_context(facts, catalog, rules, s, featured_name)
        if stylists is not None:
            ctx.stylist_names = stylists
        return ctx

    return make


def codes(problems):
    return {p.split(":")[0] for p in problems}


def sms_problems(ctx, sms):
    return V.validate_draft({"sms": sms}, ctx, ["sms"])


def email_problems(ctx, subject=GOOD_SUBJECT, body=GOOD_BODY):
    return V.validate_draft({"email_subject": subject, "email_body": body}, ctx, ["email"])


# ------------------------------------------------------------------ the good draft passes everything
def test_good_draft_passes(mk):
    ctx = mk()
    assert ctx.link == LINK
    assert V.validate_draft({"sms": GOOD_SMS, "email_subject": GOOD_SUBJECT, "email_body": GOOD_BODY}, ctx,
                            ["sms", "email"]) == []


# ------------------------------------------------------------------ normalize / placeholder / GSM-7
def test_normalize_sms():
    raw = "Hair Queen LA:  It’s “great” – really… nice \U0001F60D✨ Reply STOP to end"
    assert V.normalize(raw, sms=True) == "Hair Queen LA: It's \"great\" - really... nice Reply STOP to end"


def test_normalize_email_keeps_paragraphs():
    raw = "Hi Kiara,\r\n\r\n\r\n  It’s  been a while.  \nLine two\n"
    assert V.normalize(raw, sms=False) == "Hi Kiara,\n\nIt's been a while.\nLine two"
    assert V.normalize(None, sms=True) is None


def test_placeholder_roundtrip():
    t = "Book: [BOOKING_LINK] now"
    final = V.substitute(t, LINK)
    assert final == f"Book: {LINK} now"
    assert V.to_placeholder(final, LINK) == t
    assert V.substitute(None, LINK) is None
    assert V.to_placeholder("x", "") == "x"


def test_gsm7_length():
    assert V.gsm7_length("Hello") == 5
    assert V.gsm7_length("a{b}") == 6          # extension characters count 2
    assert V.gsm7_length("€") == 2
    assert V.gsm7_length("café") == 4     # é is in the basic set
    assert V.gsm7_length("smile \U0001F600") is None
    assert V.gsm7_length("’") is None    # curly quote would force UCS-2
    assert V.non_gsm_chars("a’bê") == ["ê", "’"]


# ------------------------------------------------------------------ S1-S4
def test_s1_prefix_suffix(mk):
    ctx = mk()
    assert "S1" not in codes(sms_problems(ctx, GOOD_SMS))
    assert "S1" in codes(sms_problems(ctx, GOOD_SMS.replace("Hair Queen LA: ", "HQ: ")))
    assert "S1" in codes(sms_problems(ctx, GOOD_SMS.replace(" Reply STOP to end", "")))
    assert "S1" in codes(V.validate_draft({"sms": None}, ctx, ["sms"]))


def test_s2_placeholder_once_and_no_other_links(mk):
    ctx = mk()
    assert "S2" not in codes(sms_problems(ctx, GOOD_SMS))
    assert "S2" in codes(sms_problems(ctx, GOOD_SMS.replace("[BOOKING_LINK]", "")))
    assert "S2" in codes(sms_problems(ctx, GOOD_SMS.replace(": [BOOKING_LINK]", ": [BOOKING_LINK] [BOOKING_LINK]")))
    assert "S2" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "see hairqueenla.com")))
    assert "S2" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "see www.example.org")))


def test_s3_length_and_charset(mk):
    ctx = mk()
    assert "S3" not in codes(sms_problems(ctx, GOOD_SMS))
    long = GOOD_SMS.replace("to keep it neat", "to keep it neat " + "and lovely " * 10)
    assert "S3" in codes(sms_problems(ctx, long))
    assert "S3" in codes(sms_problems(ctx, GOOD_SMS.replace("neat", "neêt")))   # ê is not GSM-7
    # touch 2: 230 limit
    ctx2 = mk(touch=2)
    short = ("Hair Queen LA: Hi Kiara, just a quick follow-up: your Sew-In Maintenance ($300) is easy to book "
             "here: [BOOKING_LINK] Reply STOP to end")
    assert "S3" not in codes(sms_problems(ctx2, short))
    mid = short.replace("easy to book", "easy to book " + "x" * 60)
    assert len(V.substitute(mid, LINK)) > 230
    assert "S3" in codes(sms_problems(ctx2, mid))
    assert "S3" not in codes(sms_problems(mk(touch=1), mid))


def test_s4_greeting_name(mk):
    ctx = mk()
    assert "S4" not in codes(sms_problems(ctx, GOOD_SMS))
    assert "S4" in codes(sms_problems(ctx, GOOD_SMS.replace("Hi Kiara!", "Hi Keisha!")))
    noname = mk(first_name=None)
    assert "S4" not in codes(sms_problems(noname, GOOD_SMS.replace("Hi Kiara!", "Hi!")))
    assert "S4" not in codes(sms_problems(noname, GOOD_SMS.replace("Hi Kiara!", "Hi there!")))
    assert "S4" in codes(sms_problems(noname, GOOD_SMS.replace("Hi Kiara!", "Hi Kiara!")))


# ------------------------------------------------------------------ A1-A5
def test_a1_money(mk):
    ctx = mk()
    assert "A1" not in codes(sms_problems(ctx, GOOD_SMS))
    assert "A1" in codes(sms_problems(ctx, GOOD_SMS.replace("($300)", "($250)")))
    assert "A1" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "and get 10% off")))
    with_offer = mk(offer=Offer("weekly", "$25 off your next service", "WELCOME25", "one use per client"))
    ok = GOOD_SMS.replace("to keep it neat", "and take $25 off with code WELCOME25")
    assert "A1" not in codes(sms_problems(with_offer, ok))
    assert "A1" in codes(sms_problems(with_offer, ok.replace("$25 off", "$30 off")))


def test_a2_offer_words(mk):
    ctx = mk()
    assert "A2" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "get 10% off")))
    assert "A2" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "a great deal")))
    assert "A2" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "save more")))
    offer = Offer("winback", "$25 off your next service", "WELCOME25", None)
    octx = mk(offer=offer)
    ok = GOOD_SMS.replace("to keep it neat", "and take $25 off with code WELCOME25")
    assert "A2" not in codes(sms_problems(octx, ok))
    assert "A2" in codes(sms_problems(octx, ok.replace("WELCOME25", "SAVE30")))
    no_code = mk(offer=Offer("weekly", "$25 off this service", None, None))
    assert "A2" in codes(sms_problems(no_code, GOOD_SMS.replace("to keep it neat", "use a code at checkout")))
    assert "A2" not in codes(sms_problems(no_code, GOOD_SMS.replace("to keep it neat", "$25 off this service")))


def test_a2_bestie_deal_is_a_name_not_an_offer(mk, catalog):
    assert catalog[74057069].display_name == "Bestie Deal"
    ctx = mk(rec=74057069, openings=None)
    sms = ("Hair Queen LA: Hi Kiara! It's been about 5 weeks since your sew-in. Our Bestie Deal ($475) is a fun "
           "idea: [BOOKING_LINK] Reply STOP to end")
    assert "A2" not in codes(sms_problems(ctx, sms))


def test_a3_services(mk):
    ctx = mk()
    assert "A3" not in codes(sms_problems(ctx, GOOD_SMS))
    assert "A3" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "or a Silk Press")))
    assert "A3" in codes(sms_problems(ctx, GOOD_SMS.replace("Sew-In Maintenance ($300)", "refresh ($300)")))
    # 'appointment' is the family label of 'special' but a generic word: allowed
    assert "A3" not in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "for your next appointment")))


def test_a3_longest_name_first(mk):
    # recommend Wig Install & Makeup Combo: the combo name must not ALSO count as 'Wig Install'
    ctx = mk(rec=74055129, last_type=74055129, last_family="wig", openings=None)
    sms = ("Hair Queen LA: Hi Kiara! It's been about 5 weeks since your Wig Install & Makeup Combo. Book it again "
           "($475): [BOOKING_LINK] Reply STOP to end")
    assert "A3" not in codes(sms_problems(ctx, sms))
    ctx2 = mk(rec=73797595, last_type=74054262, openings=None)  # recommend plain Wig Install
    sms2 = ("Hair Queen LA: Hi Kiara! How about a Wig Install ($300), or the Wig Install & Makeup Combo? "
            "[BOOKING_LINK] Reply STOP to end")
    probs = sms_problems(ctx2, sms2)
    assert any("Wig Install & Makeup Combo" in p for p in probs)
    assert not any("another service 'Wig Install'" in p for p in probs)


def test_a4_dates_and_urgency(mk):
    ctx = mk()
    assert "A4" not in codes(sms_problems(ctx, GOOD_SMS))
    assert "A4" in codes(sms_problems(ctx, GOOD_SMS.replace("this Thursday and Saturday", "this Friday")))
    assert "A4" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "before Dec 20")))
    assert "A4" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", "hurry")))
    none = mk(openings=None)
    plain = GOOD_SMS.replace(" We have openings this Thursday and Saturday:", " Book here:")
    assert "A4" not in codes(sms_problems(none, plain))
    bad = plain.replace("to keep it neat", "Only 2 spots left this week!")
    assert "A4" in codes(sms_problems(none, bad))
    assert "A4" in codes(sms_problems(none, GOOD_SMS))   # openings wording with no openings fact
    # dates in the facts are fine: last visit date and the occasion
    occ = mk(openings=None, occasion={"name": "Christmas", "date_text": "Dec 25"})
    lv = occ.facts["last_visit"]["date_text"]
    ok = plain.replace("to keep it neat", f"after your visit on {lv}, ready for Christmas on Dec 25")
    assert "A4" not in codes(sms_problems(occ, ok))


def test_a5_banned(mk):
    ctx = mk()
    assert "A5" not in codes(sms_problems(ctx, GOOD_SMS))
    for frag in ("Nicole would love to see you", "we miss you", "results guaranteed", "AI picked this",
                 "after your cancellation", "AMAZING results"):
        assert "A5" in codes(sms_problems(ctx, GOOD_SMS.replace("to keep it neat", frag))), frag
    assert "A5" in codes(sms_problems(ctx, GOOD_SMS.replace("neat.", "neat!")))   # two '!'
    # STOP and the offer code are allowed in caps
    octx = mk(offer=Offer("winback", "$25 off your next service", "WELCOME", None))
    ok = GOOD_SMS.replace("to keep it neat", "take $25 off with code WELCOME")
    assert "A5" not in codes(sms_problems(octx, ok))


def test_a5_stylist_name_equal_to_client_name_is_allowed(mk):
    ctx = mk(first_name="Mia")
    sms = GOOD_SMS.replace("Hi Kiara!", "Hi Mia!")
    assert "A5" not in codes(sms_problems(ctx, sms))
    assert "A5" in codes(sms_problems(ctx, sms.replace("to keep it neat", "Jade can do it")))


# ------------------------------------------------------------------ E1-E3
def test_e1_subject(mk):
    ctx = mk()
    assert "E1" not in codes(email_problems(ctx))
    assert "E1" in codes(email_problems(ctx, subject="Hi"))
    assert "E1" in codes(email_problems(ctx, subject="x" * 61))
    assert "E1" in codes(email_problems(ctx, subject="Re: your sew-in refresh, Kiara"))
    assert "E1" in codes(email_problems(ctx, subject="Time to refresh your sew-in \U0001F485"))


def test_e2_body(mk):
    ctx = mk()
    assert "E2" not in codes(email_problems(ctx))
    assert "E2" in codes(email_problems(ctx, body="Hi Kiara,\n\nBook here: [BOOKING_LINK] Sew-In Maintenance"))
    assert "E2" in codes(email_problems(ctx, body=GOOD_BODY.replace("Hi Kiara,", "Hello Kiara,")))
    assert "E2" in codes(email_problems(ctx, body=GOOD_BODY.replace("[BOOKING_LINK]", "")))
    assert "E2" in codes(email_problems(ctx, body=GOOD_BODY.replace("[BOOKING_LINK]", "https://example.com")))
    noname = mk(first_name=None)
    assert "E2" not in codes(email_problems(noname, subject="Time to refresh your sew-in",
                                            body=GOOD_BODY.replace("Hi Kiara,", "Hi there,")))
    assert "E2" in codes(V.validate_draft({"email_subject": GOOD_SUBJECT, "email_body": None}, ctx, ["email"]))


def test_e3_no_signoff(mk):
    ctx = mk()
    assert "E3" not in codes(email_problems(ctx))
    assert "E3" in codes(email_problems(ctx, body=GOOD_BODY + "\n\nBest,\nHair Queen LA"))
    assert "E3" in codes(email_problems(ctx, body=GOOD_BODY + "\n\nThe Hair Queen LA team"))
    assert "E3" in codes(email_problems(ctx, body=GOOD_BODY + " Reply STOP to end"))


# ------------------------------------------------------------------ T2, B1
def test_t2_touch2_must_not_repeat(mk):
    t1 = V.substitute(GOOD_SMS, LINK)
    ctx = mk(touch=2, openings=None, previous={"sms": t1, "sent_text": "Nov 26"})
    follow = ("Hair Queen LA: Hi Kiara, just a quick follow-up: your Sew-In Maintenance ($300) is easy to book "
              "here: [BOOKING_LINK] Reply STOP to end")
    assert "T2" not in codes(sms_problems(ctx, follow))
    repeat = ("Hair Queen LA: Hi Kiara! It's been about 5 weeks since your sew-in, a good time for a Sew-In "
              "Maintenance ($300) to keep it neat: [BOOKING_LINK] Reply STOP to end")
    assert "T2" in codes(sms_problems(ctx, repeat))


def test_b1_batch_warning():
    a = V.substitute(GOOD_SMS, LINK)
    w = V.batch_warnings({"1": GOOD_SMS, "2": GOOD_SMS.replace("Kiara", "Nia"), "3": "Hair Queen LA: totally "
                          "different words here [BOOKING_LINK] Reply STOP to end", "4": ""})
    assert "1" in w and "2" in w and "3" not in w
    assert w["1"][0].startswith("B1")
    assert V.jaccard("", "") == 0.0
    assert a  # sanity


def test_jaccard_and_core():
    assert V.jaccard("a b c", "a b c") == 1.0
    assert V.sms_core("Hair Queen LA: Hi there [BOOKING_LINK] Reply STOP to end").split() == ["Hi", "there"]
    assert Decimal(300) in V._numbers("$300 and 10%")

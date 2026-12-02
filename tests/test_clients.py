"""API clients (04): User-Agent, read retries, no send retries, 404s, request shapes, response parsing."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
import respx

from hqgrowth.clients.acuity import AcuityClient
from hqgrowth.clients.base import ApiError, SendTimeout
from hqgrowth.clients.ghl import GhlClient
from hqgrowth.clients.reachinbox import ReachInboxClient, text_to_html
from hqgrowth.clients.shopify import ShopifyClient, code_usable

GHL = "https://services.leadconnectorhq.com"
RI = "https://api.reachinbox.ai/api/v1"
AC = "https://acuityscheduling.com/api/v1"
SHOP = "https://hq-test.myshopify.com"
TOKEN = "pit-SUPER-SECRET-TOKEN"


class Sleeps(list):
    def __call__(self, s: float) -> None:
        self.append(s)


@pytest.fixture()
def sleeps():
    return Sleeps()


@pytest.fixture()
def ghl(sleeps):
    return GhlClient(TOKEN, "loc1", sleep=sleeps)


@pytest.fixture()
def ri(sleeps):
    return ReachInboxClient("ri-SECRET-KEY", sleep=sleeps)


@pytest.fixture()
def acuity(sleeps):
    return AcuityClient("12345", "acuity-SECRET", sleep=sleeps)


@pytest.fixture()
def shop(sleeps):
    return ShopifyClient("hq-test.myshopify.com", "cid", "csecret", sleep=sleeps)


# ------------------------------------------------------------------ shared behaviour
@respx.mock
def test_user_agent_on_every_client(ghl, ri, acuity, shop):
    g = respx.get(f"{GHL}/contacts/search/duplicate").respond(200, json={"contact": None})
    r = respx.get(f"{RI}/leads/details").respond(404)
    a = respx.get(f"{AC}/appointment-types").respond(200, json=[])
    t = respx.post(f"{SHOP}/admin/oauth/access_token").respond(200, json={"access_token": "tok", "expires_in": 86399})
    q = respx.post(f"{SHOP}/admin/api/2026-10/graphql.json").respond(200, json={"data": {"codeDiscountNodeByCode": None}})
    ghl.find_contact(phone="+13235550101")
    ri.find_lead("1", "a@example.com")
    acuity.appointment_types()
    shop.discount_code("X")
    for route in (g, r, a, t, q):
        assert route.calls.last.request.headers["user-agent"] == "hq-growth/1.0"
    assert g.calls.last.request.headers["authorization"] == f"Bearer {TOKEN}"
    assert g.calls.last.request.headers["version"] == "2021-07-28"
    assert a.calls.last.request.headers["authorization"].startswith("Basic ")


@respx.mock
def test_reads_retry_on_429_5xx_and_network_errors(acuity, sleeps):
    route = respx.get(f"{AC}/appointment-types").mock(side_effect=[
        httpx.Response(500), httpx.Response(429), httpx.ConnectError("down"), httpx.Response(200, json=[{"id": 1}])])
    assert acuity.appointment_types() == [{"id": 1}]
    assert route.call_count == 4
    assert [s for s in sleeps if s >= 1] == [1.0, 2.0, 4.0]   # backoff (throttle sleeps are < 1 s)


@respx.mock
def test_reads_give_up_after_three_retries(acuity):
    route = respx.get(f"{AC}/appointment-types").respond(503, text="maintenance")
    with pytest.raises(ApiError) as e:
        acuity.appointment_types()
    assert route.call_count == 4 and e.value.status == 503 and e.value.service == "acuity"


@respx.mock
def test_read_timeout_retried_then_raises(ghl):
    route = respx.get(f"{GHL}/contacts/search/duplicate").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ApiError) as e:
        ghl.find_contact(phone="+13235550101")
    assert route.call_count == 4 and e.value.timeout


@respx.mock
def test_4xx_not_retried_and_token_never_in_error(ghl):
    route = respx.get(f"{GHL}/contacts/search/duplicate").respond(401, text="invalid token")
    with pytest.raises(ApiError) as e:
        ghl.find_contact(phone="+13235550101")
    assert route.call_count == 1
    assert TOKEN not in str(e.value) and TOKEN not in repr(e.value)
    assert "401" in str(e.value)


# ------------------------------------------------------------------ sends: exactly one attempt
@respx.mock
def test_ghl_send_sms_never_retried_on_500(ghl):
    route = respx.post(f"{GHL}/conversations/messages").respond(500, text="oops")
    with pytest.raises(ApiError) as e:
        ghl.send_sms(contact_id="c1", message="Hair Queen LA: hi")
    assert route.call_count == 1 and not isinstance(e.value, SendTimeout)
    assert TOKEN not in str(e.value)


@respx.mock
def test_ghl_send_sms_timeout_is_not_retried(ghl):
    route = respx.post(f"{GHL}/conversations/messages").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(SendTimeout) as e:
        ghl.send_sms(contact_id="c1", message="Hair Queen LA: hi")
    assert route.call_count == 1
    assert "may have been sent" in str(e.value)


@respx.mock
def test_ghl_send_sms_ok_body(ghl):
    route = respx.post(f"{GHL}/conversations/messages").respond(200, json={"conversationId": "cv", "messageId": "m1"})
    assert ghl.send_sms(contact_id="c1", message="txt") == {"conversationId": "cv", "messageId": "m1"}
    req = route.calls.last.request
    assert json.loads(req.content) == {"type": "SMS", "contactId": "c1", "message": "txt"}
    assert req.headers["version"] == "2021-04-15"


@respx.mock
def test_reachinbox_add_lead_never_retried(ri):
    route = respx.post(f"{RI}/leads/add").respond(502)
    with pytest.raises(ApiError):
        ri.add_lead(campaign_id="9", email="a@example.com", first_name="Kiara", subject="s", body_html="<p>b</p>")
    assert route.call_count == 1
    route.mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(SendTimeout) as e:
        ri.add_lead(campaign_id="9", email="a@example.com", first_name="Kiara", subject="s", body_html="<p>b</p>")
    assert route.call_count == 2 and "may have been sent" in str(e.value)


# ------------------------------------------------------------------ GHL
@respx.mock
def test_ghl_find_contact_404_and_null(ghl):
    route = respx.get(f"{GHL}/contacts/search/duplicate")
    route.respond(404)
    assert ghl.find_contact(phone="+13235550101") is None
    route.respond(200, json={"contact": None})
    assert ghl.find_contact(email="a@example.com") is None
    assert route.calls.last.request.url.params["email"] == "a@example.com"
    route.respond(200, json={"contact": {"id": "c9", "dnd": False}})
    assert ghl.find_contact(phone="+13235550101") == {"id": "c9", "dnd": False}
    assert route.calls.last.request.url.params["number"] == "+13235550101"
    assert ghl.find_contact() is None


@respx.mock
def test_ghl_recent_messages_uses_newest_conversation(ghl):
    respx.get(f"{GHL}/conversations/search").respond(200, json={"conversations": [
        {"id": "old", "lastMessageDate": 1000}, {"id": "new", "lastMessageDate": 5000}]})
    new = respx.get(f"{GHL}/conversations/new/messages").respond(200, json={"messages": {"messages": [
        {"direction": "outbound", "messageType": "TYPE_SMS", "dateAdded": "2026-12-01T10:00:00Z"}]}})
    old = respx.get(f"{GHL}/conversations/old/messages").respond(200, json={"messages": {"messages": []}})
    msgs = ghl.recent_messages("c1")
    assert len(msgs) == 1 and new.called and not old.called
    respx.get(f"{GHL}/conversations/search").respond(200, json={"conversations": []})
    assert ghl.recent_messages("c2") == []


@respx.mock
def test_ghl_upsert_contact_and_tags(ghl):
    up = respx.post(f"{GHL}/contacts/upsert").respond(200, json={"contact": {"id": "c1", "dnd": False}, "new": True})
    assert ghl.upsert_contact(phone="+13235550101", first_name="Kiara")["id"] == "c1"
    body = json.loads(up.calls.last.request.content)
    assert body == {"locationId": "loc1", "phone": "+13235550101", "source": "Acuity (salon rebooking)",
                    "firstName": "Kiara"}
    ghl.upsert_contact(phone="+13235550101")
    assert "firstName" not in json.loads(up.calls.last.request.content)
    up.respond(200, json={"contact": {}})
    with pytest.raises(ApiError):
        ghl.upsert_contact(phone="+13235550101")
    tags = respx.post(f"{GHL}/contacts/c1/tags").respond(200, json={})
    ghl.add_tags(contact_id="c1", tags=["salon-rebooking"])
    assert json.loads(tags.calls.last.request.content) == {"tags": ["salon-rebooking"]}


# ------------------------------------------------------------------ Acuity
@respx.mock
def test_acuity_appointments_split_into_200_day_ranges(acuity):
    def handler(request):
        return httpx.Response(200, json=[{"id": 1}, {"id": int(request.url.params["minDate"][-2:])}])

    route = respx.get(f"{AC}/appointments").mock(side_effect=handler)
    lo, hi = date(2025, 10, 28), date(2026, 12, 2)
    out = acuity.appointments(lo, hi)
    ranges = []
    for call in route.calls:
        p = call.request.url.params
        assert p["showall"] == "true" and p["excludeForms"] == "true" and p["max"] == "5000"
        a, b = date.fromisoformat(p["minDate"]), date.fromisoformat(p["maxDate"])
        assert (b - a).days <= 199
        ranges.append((a, b))
    assert ranges[0][0] == lo and ranges[-1][1] == hi
    for (a1, b1), (a2, _) in zip(ranges, ranges[1:]):
        assert a2 == b1 + timedelta(days=1)
    assert len(ranges) == 3
    assert len({a["id"] for a in out}) == len(out)    # de-duplicated by id


@respx.mock
def test_acuity_future_and_availability(acuity):
    r = respx.get(f"{AC}/appointments").respond(200, json=[{"id": 5}])
    assert acuity.future_appointments(today=date(2026, 12, 2), email="a@example.com") == [{"id": 5}]
    p = r.calls.last.request.url.params
    assert p["email"] == "a@example.com" and p["showall"] == "false" and p["minDate"] == "2026-12-02"
    acuity.future_appointments(today=date(2026, 12, 2), phone="+13235550101")
    assert r.calls.last.request.url.params["phone"] == "+13235550101"
    assert acuity.future_appointments(today=date(2026, 12, 2)) == []
    av = respx.get(f"{AC}/availability/dates").respond(200, json=[{"date": "2026-12-03"}, {"date": "2026-12-05"}])
    assert acuity.availability_dates(87792196, "2026-12") == ["2026-12-03", "2026-12-05"]
    assert av.calls.last.request.url.params["timezone"] == "America/Los_Angeles"
    respx.get(f"{AC}/appointment-types").respond(200, json={"oops": 1})
    with pytest.raises(ApiError):
        acuity.appointment_types()


# ------------------------------------------------------------------ ReachInbox
@respx.mock
def test_reachinbox_send_email_find_delete_wait_add(ri, sleeps):
    order = []
    respx.get(f"{RI}/leads/details").mock(side_effect=lambda r: order.append("find") or httpx.Response(
        200, json={"data": {"id": 77, "email": "a@example.com"}}))
    dele = respx.post(f"{RI}/leads/action").mock(side_effect=lambda r: order.append("delete") or httpx.Response(200))
    add = respx.post(f"{RI}/leads/add").mock(side_effect=lambda r: order.append("add") or httpx.Response(
        200, json={"message": "Leads are being added"}))
    ri.send_email(campaign_id="163466", email="a@example.com", first_name="Kiara", subject="Subj",
                  body_html="<p>Hi</p>")
    assert order == ["find", "delete", "add"]
    assert 5 in sleeps
    assert json.loads(dele.calls.last.request.content) == {"campaignId": 163466, "action": "delete",
                                                           "includeLeadIds": [77]}
    body = json.loads(add.calls.last.request.content)
    assert body == {"campaignId": 163466, "leads": [{"email": "a@example.com", "firstName": "Kiara",
                                                     "subject": "Subj", "body": "<p>Hi</p>"}],
                    "newCoreVariables": ["subject", "body"]}


@respx.mock
def test_reachinbox_lead_not_found_skips_delete(ri, sleeps):
    respx.get(f"{RI}/leads/details").respond(404)
    dele = respx.post(f"{RI}/leads/action").respond(200)
    add = respx.post(f"{RI}/leads/add").respond(200, json={})
    ri.send_email(campaign_id="1", email="a@example.com", first_name=None, subject="S", body_html="<p>x</p>")
    assert not dele.called and add.call_count == 1 and 5 not in sleeps
    assert json.loads(add.calls.last.request.content)["leads"][0]["firstName"] == ""


@respx.mock
def test_reachinbox_find_lead_shapes(ri):
    route = respx.get(f"{RI}/leads/details")
    route.respond(200, json={"data": [{"leadId": 3}]})
    assert ri.find_lead("1", "a@example.com") == 3
    route.respond(200, json={"data": None})
    assert ri.find_lead("1", "a@example.com") is None


def test_text_to_html():
    h = text_to_html('Hi <Kiara> & "friends",\n\nLine one\nLine two: https://HairQueenLA.as.me/?a=1&b=2.\n\n')
    assert h.startswith("<p>Hi &lt;Kiara&gt; &amp; &quot;friends&quot;,</p>")
    assert "<p>Line one<br>Line two: " in h
    assert '<a href="https://HairQueenLA.as.me/?a=1&amp;b=2">https://HairQueenLA.as.me/?a=1&amp;b=2</a>.</p>' in h
    assert h.count("<p>") == 2


# ------------------------------------------------------------------ Shopify
@respx.mock
def test_shopify_token_cached_and_consent_parsing(shop):
    tok = respx.post(f"{SHOP}/admin/oauth/access_token").respond(200, json={"access_token": "tok1",
                                                                           "expires_in": 86399})
    seen = []

    def gql(request):
        body = json.loads(request.content)
        seen.append(body["variables"])
        assert request.headers["x-shopify-access-token"] == "tok1"
        q = body["variables"].get("q", "")
        if q == "phone:+13235550101":
            return httpx.Response(200, json={"data": {"customers": {"nodes": [{
                "id": "gid://1", "defaultPhoneNumber": {"smsMarketingConsent": {"state": "UNSUBSCRIBED"}},
                "defaultEmailAddress": {"marketingState": "SUBSCRIBED"}}]}}})
        if q == "email:b@example.com":
            return httpx.Response(200, json={"data": {"customers": {"nodes": [{
                "id": "gid://2", "defaultPhoneNumber": None, "defaultEmailAddress": {"marketingState": "UNSUBSCRIBED"}}]}}})
        return httpx.Response(200, json={"data": {"customers": {"nodes": []}}})

    respx.post(f"{SHOP}/admin/api/2026-10/graphql.json").mock(side_effect=gql)
    assert shop.consent(phone="+13235550101") == {"sms": "UNSUBSCRIBED", "email": "SUBSCRIBED"}
    assert shop.consent(phone="+13235550199") is None                       # not found = unknown
    assert shop.consent(phone="+13235550199", email="b@example.com") == {"sms": None, "email": "UNSUBSCRIBED"}
    assert shop.consent() is None
    assert tok.call_count == 1                                             # cached
    assert json.loads(tok.calls.last.request.content) == {"client_id": "cid", "client_secret": "csecret",
                                                          "grant_type": "client_credentials"}


@respx.mock
def test_shopify_discount_code_and_errors(shop):
    respx.post(f"{SHOP}/admin/oauth/access_token").respond(200, json={"access_token": "tok", "expires_in": 86399})
    q = respx.post(f"{SHOP}/admin/api/2026-10/graphql.json")
    q.respond(200, json={"data": {"codeDiscountNodeByCode": {"id": "x", "codeDiscount": {
        "title": "Welcome", "status": "ACTIVE", "startsAt": "2026-01-01T00:00:00Z", "endsAt": None}}}})
    assert shop.discount_code("WELCOME25")["status"] == "ACTIVE"
    q.respond(200, json={"data": {"codeDiscountNodeByCode": None}})
    assert shop.discount_code("NOPE") is None
    q.respond(200, json={"errors": [{"message": "bad"}]})
    with pytest.raises(ApiError):
        shop.discount_code("X")


@respx.mock
def test_shopify_token_failure(shop):
    respx.post(f"{SHOP}/admin/oauth/access_token").respond(200, json={})
    with pytest.raises(ApiError):
        shop.consent(phone="+13235550101")


def test_code_usable():
    day = datetime(2026, 12, 2, 18, tzinfo=timezone.utc)
    assert code_usable({"status": "ACTIVE", "endsAt": None}, day)
    assert code_usable({"status": "ACTIVE", "endsAt": "2026-12-20T00:00:00Z"}, day)
    assert not code_usable({"status": "ACTIVE", "endsAt": "2026-12-08T00:00:00Z"}, day)   # < send day + 7
    assert not code_usable({"status": "EXPIRED", "endsAt": None}, day)
    assert not code_usable({"status": "SCHEDULED"}, day)
    assert not code_usable(None, day)
    assert not code_usable({"status": "ACTIVE", "endsAt": "not a date"}, day)

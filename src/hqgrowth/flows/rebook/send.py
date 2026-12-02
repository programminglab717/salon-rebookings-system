"""Send job: takes ready/approved/postponed messages whose planned_for has passed and, per message:

1. freshness check (05 E): price/name/link/offer/focus changed, or a dated fact went stale -> back to 'planned';
2. deterministic validation again (approved drafts may have been edited by a person);
3. contact policy JUST IN TIME (this one decides);
4. live: GHL upsert -> DND re-check -> SMS (no retry) -> ledger row -> tag; then ReachInbox email (no retry).
   shadow: nothing leaves the building; the calls that WOULD have been made are recorded in messages.decision.

A message is sent live only if the effective SEND_MODE is live AND its cycle was created in live mode.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from ...clients.base import ApiError, SendTimeout
from ...core import events, ledger, window
from ...core.policy import Decision, evaluate, ghl_dnd, load_policy_input
from ...log import get, last4
from . import store, validate as V
from .catalog import load_catalog
from .facts import fingerprint
from .models import CatalogEntry, Client
from .plan import FLOW, Ctx, current_cycle_offer, skip_message, validation_context

log = get("hqgrowth.send")


def sms_sent_today(ctx: Ctx) -> int:
    start, end = store.la_day_bounds(ctx.now)
    r = ctx.conn.execute("""SELECT count(*) AS n FROM growth.messages WHERE sent_at >= %s AND sent_at < %s
                              AND (sms_sent OR (status = 'shadow' AND decision->'sent_channels' ? 'sms'))""",
                         (start, end)).fetchone()
    return int(r["n"])


def run_send(ctx: Ctx) -> dict[str, Any]:
    s, now = ctx.settings, ctx.now
    if not window.in_window(now, s):
        return {"skipped": "outside the send window"}
    rows = ctx.conn.execute("""
        SELECT m.* FROM growth.messages m
        WHERE m.status IN ('ready', 'approved', 'postponed') AND m.planned_for <= %s
        ORDER BY m.touch DESC, m.planned_for, m.id LIMIT %s""", (now, s.MAX_SENDS_PER_TICK)).fetchall()
    counts: dict[str, int] = {}
    catalog = load_catalog(ctx.conn)
    synced = store.visits_synced_at(ctx.conn)
    for m in rows:
        try:
            outcome = process_message(ctx, m, catalog, synced)
        except Exception as e:  # one message never blocks the others
            log.exception("send: message %s crashed: %s", m["id"], type(e).__name__)
            outcome = "error"
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def _client(ctx: Ctx, key: str) -> Client | None:
    return store.load_clients(ctx.conn, [key]).get(key)


def is_stale(ctx: Ctx, m: dict[str, Any], cyc: dict[str, Any], catalog: dict[int, CatalogEntry]) -> str | None:
    """Freshness check (05 E). Returns why the draft is stale, or None."""
    facts = m.get("facts") or {}
    meta = facts.get("_meta") or {}
    svc = catalog.get(int(cyc["service_type_id"]))
    if svc is None or not svc.bookable:
        return "service no longer bookable"
    offer, focus = current_cycle_offer(ctx, cyc, ctx.now)
    fp = fingerprint(svc, offer, focus.fingerprint() if (focus and cyc.get("focus_week")) else None)
    if fp != meta.get("fingerprint"):
        return "service, price, link, offer or weekly focus changed since drafting"
    today = ctx.now.astimezone(store.LA).date().isoformat()
    if meta.get("drafted_on") != today and (facts.get("openings") or facts.get("occasion")):
        return "dated facts (openings / occasion) are from another day"
    return None


def back_to_planned(ctx: Ctx, m: dict[str, Any], why: str) -> None:
    ctx.conn.execute("""UPDATE growth.messages SET status = 'planned', sms_text = NULL, email_subject = NULL,
                          email_body_text = NULL, email_body_html = NULL, review = NULL,
                          validation = jsonb_build_object('redraft', %s::text), updated_at = now()
                        WHERE id = %s""", (why, m["id"]))


def process_message(ctx: Ctx, m: dict[str, Any], catalog: dict[int, CatalogEntry],
                    synced: datetime | None) -> str:
    conn, s, now = ctx.conn, ctx.settings, ctx.now
    cyc = conn.execute("SELECT * FROM growth.cycles WHERE id = %s", (m["cycle_id"],)).fetchone()
    if cyc is None or cyc["status"] != "active":
        skip_message(ctx, m, cyc, "the cycle has ended")
        return "skipped"
    client = _client(ctx, m["client_key"])
    if client is None:
        skip_message(ctx, m, cyc, "client not found", end_cycle="stopped")
        return "skipped"

    # 1. freshness
    why = is_stale(ctx, m, cyc, catalog)
    if why:
        back_to_planned(ctx, m, why)
        return "redraft"

    # 2. deterministic validation of exactly what would be sent
    facts = m["facts"] or {}
    link = (facts.get("_meta") or {}).get("link") or cyc["service_link"]
    featured_name = cyc["service_name"] if cyc.get("focus_week") else None
    vctx = validation_context(facts, catalog, ctx.rules, s, featured_name)
    draft = {"sms": V.to_placeholder(m.get("sms_text"), link), "email_subject": m.get("email_subject"),
             "email_body": V.to_placeholder(m.get("email_body_text"), link)}
    problems = V.validate_draft(draft, vctx, list(m["channels"]))
    if problems:
        conn.execute("UPDATE growth.messages SET status = 'needs_review', validation = %s, updated_at = now() "
                     "WHERE id = %s", (Jsonb({"problems": problems, "at": "send"}), m["id"]))
        events.emit(conn, flow_key=FLOW, kind="outcome", code="needs_review", severity="warning",
                    subject_type="growth_client", subject_id=m["client_key"],
                    title=f"Rebook draft needs review: {client.first_name or 'client'} ({cyc['service_name']})",
                    dedupe_key=f"rebook:needs_review:{m['id']}:send", needs_action=True,
                    data=_data(cyc, m, "failed checks at send time", {"problems": problems}, ctx.run_id))
        return "needs_review"

    # 3. contact policy, just in time
    sms_cap = "sms" in m["channels"] and sms_sent_today(ctx) >= s.MAX_SMS_PER_DAY
    tomorrow = store.la_day_bounds(now)[1]
    t1_sent = cyc.get("first_sent_at") if m["touch"] == 2 else None
    lr = load_policy_input(conn=conn, contact=store.contact_for(client, s, synced), settings=s, now=now,
                           touch=int(m["touch"]), acuity=ctx.apis.acuity, ghl=ctx.apis.ghl, shopify=ctx.apis.shopify,
                           planned_channels=tuple(m["channels"]), touch1_sent_at=t1_sent,
                           window=(True, window.next_window_start(tomorrow, s), sms_cap))
    store.save_client_side_effects(conn, client.client_key, ghl_contact=lr.ghl_contact, consent=lr.consent_update)
    dec = evaluate(lr.input)
    for ch in dec.opted_out_channels:
        if store.mark_opted_out(conn, client.client_key, ch, dec.reason):
            _opt_out_event(ctx, client, ch)
    dj = dec.to_json()
    conn.execute("UPDATE growth.messages SET decision = %s, updated_at = now() WHERE id = %s", (Jsonb(dj), m["id"]))

    if dec.action == "postpone":
        return _postpone(ctx, m, cyc, client, dec, dj)
    if dec.action in ("skip", "opt_out", "stop_cycle"):
        if dec.rule == "F5":                     # replied: skip touch 2, the cycle ends normally
            skip_message(ctx, m, cyc, dec.reason, decision=dj)
        elif dec.rule == "P3":                   # has a booking: track decides booked vs stopped
            skip_message(ctx, m, cyc, dec.reason, decision=dj)
            from .track import settle_cycle
            settle_cycle(ctx, cyc)
        else:
            skip_message(ctx, m, cyc, dec.reason, decision=dj, end_cycle="stopped")
        return "skipped"

    # 4. send
    channels = [c for c in dec.channels if (c == "sms" and m.get("sms_text"))
                or (c == "email" and m.get("email_subject") and m.get("email_body_text"))]
    if not channels:
        skip_message(ctx, m, cyc, "no drafted channel is allowed now", decision=dj,
                     end_cycle="stopped" if m["touch"] == 1 else None)
        return "skipped"
    conn.execute("UPDATE growth.messages SET status = 'sending', updated_at = now() WHERE id = %s", (m["id"],))
    live = s.live and cyc["mode"] == "live"
    if live:
        res = send_live(ctx, m, cyc, client, channels, lr.ghl_contact)
    else:
        res = record_shadow(m, client, channels)
    return _finish(ctx, m, cyc, client, dec, dj, res, live)


def _data(cyc: dict[str, Any], m: dict[str, Any], reason: str, checks: dict[str, Any], run_id: Any,
          channels: list[str] | None = None) -> dict[str, Any]:
    return {"variant": cyc["variant"], "cycle_type": cyc["cycle_type"], "service": cyc["service_name"],
            "touch": m["touch"], "channels": channels if channels is not None else list(m["channels"]),
            "reason": reason, "checks": checks, "run_id": run_id}


def _opt_out_event(ctx: Ctx, c: Client, ch: str) -> None:
    events.emit(ctx.conn, flow_key=FLOW, kind="outcome", code="opted_out", subject_type="growth_client",
                subject_id=c.client_key,
                title=f"Opted out of {'SMS' if ch == 'sms' else 'email'}: {c.first_name or 'client'}",
                dedupe_key=f"rebook:opted_out:{c.client_key}:{ch}",
                data={"channels": [ch], "reason": "opt-out detected at send time", "run_id": ctx.run_id})


def _postpone(ctx: Ctx, m: dict[str, Any], cyc: dict[str, Any], client: Client, dec: Decision,
              dj: dict[str, Any]) -> str:
    s, now = ctx.settings, ctx.now
    until = dec.postpone_until or (now + timedelta(days=1))
    first = m.get("first_planned_for") or m["planned_for"]
    limit = s.MAX_POSTPONE_DAYS if m["touch"] == 1 else s.TOUCH2_MAX_POSTPONE_DAYS
    if until > first + timedelta(days=limit):
        reason = f"postponed for more than {limit} days ({dec.reason})"
        if m["touch"] == 1:
            skip_message(ctx, m, cyc, reason, decision=dj, end_cycle="discarded")
            ctx.conn.execute("UPDATE growth.clients SET flow_status = 'eligible', updated_at = now() "
                             "WHERE client_key = %s AND flow_status = 'in_cycle'", (client.client_key,))
        else:
            skip_message(ctx, m, cyc, reason, decision=dj)
        return "skipped"
    ctx.conn.execute("UPDATE growth.messages SET status = 'postponed', planned_for = %s, updated_at = now() "
                     "WHERE id = %s", (until, m["id"]))
    if dec.rule != "P15":
        events.emit(ctx.conn, flow_key=FLOW, kind="outcome", code="postponed", subject_type="growth_client",
                    subject_id=client.client_key,
                    title=f"Rebook message postponed: {client.first_name or 'client'} ({dec.reason})"[:119],
                    dedupe_key=f"rebook:postponed:{m['id']}:{events.la_date(now)}",
                    data=_data(cyc, m, dec.reason, dj.get("checks") or {}, ctx.run_id) | {"rule": dec.rule})
    return "postponed"


def send_live(ctx: Ctx, m: dict[str, Any], cyc: dict[str, Any], client: Client, channels: list[str],
              found_contact: dict[str, Any] | None) -> dict[str, Any]:
    """Real sends. No retries anywhere in here (build pack rule 5)."""
    s, conn = ctx.settings, ctx.conn
    ghl, ri = ctx.apis.ghl, ctx.apis.reachinbox
    res: dict[str, Any] = {"sms_sent": False, "email_sent": False, "errors": [], "sent_channels": [],
                           "sms_failed": False, "sms_opted_out": False, "ghl_contact_id": None, "ghl_message_id": None}
    if "sms" in channels:
        try:
            contact = ghl.upsert_contact(phone=client.phone_e164,
                                         first_name=client.first_name if found_contact is None else None)
            res["ghl_contact_id"] = contact.get("id")
            sms_dnd, _ = ghl_dnd(contact)
        except ApiError as e:
            res["errors"].append(f"sms: GoHighLevel contact upsert failed ({e.status})")
            res["sms_failed"] = True
            contact, sms_dnd = None, False
        if contact is not None and sms_dnd:
            res["sms_opted_out"] = True
            if store.mark_opted_out(conn, client.client_key, "sms", "GoHighLevel DND at send time"):
                _opt_out_event(ctx, client, "sms")
        elif contact is not None:
            try:
                r = ghl.send_sms(contact_id=contact["id"], message=m["sms_text"])
                res["sms_sent"] = True
                res["ghl_message_id"] = r.get("messageId")
                res["sent_channels"].append("sms")
                log.info("SMS sent: message %s to %s", m["id"], last4(client.phone_e164))
            except SendTimeout:
                res["errors"].append("sms: timeout (may have been sent)")
                res["sms_failed"] = True
            except ApiError as e:
                res["errors"].append(f"sms: GoHighLevel error {e.status}")
                res["sms_failed"] = True
            if res["sms_sent"]:
                ledger.record_sms(conn, flow_key=FLOW, client_key=client.client_key, phone_e164=client.phone_e164)
                first_live = conn.execute("SELECT count(*) AS n FROM growth.messages WHERE client_key = %s "
                                          "AND sms_sent AND id <> %s", (client.client_key, m["id"])).fetchone()["n"] == 0
                if first_live and s.GHL_TAG:
                    try:
                        ghl.add_tags(contact_id=contact["id"], tags=[s.GHL_TAG])
                    except ApiError:
                        res["errors"].append("tag: could not add the GoHighLevel tag")
    if "email" in channels and not res["sms_failed"]:
        try:
            ri.send_email(campaign_id=s.REACHINBOX_CAMPAIGN_ID, email=client.email, first_name=client.first_name,
                          subject=m["email_subject"], body_html=_html(m))
            res["email_sent"] = True
            res["sent_channels"].append("email")
            log.info("Email queued: message %s", m["id"])
        except SendTimeout:
            res["errors"].append("email: timeout (may have been sent)")
        except ApiError as e:
            res["errors"].append(f"email: ReachInbox error {e.status}")
    elif "email" in channels:
        res["errors"].append("email: not sent because the SMS failed")
    return res


def _html(m: dict[str, Any]) -> str:
    from ...clients.reachinbox import text_to_html

    return m.get("email_body_html") or text_to_html(m.get("email_body_text") or "")


def record_shadow(m: dict[str, Any], client: Client, channels: list[str]) -> dict[str, Any]:
    """Shadow mode: no API write is made. Record what WOULD have been called."""
    calls: list[dict[str, Any]] = []
    if "sms" in channels:
        calls += [{"service": "ghl", "call": "upsert_contact", "phone": last4(client.phone_e164)},
                  {"service": "ghl", "call": "send_sms", "chars": len(m.get("sms_text") or "")},
                  {"service": "db", "call": "ig_followup_sends insert"}]
    if "email" in channels:
        calls += [{"service": "reachinbox", "call": "find_lead/delete_lead/add_lead",
                   "subject_chars": len(m.get("email_subject") or "")}]
    return {"sms_sent": False, "email_sent": False, "errors": [], "sent_channels": list(channels),
            "shadow_calls": calls, "sms_failed": False, "sms_opted_out": False}


def _finish(ctx: Ctx, m: dict[str, Any], cyc: dict[str, Any], client: Client, dec: Decision, dj: dict[str, Any],
            res: dict[str, Any], live: bool) -> str:
    conn, now = ctx.conn, ctx.now
    dj = dict(dj)
    dj["sent_channels"] = res["sent_channels"]
    if not live:
        dj["shadow_calls"] = res.get("shadow_calls", [])
    any_sent = bool(res["sms_sent"] or res["email_sent"])
    if not live:
        status = "shadow"
    elif any_sent:
        status = "sent"
    elif res["sms_opted_out"] and not res["errors"]:
        status = "skipped"
    else:
        status = "failed"
    err = "; ".join(res["errors"]) or None
    conn.execute("""UPDATE growth.messages SET status = %s, sms_sent = %s, email_sent = %s,
                      sent_at = CASE WHEN %s IN ('sent', 'shadow') THEN %s ELSE sent_at END,
                      ghl_contact_id = %s, ghl_message_id = %s, error = %s, decision = %s,
                      skip_reason = CASE WHEN %s = 'skipped' THEN 'SMS opted out at send time' ELSE skip_reason END,
                      updated_at = now() WHERE id = %s""",
                 (status, res["sms_sent"], res["email_sent"], status, now, res.get("ghl_contact_id"),
                  res.get("ghl_message_id"), err, Jsonb(dj), status, m["id"]))
    name = client.first_name or "client"
    chan_txt = " + ".join("SMS" if c == "sms" else "email" for c in res["sent_channels"]) or "message"
    if status in ("sent", "shadow"):
        conn.execute("""UPDATE growth.cycles SET touches_sent = touches_sent + 1,
                          first_sent_at = coalesce(first_sent_at, %s) WHERE id = %s""", (now, cyc["id"]))
        if live:
            conn.execute("""UPDATE growth.clients SET last_message_at = %s,
                              last_featured_at = CASE WHEN %s = 'featured' THEN %s ELSE last_featured_at END,
                              updated_at = now() WHERE client_key = %s""",
                         (now, cyc["cycle_type"], now, client.client_key))
        code = "sent" if live else "shadow"
        title = (f"Rebook {chan_txt} sent: {name} ({cyc['service_name']})" if live
                 else f"Rebook {chan_txt} drafted (test mode): {name} ({cyc['service_name']})")
        events.emit(conn, flow_key=FLOW, kind="outcome", code=code, subject_type="growth_client",
                    subject_id=client.client_key, title=title, dedupe_key=f"rebook:{code}:{m['id']}",
                    data=_data(cyc, m, dec.reason, dj.get("checks") or {}, ctx.run_id, res["sent_channels"]))
        if err:
            events.emit(conn, flow_key=FLOW, kind="error", code="failed", severity="warning",
                        subject_type="growth_client", subject_id=client.client_key,
                        title=f"Rebook message partly failed: {name} ({err})"[:119],
                        dedupe_key=f"rebook:failed:{m['id']}", needs_action=True,
                        data=_data(cyc, m, err, {}, ctx.run_id, res["sent_channels"]))
    elif status == "failed":
        events.emit(conn, flow_key=FLOW, kind="error", code="failed", severity="warning",
                    subject_type="growth_client", subject_id=client.client_key,
                    title=f"Rebook message failed: {name} ({err})"[:119], dedupe_key=f"rebook:failed:{m['id']}",
                    needs_action=True, data=_data(cyc, m, err or "failed", {}, ctx.run_id))
        # never retried; a timeout may have delivered it, so the client rests like after any ended cycle
        conn.execute("UPDATE growth.cycles SET status = 'stopped', stop_reason = %s, ended_at = %s "
                     "WHERE id = %s AND status = 'active'", (f"send failed: {err}"[:300], now, cyc["id"]))
    else:
        events.emit(conn, flow_key=FLOW, kind="outcome", code="skipped", subject_type="growth_client",
                    subject_id=client.client_key, title=f"Rebook message skipped: {name} (SMS opted out)",
                    dedupe_key=f"rebook:skipped:{m['id']}", data=_data(cyc, m, "SMS opted out", {}, ctx.run_id))
        if m["touch"] == 1:
            conn.execute("UPDATE growth.cycles SET status = 'stopped', stop_reason = 'opted out', ended_at = %s "
                         "WHERE id = %s AND status = 'active'", (now, cyc["id"]))
    return status

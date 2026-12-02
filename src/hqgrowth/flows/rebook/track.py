"""Track job: bookings after messages (booked + value), opt-outs after our SMS, end of the attribution window
(no_response), stale unsent cycles, rest/dormancy (clients.flow_status) and retention.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from ...core import events
from ...core.policy import ghl_dnd
from ...log import get
from . import store
from .plan import FLOW, Ctx

log = get("hqgrowth.track")

PENDING = ("planned", "waiting_ai", "ready", "needs_review", "approved", "postponed")


def _bookings(ctx: Ctx, client_key: str) -> list[dict[str, Any]]:
    return ctx.conn.execute("""SELECT appt_id, booked_at, starts_at, type_name, price, status FROM growth.salon_visits
                               WHERE client_key = %s AND status IN ('upcoming', 'completed') AND booked_at IS NOT NULL
                               ORDER BY booked_at""", (client_key,)).fetchall()


def _end(ctx: Ctx, cyc: dict[str, Any], status: str, reason: str | None, **booked: Any) -> None:
    ctx.conn.execute("""UPDATE growth.cycles SET status = %s, stop_reason = %s, ended_at = %s,
                          booked_appt_id = %s, booked_at = %s, booked_type_name = %s, booked_value = %s
                        WHERE id = %s AND status = 'active'""",
                     (status, reason, ctx.now, booked.get("appt_id"), booked.get("booked_at"),
                      booked.get("type_name"), booked.get("value"), cyc["id"]))
    ctx.conn.execute("""UPDATE growth.messages SET status = 'skipped', skip_reason = %s, updated_at = now()
                        WHERE cycle_id = %s AND status = ANY(%s)""",
                     (f"cycle ended: {reason or status}", cyc["id"], list(PENDING)))


def settle_cycle(ctx: Ctx, cyc: dict[str, Any]) -> str | None:
    """Decide whether an active cycle ends now. Returns the new status, or None if it stays active."""
    s, now = ctx.settings, ctx.now
    first = cyc.get("first_sent_at")
    bookings = _bookings(ctx, cyc["client_key"])
    if first:
        window_end = first + timedelta(days=s.ATTRIBUTION_DAYS)
        after = [b for b in bookings if first < b["booked_at"] <= window_end]
        if after:
            b = after[0]
            _end(ctx, cyc, "booked", "booked after a message", appt_id=b["appt_id"], booked_at=b["booked_at"],
                 type_name=b["type_name"], value=b["price"])
            name = (ctx.conn.execute("SELECT first_name FROM growth.clients WHERE client_key = %s",
                                     (cyc["client_key"],)).fetchone() or {}).get("first_name")
            events.emit(ctx.conn, flow_key=FLOW, kind="outcome", code="booked", subject_type="growth_client",
                        subject_id=cyc["client_key"],
                        title=f"Client booked after a message: {name or 'client'} ({b['type_name'] or 'service'})"[:119],
                        dedupe_key=f"rebook:booked:{cyc['id']}",
                        data={"variant": cyc["variant"], "cycle_type": cyc["cycle_type"],
                              "service": cyc["service_name"], "touch": cyc["touches_sent"], "channels": None,
                              "reason": "booking created within the attribution window",
                              "checks": {"booked_value": float(b["price"] or 0), "mode": cyc["mode"]},
                              "run_id": ctx.run_id})
            return "booked"
        before = [b for b in bookings if b["booked_at"] <= first and b["starts_at"] > now and b["status"] == "upcoming"]
        if before:
            _end(ctx, cyc, "stopped", "has a booking made before the first message")
            return "stopped"
        if now > window_end:
            _end(ctx, cyc, "no_response", "no booking within the attribution window")
            return "no_response"
        return None
    # never sent yet
    future = [b for b in bookings if b["starts_at"] > now and b["status"] == "upcoming"]
    if future:
        _end(ctx, cyc, "stopped", "has a booking")
        return "stopped"
    t1 = ctx.conn.execute("SELECT status, first_planned_for, planned_for FROM growth.messages "
                          "WHERE cycle_id = %s AND touch = 1", (cyc["id"],)).fetchone()
    if t1 and t1["status"] in PENDING:
        first_planned = t1["first_planned_for"] or t1["planned_for"]
        if now > first_planned + timedelta(days=s.MAX_POSTPONE_DAYS):
            _end(ctx, cyc, "discarded", f"first message not sent within {s.MAX_POSTPONE_DAYS} days")
            return "discarded"
    if t1 is None or t1["status"] in ("skipped", "failed", "discarded"):
        _end(ctx, cyc, "discarded", "first message was not sent")
        return "discarded"
    return None


def settle_cycles(ctx: Ctx) -> dict[str, int]:
    out: dict[str, int] = {}
    for cyc in ctx.conn.execute("SELECT * FROM growth.cycles WHERE status = 'active' ORDER BY id").fetchall():
        st = settle_cycle(ctx, cyc)
        if st:
            out[f"cycles_{st}"] = out.get(f"cycles_{st}", 0) + 1
    return out


def detect_opt_outs(ctx: Ctx) -> int:
    """Live only: GHL DND set after our SMS -> SMS opted out, open cycle stopped."""
    if not ctx.settings.live or ctx.apis.ghl is None:
        return 0
    since = ctx.now - timedelta(days=ctx.settings.ATTRIBUTION_DAYS + ctx.settings.TOUCH2_DELAY_DAYS)
    rows = ctx.conn.execute("""SELECT DISTINCT c.client_key, c.phone_e164, c.first_name FROM growth.messages m
                               JOIN growth.clients c ON c.client_key = m.client_key
                               WHERE m.sms_sent AND m.sent_at > %s AND c.sms_state <> 'opted_out'""",
                            (since,)).fetchall()
    n = 0
    for r in rows:
        try:
            contact = ctx.apis.ghl.find_contact(phone=r["phone_e164"])
        except Exception:
            continue  # read failure: try again next hour
        sms_dnd, _ = ghl_dnd(contact)
        if sms_dnd and store.mark_opted_out(ctx.conn, r["client_key"], "sms", "GoHighLevel DND after our SMS"):
            n += 1
            events.emit(ctx.conn, flow_key=FLOW, kind="outcome", code="opted_out", subject_type="growth_client",
                        subject_id=r["client_key"], title=f"Opted out of SMS: {r['first_name'] or 'client'}",
                        dedupe_key=f"rebook:opted_out:{r['client_key']}:sms",
                        data={"channels": ["sms"], "reason": "STOP / DND after our SMS", "run_id": ctx.run_id})
            for cyc in ctx.conn.execute("SELECT * FROM growth.cycles WHERE client_key = %s AND status = 'active'",
                                        (r["client_key"],)).fetchall():
                _end(ctx, cyc, "stopped", "opted out of SMS")
    return n


def refresh_flow_status(ctx: Ctx) -> dict[str, int]:
    """clients.flow_status / rest_until / dormant_until from the cycles of the CURRENT mode (shadow cycles are
    ignored once live). 'paused' and 'opted_out' are kept."""
    s, now = ctx.settings, ctx.now
    clients = store.load_clients(ctx.conn)
    hists = store.load_histories(ctx.conn, s.SEND_MODE, clients, now)
    counts: dict[str, int] = {}
    for key, c in clients.items():
        if c.flow_status in ("paused", "opted_out"):
            counts[c.flow_status] = counts.get(c.flow_status, 0) + 1
            continue
        h = hists[key]
        rest_until = h.last_ended_at + timedelta(days=s.REST_DAYS) if h.last_ended_at else None
        dormant_until = None
        if h.unbooked_180d >= s.MAX_CYCLES_PER_180D and h.last_no_response_end:
            dormant_until = h.last_no_response_end + timedelta(days=s.DORMANT_DAYS)
        if h.has_active:
            st = "in_cycle"
        elif dormant_until and dormant_until > now:
            st = "dormant"
        elif rest_until and rest_until > now:
            st = "resting"
        else:
            st = "eligible"
        counts[st] = counts.get(st, 0) + 1
        if (st, rest_until, dormant_until) != (c.flow_status, c.rest_until, c.dormant_until):
            ctx.conn.execute("""UPDATE growth.clients SET flow_status = %s, rest_until = %s, dormant_until = %s,
                                  updated_at = now() WHERE client_key = %s AND flow_status NOT IN ('paused', 'opted_out')""",
                             (st, rest_until, dormant_until if st == "dormant" else None, key))
    return counts


def retention(ctx: Ctx) -> dict[str, int]:
    a = ctx.conn.execute("""UPDATE growth.ai_calls SET prompt_text = NULL, output_text = NULL
                            WHERE at < %s AND (prompt_text IS NOT NULL OR output_text IS NOT NULL)""",
                         (ctx.now - timedelta(days=30),)).rowcount
    b = ctx.conn.execute("DELETE FROM growth.runs WHERE started_at < %s", (ctx.now - timedelta(days=90),)).rowcount
    return {"ai_text_cleared": a, "runs_deleted": b}


def run_track(ctx: Ctx) -> dict[str, Any]:
    counts: dict[str, Any] = {}
    counts.update(settle_cycles(ctx))
    counts["opt_outs"] = detect_opt_outs(ctx)
    counts["flow_status"] = refresh_flow_status(ctx)
    counts.update(retention(ctx))
    return counts

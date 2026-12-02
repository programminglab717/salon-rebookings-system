"""DB read/write helpers for the rebook flow (used by plan, send and track)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from ...core.policy import Contact
from ...core import identity
from .models import Client, CycleHistory, Visit

LA = ZoneInfo("America/Los_Angeles")


def la_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    d = now.astimezone(LA).date()
    start = datetime(d.year, d.month, d.day, tzinfo=LA)
    return start, start + timedelta(days=1)


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def load_clients(conn: Any, keys: list[str] | None = None) -> dict[str, Client]:
    with conn.cursor() as cur:
        if keys is None:
            cur.execute("SELECT * FROM growth.clients")
        else:
            cur.execute("SELECT * FROM growth.clients WHERE client_key = ANY(%s)", (keys,))
        rows = cur.fetchall()
        clients = {r["client_key"]: Client.from_row(r) for r in rows}
        cur.execute("""SELECT appt_id, client_key, appt_type_id, type_name, family, starts_at, booked_at, price, status
                       FROM growth.salon_visits WHERE status = 'completed'""" +
                    ("" if keys is None else " AND client_key = ANY(%s)") + " ORDER BY starts_at DESC",
                    None if keys is None else (keys,))
        for r in cur.fetchall():
            c = clients.get(r["client_key"])
            if c is not None:
                c.history.append(Visit(appt_id=r["appt_id"], client_key=r["client_key"],
                                       appt_type_id=r["appt_type_id"], type_name=r["type_name"], family=r["family"],
                                       starts_at=r["starts_at"], booked_at=r["booked_at"], price=r["price"],
                                       status=r["status"]))
    return clients


def visits_synced_at(conn: Any) -> datetime | None:
    with conn.cursor() as cur:
        cur.execute("SELECT max(finished_at) AS at FROM growth.runs WHERE job = 'sync_visits' AND ok")
        r = cur.fetchone()
    return (r or {}).get("at")


def contact_for(c: Client, settings: Any, synced_at: datetime | None) -> Contact:
    phone = identity.normalize_phone(c.phone_e164) if c.phone_e164 else None
    return Contact(
        key=c.client_key, phone_e164=c.phone_e164,
        phone_sms_capable=identity.sms_capable(phone, settings.ALLOW_INTL_SMS),
        email=identity.normalize_email(c.email), sms_state=c.sms_state, email_state=c.email_state,
        excluded=c.excluded, excluded_reason=c.excluded_reason, flow_status=c.flow_status,
        ghl_contact_id=c.ghl_contact_id, shopify_sms_consent=c.shopify_sms_consent,
        shopify_email_consent=c.shopify_email_consent, consent_checked_at=c.consent_checked_at,
        last_visit_at=c.last_visit_at, last_no_show_at=c.last_no_show_at, last_canceled_at=c.last_canceled_at,
        next_booking_at=c.next_booking_at, visits_synced_at=synced_at)


def history_from_rows(rows: list[dict[str, Any]], client: Client | None, now: datetime) -> CycleHistory:
    h = CycleHistory()
    last_booked: datetime | None = None
    for r in rows:
        st = r["status"]
        if st == "active":
            h.has_active = True
        if st in ("booked", "no_response", "stopped") and r.get("ended_at"):
            if h.last_ended_at is None or r["ended_at"] > h.last_ended_at:
                h.last_ended_at, h.last_end_status = r["ended_at"], st
        if st == "discarded" and r.get("ended_at"):
            h.last_discarded_at = max(filter(None, [h.last_discarded_at, r["ended_at"]]))
        if st == "booked":
            b = r.get("booked_at") or r.get("ended_at")
            if b:
                last_booked = max(filter(None, [last_booked, b]))
        if st != "discarded":
            if r["cycle_type"] == "winback":
                h.last_winback_at = max(filter(None, [h.last_winback_at, r["started_at"]]))
            if r["cycle_type"] == "featured":
                t = r.get("first_sent_at") or r["started_at"]
                h.last_featured_at = max(filter(None, [h.last_featured_at, t]))
    floor = now - timedelta(days=180)
    resets = [x for x in (floor, last_booked, client.last_visit_at if client else None) if x]
    since = max(resets)
    unbooked = [r for r in rows if r["status"] == "no_response" and r["started_at"] > since]
    h.unbooked_180d = len(unbooked)
    h.last_no_response_end = max((r.get("ended_at") for r in unbooked if r.get("ended_at")), default=None)
    return h


def load_histories(conn: Any, mode: str, clients: dict[str, Client], now: datetime) -> dict[str, CycleHistory]:
    with conn.cursor() as cur:
        cur.execute("""SELECT client_key, status, cycle_type, started_at, ended_at, first_sent_at, booked_at
                       FROM growth.cycles WHERE mode = %s""", (mode,))
        rows = cur.fetchall()
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(r["client_key"], []).append(r)
    return {k: history_from_rows(by.get(k, []), c, now) for k, c in clients.items()}


def load_focus(conn: Any, week: date) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM growth.weekly_focus WHERE week_start = %s", (week,))
        return cur.fetchone()


def save_client_side_effects(conn: Any, client_key: str, *, ghl_contact: dict[str, Any] | None,
                             consent: dict[str, Any] | None) -> None:
    with conn.cursor() as cur:
        if ghl_contact and ghl_contact.get("id"):
            cur.execute("UPDATE growth.clients SET ghl_contact_id = %s, updated_at = now() "
                        "WHERE client_key = %s AND ghl_contact_id IS DISTINCT FROM %s",
                        (ghl_contact["id"], client_key, ghl_contact["id"]))
        if consent:
            cur.execute("""UPDATE growth.clients SET shopify_sms_consent = %s, shopify_email_consent = %s,
                             consent_checked_at = %s, updated_at = now() WHERE client_key = %s""",
                        (consent.get("sms"), consent.get("email"), consent.get("checked_at"), client_key))


def mark_opted_out(conn: Any, client_key: str, channel: str, reason: str) -> bool:
    """Permanent opt-out for this flow. Returns True if it changed."""
    col = "sms_state" if channel == "sms" else "email_state"
    with conn.cursor() as cur:
        cur.execute(f"""UPDATE growth.clients SET {col} = 'opted_out', {col}_reason = %s, updated_at = now()
                        WHERE client_key = %s AND {col} <> 'opted_out'""", (reason[:200], client_key))
        changed = cur.rowcount == 1
        cur.execute("""UPDATE growth.clients SET flow_status = 'opted_out', updated_at = now()
                       WHERE client_key = %s AND flow_status <> 'paused'
                         AND sms_state IN ('opted_out', 'no_phone') AND email_state IN ('opted_out', 'no_email')
                         AND (sms_state = 'opted_out' OR email_state = 'opted_out')""", (client_key,))
    return changed


def jsonb(v: Any) -> Jsonb:
    return Jsonb(v)

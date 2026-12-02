"""Acuity appointments -> growth.salon_visits -> growth.clients.

Pure part: ``visit_from_appointment``, ``assign_client_keys``, ``build_clients``.
DB part: ``sync_visits`` upserts visits, then rebuilds every client in ONE transaction with an upsert that keeps
the flow-state columns (flow_status, rest_until, dormant_until, last_message_at, last_featured_at, consent,
ghl_contact_id) and never downgrades an opt-out.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from ...core import identity
from .catalog import Rules
from .models import Client, Visit

LA = ZoneInfo("America/Los_Angeles")
FIRST_RUN_BACK_DAYS = 400
INCREMENTAL_BACK_DAYS = 7
FORWARD_DAYS = 180


def parse_acuity_dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.strptime(str(v), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        try:
            dt = datetime.fromisoformat(str(v))
            return dt if dt.tzinfo else dt.replace(tzinfo=LA)
        except ValueError:
            return None


def _dec(v: Any) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def label_names(appt: dict[str, Any]) -> list[str]:
    return [str(l.get("name") or "").strip() for l in (appt.get("labels") or []) if isinstance(l, dict)]


def visit_status(appt: dict[str, Any], starts_at: datetime, now: datetime) -> str:
    if appt.get("canceled"):
        return "canceled"
    if appt.get("noShow") or any(n.lower() == "no show" for n in label_names(appt)):
        return "no_show"
    if starts_at > now:
        return "upcoming"
    return "completed"  # a "Cancelled" LABEL on a non-cancelled appointment is ignored (03)


def visit_from_appointment(appt: dict[str, Any], rules: Rules, now: datetime,
                           prev_canceled_at: datetime | None = None) -> Visit | None:
    starts = parse_acuity_dt(appt.get("datetime"))
    if starts is None:
        return None
    phone = identity.normalize_phone(appt.get("phone"))
    email = identity.normalize_email(appt.get("email"))
    tid = appt.get("appointmentTypeID")
    tid = int(tid) if tid not in (None, "") else None
    type_name = " ".join(str(appt.get("type") or "").split()) or None
    status = visit_status(appt, starts, now)
    canceled_at = None
    if status == "canceled":
        # Acuity gives no cancellation time: the latest it can have happened is min(start, first seen).
        canceled_at = prev_canceled_at or min(starts, now)
    price = _dec(appt.get("priceSold")) if appt.get("priceSold") not in (None, "") else _dec(appt.get("price"))
    return Visit(
        appt_id=int(appt["id"]), client_key=identity.client_key_for(phone, email), appt_type_id=tid,
        type_name=type_name, family=rules.family_of(tid, type_name), starts_at=starts,
        booked_at=parse_acuity_dt(appt.get("datetimeCreated")), price=price, status=status,
        labels=label_names(appt), first_name=identity.clean_first_name(appt.get("firstName")),
        phone_e164=phone.e164 if phone else None, phone_is_us=bool(phone and phone.is_us), email=email,
        canceled_at=canceled_at)


def assign_client_keys(visits: list[Visit]) -> None:
    """Set client_key on every visit (in place); email-only visits join the phone client with the same email."""
    ordered = sorted(visits, key=lambda v: (v.starts_at, v.appt_id))
    recs = [(identity.Phone(v.phone_e164, v.phone_is_us) if v.phone_e164 else None, v.email) for v in ordered]
    for v, k in zip(ordered, identity.assign_keys(recs)):
        v.client_key = k


def _resolve_take_down(last: Visit, completed: list[Visit], rules: Rules) -> Visit:
    """A take-down with an install of the matching family within 3 days either side -> use the install."""
    if last.family != "take_down":
        return last
    td = rules.families.get("take_down")
    install_type = td.next_install.get(last.appt_type_id or -1) if td else None
    install_family = rules.family_of(install_type) if install_type else None
    if not install_family:
        return last
    for v in completed:
        if v.family == install_family and abs((v.starts_at - last.starts_at).total_seconds()) <= 3 * 86400:
            return v
    return last


def build_clients(visits: Iterable[Visit], rules: Rules, *, now: datetime, exclude_contacts: Iterable[str] = (),
                  exclude_domains: Iterable[str] = ()) -> dict[str, Client]:
    by_key: dict[str, list[Visit]] = {}
    for v in visits:
        if v.client_key:
            by_key.setdefault(v.client_key, []).append(v)
    excl = {x.strip().lower() for x in exclude_contacts if x.strip()}
    domains = {d.strip().lower().lstrip("@") for d in exclude_domains if d.strip()}
    year_ago = now - timedelta(days=365)
    out: dict[str, Client] = {}
    for key, vs in by_key.items():
        vs.sort(key=lambda v: (v.starts_at, v.appt_id), reverse=True)  # newest first
        completed = [v for v in vs if v.status == "completed"]
        c = Client(client_key=key)
        c.history = completed
        c.first_name = next((v.first_name for v in vs if v.first_name), None)
        c.phone_e164 = key if key.startswith("+") else None
        c.phone_is_us = bool(c.phone_e164 and c.phone_e164.startswith("+1") and len(c.phone_e164) == 12)
        c.email = next((v.email for v in vs if v.email), None)
        if completed:
            c.first_visit_at = completed[-1].starts_at
            last = _resolve_take_down(completed[0], completed, rules)
            c.last_visit_at = completed[0].starts_at
            c.last_visit_appt_id = completed[0].appt_id
            c.last_type_id = last.appt_type_id
            c.last_type_name = last.type_name
            c.last_family = last.family
        recent = [v for v in completed if v.starts_at > year_ago]
        c.visits_12m = len(recent)
        c.spend_12m = sum((v.price or Decimal(0) for v in recent), Decimal(0))
        c.families_12m = sorted({v.family for v in recent if v.family})
        c.types_12m = sorted({v.appt_type_id for v in recent if v.appt_type_id})
        upcoming = [v.starts_at for v in vs if v.status == "upcoming" and v.starts_at > now]
        c.next_booking_at = min(upcoming) if upcoming else None
        canc = [v.canceled_at or v.starts_at for v in vs if v.status == "canceled"]
        c.last_canceled_at = max(canc) if canc else None
        ns = [v.starts_at for v in vs if v.status == "no_show"]
        c.last_no_show_at = max(ns) if ns else None
        reasons = []
        emails = {v.email for v in vs if v.email}
        if any(e.split("@")[-1] in domains for e in emails):
            reasons.append("staff email")
        if any(l.strip().upper() == "MODEL" for v in vs for l in v.labels):
            reasons.append("model")
        if (c.phone_e164 and c.phone_e164.lower() in excl) or (emails & excl):
            reasons.append("excluded contact")
        c.excluded = bool(reasons)
        c.excluded_reason = ", ".join(reasons) or None
        out[key] = c
    return out


# ------------------------------------------------------------------------------------------------- DB

VISIT_UPSERT = """
INSERT INTO growth.salon_visits (appt_id, client_key, appt_type_id, type_name, family, starts_at, booked_at, price,
                                 status, labels, first_name, phone_e164, email, canceled_at, synced_at)
VALUES (%(appt_id)s, %(client_key)s, %(appt_type_id)s, %(type_name)s, %(family)s, %(starts_at)s, %(booked_at)s,
        %(price)s, %(status)s, %(labels)s, %(first_name)s, %(phone_e164)s, %(email)s, %(canceled_at)s, now())
ON CONFLICT (appt_id) DO UPDATE SET client_key = EXCLUDED.client_key, appt_type_id = EXCLUDED.appt_type_id,
  type_name = EXCLUDED.type_name, family = EXCLUDED.family, starts_at = EXCLUDED.starts_at,
  booked_at = EXCLUDED.booked_at, price = EXCLUDED.price, status = EXCLUDED.status, labels = EXCLUDED.labels,
  first_name = EXCLUDED.first_name, phone_e164 = EXCLUDED.phone_e164, email = EXCLUDED.email,
  canceled_at = coalesce(growth.salon_visits.canceled_at, EXCLUDED.canceled_at), synced_at = now()
"""

CLIENT_UPSERT = """
INSERT INTO growth.clients AS c (client_key, first_name, phone_e164, email, first_visit_at, last_visit_at,
  last_visit_appt_id, last_type_id, last_type_name, last_family, visits_12m, spend_12m, families_12m, types_12m,
  next_booking_at, last_canceled_at, last_no_show_at, excluded, excluded_reason, sms_state, sms_state_reason,
  email_state, email_state_reason, updated_at)
VALUES (%(client_key)s, %(first_name)s, %(phone_e164)s, %(email)s, %(first_visit_at)s, %(last_visit_at)s,
  %(last_visit_appt_id)s, %(last_type_id)s, %(last_type_name)s, %(last_family)s, %(visits_12m)s, %(spend_12m)s,
  %(families_12m)s, %(types_12m)s, %(next_booking_at)s, %(last_canceled_at)s, %(last_no_show_at)s, %(excluded)s,
  %(excluded_reason)s,
  CASE WHEN %(sms_capable)s THEN 'unknown' ELSE 'no_phone' END,
  CASE WHEN %(sms_capable)s THEN NULL ELSE %(sms_reason)s END,
  CASE WHEN %(email)s::text IS NOT NULL THEN 'unknown' ELSE 'no_email' END,
  CASE WHEN %(email)s::text IS NOT NULL THEN NULL ELSE 'no valid email' END, now())
ON CONFLICT (client_key) DO UPDATE SET
  first_name = EXCLUDED.first_name, phone_e164 = EXCLUDED.phone_e164, email = EXCLUDED.email,
  first_visit_at = EXCLUDED.first_visit_at, last_visit_at = EXCLUDED.last_visit_at,
  last_visit_appt_id = EXCLUDED.last_visit_appt_id, last_type_id = EXCLUDED.last_type_id,
  last_type_name = EXCLUDED.last_type_name, last_family = EXCLUDED.last_family, visits_12m = EXCLUDED.visits_12m,
  spend_12m = EXCLUDED.spend_12m, families_12m = EXCLUDED.families_12m, types_12m = EXCLUDED.types_12m,
  next_booking_at = EXCLUDED.next_booking_at, last_canceled_at = EXCLUDED.last_canceled_at,
  last_no_show_at = EXCLUDED.last_no_show_at, excluded = EXCLUDED.excluded, excluded_reason = EXCLUDED.excluded_reason,
  sms_state = CASE WHEN c.sms_state = 'opted_out' THEN 'opted_out'
                   WHEN NOT %(sms_capable)s THEN 'no_phone'
                   WHEN c.sms_state = 'no_phone' THEN 'unknown' ELSE c.sms_state END,
  sms_state_reason = CASE WHEN c.sms_state = 'opted_out' THEN c.sms_state_reason
                          WHEN NOT %(sms_capable)s THEN %(sms_reason)s
                          WHEN c.sms_state = 'no_phone' THEN NULL ELSE c.sms_state_reason END,
  email_state = CASE WHEN c.email_state = 'opted_out' THEN 'opted_out'
                     WHEN %(email)s::text IS NULL THEN 'no_email'
                     WHEN c.email_state = 'no_email' THEN 'unknown' ELSE c.email_state END,
  email_state_reason = CASE WHEN c.email_state = 'opted_out' THEN c.email_state_reason
                            WHEN %(email)s::text IS NULL THEN 'no valid email'
                            WHEN c.email_state = 'no_email' THEN NULL ELSE c.email_state_reason END,
  updated_at = now()
"""


def visit_params(v: Visit) -> dict[str, Any]:
    d = dict(v.__dict__)
    d.pop("phone_is_us", None)
    return d


def sync_range(now: datetime, first_run: bool, full: bool) -> tuple[date, date]:
    today = now.astimezone(LA).date()
    back = FIRST_RUN_BACK_DAYS if (first_run or full) else INCREMENTAL_BACK_DAYS
    return today - timedelta(days=back), today + timedelta(days=FORWARD_DAYS)


def sync_visits(conn: Any, acuity: Any, rules: Rules, settings: Any, *, now: datetime,
                full: bool = False) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM growth.salon_visits")
        first_run = (cur.fetchone() or {"n": 0})["n"] == 0
    lo, hi = sync_range(now, first_run, full)
    appts = acuity.appointments(lo, hi)   # raises on API failure: the job fails, nothing is half-written
    with conn.cursor() as cur:
        cur.execute("SELECT appt_id, canceled_at FROM growth.salon_visits WHERE canceled_at IS NOT NULL")
        prev_canc = {int(r["appt_id"]): r["canceled_at"] for r in cur.fetchall()}
    parsed = [visit_from_appointment(a, rules, now, prev_canc.get(int(a["id"]))) for a in appts]
    # an appointment with neither a usable phone nor an email can't be contacted and has no client key
    new_visits = [v for v in parsed if v is not None and v.client_key]
    no_identity = sum(1 for v in parsed if v is not None and not v.client_key)
    with conn.transaction():
        with conn.cursor() as cur:
            for v in new_visits:
                cur.execute(VISIT_UPSERT, visit_params(v))
        counts = rebuild_clients(conn, rules, settings, now=now)
    counts.update({"appointments": len(appts), "no_identity": no_identity, "first_run": int(first_run),
                   "full": int(full or first_run)})
    return counts


def load_visits(conn: Any) -> list[Visit]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM growth.salon_visits")
        rows = cur.fetchall()
    out = []
    for r in rows:
        out.append(Visit(appt_id=int(r["appt_id"]), client_key=r["client_key"], appt_type_id=r["appt_type_id"],
                         type_name=r["type_name"], family=r["family"], starts_at=r["starts_at"],
                         booked_at=r["booked_at"], price=r["price"], status=r["status"], labels=list(r["labels"] or []),
                         first_name=r.get("first_name"), phone_e164=r.get("phone_e164"),
                         phone_is_us=bool((r.get("phone_e164") or "").startswith("+1")
                                          and len(r.get("phone_e164") or "") == 12),
                         email=r.get("email"), canceled_at=r.get("canceled_at")))
    return out


def rebuild_clients(conn: Any, rules: Rules, settings: Any, *, now: datetime) -> dict[str, int]:
    """Recompute status of time-dependent visits, client keys and every client row. Caller holds a transaction."""
    visits = load_visits(conn)
    old_keys = {v.appt_id: v.client_key for v in visits}
    old_status = {v.appt_id: v.status for v in visits}
    for v in visits:  # an 'upcoming' visit whose time has passed is now completed
        if v.status == "upcoming" and v.starts_at <= now:
            v.status = "completed"
    assign_client_keys(visits)
    clients = build_clients(visits, rules, now=now, exclude_contacts=settings.EXCLUDE_CONTACTS,
                            exclude_domains=settings.EXCLUDE_EMAIL_DOMAINS)
    with conn.cursor() as cur:
        for v in visits:
            if old_keys[v.appt_id] != v.client_key or old_status[v.appt_id] != v.status:
                cur.execute("UPDATE growth.salon_visits SET client_key = %s, status = %s WHERE appt_id = %s "
                            "AND (client_key IS DISTINCT FROM %s OR status IS DISTINCT FROM %s)",
                            (v.client_key, v.status, v.appt_id, v.client_key, v.status))
        for c in clients.values():
            capable = bool(c.phone_e164) and (c.phone_is_us or settings.ALLOW_INTL_SMS)
            reason = "no usable phone" if not c.phone_e164 else "international number (ALLOW_INTL_SMS=no)"
            p = {k: getattr(c, k) for k in Client.__dataclass_fields__ if k != "history"}
            p.update({"sms_capable": capable, "sms_reason": reason})
            cur.execute(CLIENT_UPSERT, p)
        # clients whose key disappeared (merged into a phone client) are excluded, never deleted (FKs)
        cur.execute("""UPDATE growth.clients SET excluded = true, excluded_reason = 'merged into another client',
                         updated_at = now()
                       WHERE NOT (client_key = ANY(%s)) AND NOT excluded""", (list(clients.keys()),))
        merged = cur.rowcount
    return {"visits": len(visits), "clients": len(clients), "merged": merged}

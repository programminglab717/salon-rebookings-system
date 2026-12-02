"""Contact policy (05-contact-policy.md). Shared by every flow.

- ``evaluate(PolicyInput) -> Decision`` is pure: no I/O, every rule unit-tested.
- ``load_policy_input(...)`` gathers the input from our DB and the APIs. A source that can't be read is
  recorded in ``read_failures`` and the client is postponed (P14), never treated as "no history".

Rules are evaluated in order; the first that applies wins.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

LA = ZoneInfo("America/Los_Angeles")

Action = Literal["send", "postpone", "skip", "stop_cycle", "opt_out"]

DND_ON = ("active", "permanent")
IGNORED_GHL_TYPES = ("ACTIVITY", "NO_SHOW", "CALL")


@dataclass
class Decision:
    action: Action
    sms_ok: bool
    email_ok: bool
    postpone_until: datetime | None
    reason: str
    rule: str
    checks: dict[str, Any] = field(default_factory=dict)
    opted_out_channels: tuple[str, ...] = ()   # opt-outs detected while deciding (to persist)

    @property
    def channels(self) -> list[str]:
        return [c for c, ok in (("sms", self.sms_ok), ("email", self.email_ok)) if ok]

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["postpone_until"] = self.postpone_until.isoformat() if self.postpone_until else None
        d["opted_out_channels"] = list(self.opted_out_channels)
        d["checks"] = _jsonable(self.checks)
        return d


def _jsonable(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


@dataclass
class PolicyInput:
    """Everything the rules need, already read. ``None`` on a read value means "not read"."""

    now: datetime
    touch: int = 1                              # 1 or 2
    flow_key: str = "rebook"

    # the client (growth.clients or the flow's equivalent)
    excluded: bool = False
    excluded_reason: str | None = None
    flow_status: str = "eligible"
    phone_e164: str | None = None
    phone_sms_capable: bool = False             # US E.164, or international with ALLOW_INTL_SMS
    email: str | None = None                    # syntactically valid, lower-case, or None
    sms_state: str = "unknown"                  # ok | opted_out | no_phone | unknown
    email_state: str = "unknown"
    last_visit_at: datetime | None = None       # last COMPLETED visit
    last_no_show_at: datetime | None = None
    last_canceled_at: datetime | None = None

    # P3 future booking (live at send time). None = not read.
    has_future_booking: bool | None = False
    next_booking_at: datetime | None = None

    # P4 maintenance flow
    maint_active: bool = False
    maint_last_sent_at: datetime | None = None

    # P9-P13 our DB + GHL
    open_issue: int = 0
    ig_active: int = 0
    ours_24h_ledger: int = 0
    ghl_outbound_24h: int = 0
    other_flow_last_at: datetime | None = None   # ledger rows not 'rebook:' + maintenance sends
    ghl_sms_7d: int = 0
    ledger_sms_7d: int = 0                      # ledger SMS not maint:/rebook:
    ig_email_recent: int = 0
    email_unsubscribed: bool = False
    suppressed_sms: bool = False
    suppressed_email: bool = False
    replied_after_touch1: bool | None = False   # F5 (touch 2 only). None = not read

    # GHL contact
    ghl_sms_dnd: bool = False
    ghl_email_dnd: bool = False

    # Shopify consent
    shopify_sms_state: str | None = None        # SUBSCRIBED | NOT_SUBSCRIBED | UNSUBSCRIBED | ... | None (not found)
    shopify_email_state: str | None = None
    consent_checked_at: datetime | None = None
    shopify_read_ok: bool = True

    # channels / settings
    email_enabled: bool = True                  # EMAIL_ENABLED and campaign configured
    planned_channels: tuple[str, ...] = ("sms", "email")

    # P15 (send time only)
    check_window: bool = False
    in_window: bool = True
    next_window_at: datetime | None = None
    daily_cap_reached: bool = False

    read_failures: tuple[str, ...] = ()

    # settings values used by the rules
    winback_max_days: int = 365
    no_show_quiet_days: int = 90
    recent_cancel_days: int = 7
    other_flow_gap_days: int = 3
    sms_max_per_7_days: int = 2
    consent_max_age_days: int = 14
    maint_quiet_days: int = 30


def _days_between(a: datetime, b: datetime) -> int:
    """Whole LA calendar days from a to b."""
    return (b.astimezone(LA).date() - a.astimezone(LA).date()).days


def la_date_text(dt: datetime) -> str:
    d = dt.astimezone(LA)
    return f"{d:%a} {d:%b} {d.day}"


def channel_status(p: PolicyInput) -> tuple[bool, bool, dict[str, str]]:
    """Section C: which channels are allowed (ignoring A/B). Returns sms_ok, email_ok, why-not per channel."""
    why: dict[str, str] = {}
    sms_ok = True
    if not p.phone_e164 or not p.phone_sms_capable:
        sms_ok, why["sms"] = False, "no usable phone"
    elif p.sms_state == "opted_out":
        sms_ok, why["sms"] = False, "opted out of SMS"
    elif p.suppressed_sms:
        sms_ok, why["sms"] = False, "on the do-not-contact list (SMS)"
    elif p.ghl_sms_dnd:
        sms_ok, why["sms"] = False, "SMS do-not-disturb in GoHighLevel"
    elif (p.shopify_sms_state or "").upper() == "UNSUBSCRIBED":
        sms_ok, why["sms"] = False, "unsubscribed from SMS in Shopify"

    email_ok = True
    if not p.email_enabled:
        email_ok, why["email"] = False, "email is turned off"
    elif not p.email:
        email_ok, why["email"] = False, "no valid email"
    elif p.email_state == "opted_out":
        email_ok, why["email"] = False, "opted out of email"
    elif p.suppressed_email:
        email_ok, why["email"] = False, "on the do-not-contact list (email)"
    elif (p.shopify_email_state or "").upper() == "UNSUBSCRIBED":
        email_ok, why["email"] = False, "unsubscribed from email in Shopify"
    elif p.ghl_email_dnd:
        email_ok, why["email"] = False, "email do-not-disturb in GoHighLevel"
    elif p.email_unsubscribed:
        email_ok, why["email"] = False, "unsubscribed via an email reply"
    elif p.ig_email_recent > 0:
        email_ok, why["email"] = False, "had an Instagram follow-up email in the last 3 days"
    return sms_ok, email_ok, why


def detected_opt_outs(p: PolicyInput) -> tuple[str, ...]:
    """Opt-outs to persist permanently (05 'Opt-outs'): GHL DND or Shopify UNSUBSCRIBED (and reply unsubscribes)."""
    out = []
    if p.phone_e164 and p.sms_state != "opted_out" and (
        p.ghl_sms_dnd or (p.shopify_sms_state or "").upper() == "UNSUBSCRIBED"
    ):
        out.append("sms")
    if p.email and p.email_state != "opted_out" and (
        p.ghl_email_dnd or (p.shopify_email_state or "").upper() == "UNSUBSCRIBED" or p.email_unsubscribed
    ):
        out.append("email")
    return tuple(out)


def evaluate(p: PolicyInput) -> Decision:
    now = p.now
    sms_ok, email_ok, why_not = channel_status(p)
    if p.touch == 2:
        # touch 2 = SMS if allowed, else email
        if sms_ok:
            email_ok = False
    # Only the channels the message was planned/drafted for can be used.
    sms_ok = sms_ok and "sms" in p.planned_channels
    email_ok = email_ok and "email" in p.planned_channels

    checks: dict[str, Any] = {
        "touch": p.touch,
        "flow_status": p.flow_status,
        "has_future_booking": p.has_future_booking,
        "maint_active": p.maint_active,
        "maint_last_sent_at": p.maint_last_sent_at,
        "open_issue": p.open_issue,
        "ig_active": p.ig_active,
        "ours_24h_ledger": p.ours_24h_ledger,
        "ghl_outbound_24h": p.ghl_outbound_24h,
        "other_flow_last_at": p.other_flow_last_at,
        "ghl_sms_7d": p.ghl_sms_7d,
        "ledger_sms_7d": p.ledger_sms_7d,
        "ig_email_recent": p.ig_email_recent,
        "email_unsubscribed": p.email_unsubscribed,
        "suppressed_sms": p.suppressed_sms,
        "suppressed_email": p.suppressed_email,
        "ghl_sms_dnd": p.ghl_sms_dnd,
        "ghl_email_dnd": p.ghl_email_dnd,
        "shopify_sms_state": p.shopify_sms_state,
        "shopify_email_state": p.shopify_email_state,
        "consent_checked_at": p.consent_checked_at,
        "replied_after_touch1": p.replied_after_touch1,
        "read_failures": list(p.read_failures),
        "channels_ok": {"sms": sms_ok, "email": email_ok},
        "channels_why_not": why_not,
    }
    opted = detected_opt_outs(p)

    def d(action: Action, rule: str, reason: str, until: datetime | None = None,
          s: bool = False, e: bool = False) -> Decision:
        return Decision(action, s, e, until, reason, rule, checks, opted)

    # ---------- A. never contact ----------
    if p.excluded:
        return d("skip", "P1", f"Never contacted: staff / test / model ({p.excluded_reason or 'excluded'})")
    if p.flow_status == "paused":
        return d("skip", "P2", "Paused on the dashboard")
    if p.has_future_booking:
        when = f" on {la_date_text(p.next_booking_at)}" if p.next_booking_at else ""
        return d("stop_cycle", "P3", f"Has a booking{when}")
    if p.touch == 2 and p.replied_after_touch1:
        return d("skip", "F5", "Client replied to the first message; the team handles it in GoHighLevel")
    maint_recent = p.maint_last_sent_at is not None and p.maint_last_sent_at > now - timedelta(days=p.maint_quiet_days)
    if p.maint_active or maint_recent:
        return d("skip", "P4", "In wig maintenance reminders")
    if not sms_ok and not email_ok:
        if opted or p.sms_state == "opted_out" or p.email_state == "opted_out":
            return d("opt_out", "P5", "No channel left: opted out" + _why_suffix(why_not))
        return d("skip", "P5", "No usable channel" + _why_suffix(why_not))
    if p.last_no_show_at and _days_between(p.last_no_show_at, now) <= p.no_show_quiet_days and (
        p.last_visit_at is None or p.last_visit_at < p.last_no_show_at
    ):
        return d("skip", "P6", f"Last appointment was a no-show in the last {p.no_show_quiet_days} days")
    if p.last_visit_at is None or _days_between(p.last_visit_at, now) > p.winback_max_days:
        return d("skip", "P7", f"No completed visit in the last {p.winback_max_days} days")

    # ---------- B. not now ----------
    if p.last_canceled_at and p.last_canceled_at > now - timedelta(days=p.recent_cancel_days):
        until = p.last_canceled_at + timedelta(days=p.recent_cancel_days)
        return d("postpone", "P8", f"Cancelled an appointment in the last {p.recent_cancel_days} days", until)
    if p.open_issue > 0:
        return d("postpone", "P9", "Open conversation with the team (handover or email thread)", now + timedelta(days=3))
    if p.ig_active > 0:
        return d("postpone", "P10", "Instagram follow-up in progress", now + timedelta(days=2))
    if p.ours_24h_ledger > 0 or p.ghl_outbound_24h > 0:
        return d("postpone", "P11", "Got a message from us in the last 24 hours", now + timedelta(days=1))
    if p.other_flow_last_at and p.other_flow_last_at > now - timedelta(days=p.other_flow_gap_days):
        until = p.other_flow_last_at + timedelta(days=p.other_flow_gap_days)
        ago = _days_between(p.other_flow_last_at, now)
        return d("postpone", "P12",
                 f"Had a message from another flow {ago} day{'s' if ago != 1 else ''} ago", until)
    sms_7d = p.ghl_sms_7d + p.ledger_sms_7d
    if sms_ok and sms_7d >= p.sms_max_per_7_days:
        return d("postpone", "P13", f"Already got {sms_7d} texts in the last 7 days", now + timedelta(days=1))
    consent_stale = p.consent_checked_at is None or p.consent_checked_at < now - timedelta(days=p.consent_max_age_days)
    if p.read_failures or (consent_stale and not p.shopify_read_ok):
        src = ", ".join(p.read_failures) or "Shopify"
        return d("postpone", "P14", f"Could not read {src}; trying again tomorrow", now + timedelta(days=1))
    if p.check_window and (not p.in_window or p.daily_cap_reached):
        reason = "Daily limit reached" if p.daily_cap_reached else "Outside the send window"
        return d("postpone", "P15", reason, p.next_window_at)

    chans = " + ".join(c.upper() if c == "sms" else c for c in ("sms", "email")
                       if (c == "sms" and sms_ok) or (c == "email" and email_ok))
    return d("send", "OK", f"Allowed: {chans}", None, sms_ok, email_ok)


def _why_suffix(why: dict[str, str]) -> str:
    if not why:
        return ""
    return " (" + "; ".join(f"{k.upper() if k == 'sms' else k}: {v}" for k, v in why.items()) + ")"


# =====================================================================================================
# Loader: gathers PolicyInput from our DB and the APIs.
# =====================================================================================================

POLICY_SQL = """
SELECT
  (SELECT count(*) FROM public.ig_followup_sends s WHERE s.channel = 'sms'
      AND s.contact_id NOT LIKE 'maint:%%' AND s.contact_id NOT LIKE 'rebook:%%'
      AND s.sent_at > %(now)s::timestamptz - interval '7 days'
      AND s.address = %(phone_sha)s)::int AS ledger_sms_7d,
  (SELECT count(*) FROM public.ig_followup_sends s WHERE s.sent_at > %(now)s::timestamptz - interval '24 hours'
      AND (s.address = %(phone_sha)s
           OR (%(email)s::text IS NOT NULL AND s.address = lower(%(email)s::text))
           OR (%(ghl)s::text IS NOT NULL AND s.contact_id = %(ghl)s::text)))::int AS ours_24h,
  (SELECT max(s.sent_at) FROM public.ig_followup_sends s WHERE s.contact_id NOT LIKE 'rebook:%%'
      AND (s.address = %(phone_sha)s
           OR (%(email)s::text IS NOT NULL AND s.address = lower(%(email)s::text)))) AS other_flow_last,
  (SELECT max(m.created_at) FROM public.maint_sends m WHERE m.outcome = 'sent'
      AND %(phone)s::text IS NOT NULL AND m.client_key = %(phone)s::text) AS maint_last_sent,
  (SELECT count(*) FROM public.maint_sends m WHERE m.outcome = 'sent' AND %(phone)s::text IS NOT NULL
      AND m.client_key = %(phone)s::text AND m.created_at > %(now)s::timestamptz - interval '24 hours')::int AS maint_24h,
  (SELECT count(*) FROM public.ig_followup_sends s WHERE s.channel = 'email' AND %(email)s::text IS NOT NULL
      AND s.address = lower(%(email)s::text)
      AND s.sent_at > %(now)s::timestamptz - make_interval(days => %(ig_days)s::int))::int AS ig_email_recent,
  (SELECT count(*) FROM public.ig_followup_state st WHERE %(ghl)s::text IS NOT NULL AND st.contact_id = %(ghl)s::text
      AND (st.followup_sent_at > %(now)s::timestamptz - make_interval(days => %(ig_days)s::int)
           OR (st.status IN ('scheduled', 'sent')
               AND st.next_followup_at BETWEEN %(now)s::timestamptz AND %(now)s::timestamptz + make_interval(days => %(ig_days)s::int))
           OR st.status IN ('pending', 'processing')))::int AS ig_active,
  (SELECT count(*) FROM ops.events e WHERE e.code = 'handover' AND e.needs_action AND e.resolved_at IS NULL
      AND e.occurred_at > %(now)s::timestamptz - make_interval(days => %(issue_days)s::int)
      AND ((%(ghl)s::text IS NOT NULL AND e.subject_id = %(ghl)s::text)
           OR (%(email)s::text IS NOT NULL
               AND lower(coalesce(e.data->>'email', e.data->>'from_email', '')) = lower(%(email)s::text))))::int
  + (SELECT count(*) FROM public.email_reply_state r WHERE %(email)s::text IS NOT NULL
      AND lower(r.lead_email) = lower(%(email)s::text)
      AND r.status IN ('handover', 'pending', 'processing', 'drafted')
      AND r.updated_at > %(now)s::timestamptz - make_interval(days => %(issue_days)s::int))::int AS open_issue,
  (SELECT count(*) FROM public.email_reply_state r WHERE %(email)s::text IS NOT NULL
      AND lower(r.lead_email) = lower(%(email)s::text) AND r.status = 'unsubscribed')::int AS email_unsubscribed,
  (SELECT count(*) FROM public.maint_clients mc WHERE mc.status = 'active'
      AND ((%(phone)s::text IS NOT NULL AND (mc.client_key = %(phone)s::text OR mc.phone_e164 = %(phone)s::text))
           OR (%(email)s::text IS NOT NULL AND lower(mc.email) = lower(%(email)s::text))))::int AS maint_active,
  (SELECT count(*) FROM growth.suppressions x WHERE x.channel IN ('sms', 'all')
      AND %(phone)s::text IS NOT NULL AND x.value = %(phone)s::text)::int AS suppressed_sms,
  (SELECT count(*) FROM growth.suppressions x WHERE x.channel IN ('email', 'all')
      AND %(email)s::text IS NOT NULL AND lower(x.value) = lower(%(email)s::text))::int AS suppressed_email,
  (SELECT count(*) FROM growth.suppressions x WHERE x.channel = 'all'
      AND (x.value = %(phone)s::text OR lower(x.value) = lower(%(email)s::text)))::int AS suppressed_all
"""


def phone_sha(phone_e164: str | None) -> str | None:
    if not phone_e164:
        return None
    return hashlib.sha256(phone_e164.encode("utf-8")).hexdigest()


def read_db_counts(conn: Any, phone: str | None, email: str | None, ghl_id: str | None,
                   ig_days: int, issue_days: int, now: datetime | None = None) -> dict[str, Any]:
    """The reference SQL (05). ``now`` = the job's clock (defaults to the database clock)."""
    with conn.cursor() as cur:
        if now is None:
            cur.execute("SELECT now() AS now")
            now = cur.fetchone()["now"]
        cur.execute(POLICY_SQL, {
            "phone": phone, "phone_sha": phone_sha(phone) or "-", "email": email, "ghl": ghl_id,
            "ig_days": ig_days, "issue_days": issue_days, "now": now,
        })
        row = cur.fetchone()
    return dict(row) if row else {}


@dataclass
class GhlSnapshot:
    contact_id: str | None
    sms_dnd: bool
    email_dnd: bool
    outbound_24h: int
    sms_7d: int
    last_outbound_at: datetime | None
    replied_after: bool


def ghl_dnd(contact: dict[str, Any] | None) -> tuple[bool, bool]:
    """(sms_dnd, email_dnd) for a GHL contact (04 'DND check')."""
    if not contact:
        return False, False
    all_dnd = bool(contact.get("dnd"))
    s = contact.get("dndSettings") or {}

    def st(ch: str) -> bool:
        v = (s.get(ch) or {}).get("status")
        return str(v or "").lower() in DND_ON

    return all_dnd or st("SMS"), all_dnd or st("Email")


def _parse_dt(v: Any) -> datetime | None:
    if not v:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e12 else v, tz=timezone.utc)
    s = str(v).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def summarize_ghl_messages(messages: list[dict[str, Any]], now: datetime,
                           replied_since: datetime | None = None) -> dict[str, Any]:
    """Counts from a GHL conversation's messages. Sort order is undocumented, so we sort ourselves."""
    msgs = sorted(messages, key=lambda m: _parse_dt(m.get("dateAdded")) or datetime.min.replace(tzinfo=timezone.utc))
    out_24h = sms_7d = 0
    last_out: datetime | None = None
    replied = False
    for m in msgs:
        at = _parse_dt(m.get("dateAdded"))
        if at is None:
            continue
        mtype = str(m.get("messageType") or m.get("type") or "").upper()
        direction = str(m.get("direction") or "").lower()
        if direction == "outbound":
            if any(x in mtype for x in IGNORED_GHL_TYPES):
                continue
            last_out = at
            if at > now - timedelta(hours=24):
                out_24h += 1
            if "SMS" in mtype and at > now - timedelta(days=7):
                sms_7d += 1
        elif direction == "inbound" and replied_since is not None and at > replied_since:
            replied = True
    return {"outbound_24h": out_24h, "sms_7d": sms_7d, "last_outbound_at": last_out, "replied_after": replied}


@dataclass
class Contact:
    """The flow-independent view of a person the policy needs (built by each flow from its own tables)."""

    key: str
    phone_e164: str | None
    phone_sms_capable: bool
    email: str | None
    sms_state: str = "unknown"
    email_state: str = "unknown"
    excluded: bool = False
    excluded_reason: str | None = None
    flow_status: str = "eligible"
    ghl_contact_id: str | None = None
    shopify_sms_consent: str | None = None
    shopify_email_consent: str | None = None
    consent_checked_at: datetime | None = None
    last_visit_at: datetime | None = None
    last_no_show_at: datetime | None = None
    last_canceled_at: datetime | None = None
    next_booking_at: datetime | None = None      # from the synced visits
    visits_synced_at: datetime | None = None     # when the synced visits were last refreshed


@dataclass
class LoadResult:
    input: PolicyInput
    ghl_contact: dict[str, Any] | None = None
    consent_update: dict[str, Any] | None = None  # {sms, email, checked_at} when Shopify was re-read


def load_policy_input(
    *,
    conn: Any,
    contact: Contact,
    settings: Any,
    now: datetime,
    touch: int,
    acuity: Any | None,
    ghl: Any | None,
    shopify: Any | None,
    planned_channels: tuple[str, ...] = ("sms", "email"),
    touch1_sent_at: datetime | None = None,
    live_booking_check: bool = True,
    window: tuple[bool, datetime | None, bool] | None = None,
    db_counts: Any | None = None,
) -> LoadResult:
    """Read every source the rules need. Never raises for a read error: it is recorded as a read failure."""
    failures: list[str] = []
    s = settings

    # ---- our DB ----
    counts: dict[str, Any] = {}
    reader = db_counts or (lambda phone, email, ghl_id: read_db_counts(conn, phone, email, ghl_id,
                                                                       s.RECENT_IG_DAYS, s.OPEN_ISSUE_DAYS, now))
    try:
        counts = reader(contact.phone_e164, contact.email, contact.ghl_contact_id)
    except Exception:
        failures.append("our database")

    # ---- GoHighLevel ----
    ghl_contact: dict[str, Any] | None = None
    ghl_summary = {"outbound_24h": 0, "sms_7d": 0, "last_outbound_at": None, "replied_after": False}
    sms_dnd = email_dnd = False
    if ghl is None:
        failures.append("GoHighLevel (not configured)")
    elif contact.phone_e164 or contact.email:
        try:
            ghl_contact = ghl.find_contact(phone=contact.phone_e164, email=None if contact.phone_e164 else contact.email)
            if ghl_contact is None and contact.phone_e164 and contact.email:
                ghl_contact = ghl.find_contact(phone=None, email=contact.email)
            if ghl_contact:
                sms_dnd, email_dnd = ghl_dnd(ghl_contact)
                msgs = ghl.recent_messages(ghl_contact["id"])
                ghl_summary = summarize_ghl_messages(msgs, now, touch1_sent_at)
        except Exception:
            failures.append("GoHighLevel")
    ghl_id = (ghl_contact or {}).get("id") or contact.ghl_contact_id
    if ghl_contact and ghl_contact.get("id") and ghl_contact.get("id") != contact.ghl_contact_id and counts:
        # re-read the GHL-id-keyed counts now that we know the id
        try:
            counts = reader(contact.phone_e164, contact.email, ghl_id)
        except Exception:
            failures.append("our database")

    # ---- Acuity: future booking ----
    has_future: bool | None = bool(contact.next_booking_at and contact.next_booking_at > now)
    next_at = contact.next_booking_at if has_future else None
    if live_booking_check and not has_future:
        sync_fresh = contact.visits_synced_at is not None and contact.visits_synced_at > now - timedelta(
            minutes=s.SYNC_FRESH_MINUTES)
        checked_live = False
        if acuity is None:
            failures.append("Acuity (not configured)")
            checked_live = True
        else:
            try:
                found: list[dict[str, Any]] = []
                if contact.email:
                    found += acuity.future_appointments(email=contact.email, today=now.astimezone(LA).date())
                    checked_live = True
                if contact.phone_e164 and s.ACUITY_PHONE_FILTER:
                    found += acuity.future_appointments(phone=contact.phone_e164, today=now.astimezone(LA).date())
                    checked_live = True
                upcoming = [a for a in found if not a.get("canceled") and (_parse_acuity(a.get("datetime")) or now) > now]
                if upcoming:
                    has_future = True
                    next_at = min(_parse_acuity(a.get("datetime")) or now for a in upcoming)
            except Exception:
                failures.append("Acuity")
                checked_live = True  # it was attempted; the failure decides
        if not has_future and not checked_live and not sync_fresh:
            failures.append("Acuity (synced visits are stale)")

    # ---- Shopify consent ----
    max_age_days = 1 if touch == 1 else s.CONSENT_MAX_AGE_DAYS
    consent_sms, consent_email, checked_at = (contact.shopify_sms_consent, contact.shopify_email_consent,
                                              contact.consent_checked_at)
    shopify_ok = True
    consent_update = None
    if checked_at is None or checked_at < now - timedelta(days=max_age_days):
        if shopify is None:
            shopify_ok = False
        else:
            try:
                c = shopify.consent(phone=contact.phone_e164, email=contact.email)
                consent_sms = (c or {}).get("sms")
                consent_email = (c or {}).get("email")
                checked_at = now
                consent_update = {"sms": consent_sms, "email": consent_email, "checked_at": now}
            except Exception:
                shopify_ok = False

    in_window, next_window_at, cap = window or (True, None, False)
    other_last = counts.get("other_flow_last")
    maint_last = counts.get("maint_last_sent")
    other_flow_last_at = max([x for x in (other_last, maint_last) if x is not None], default=None)

    pi = PolicyInput(
        now=now, touch=touch,
        excluded=contact.excluded, excluded_reason=contact.excluded_reason, flow_status=contact.flow_status,
        phone_e164=contact.phone_e164, phone_sms_capable=contact.phone_sms_capable, email=contact.email,
        sms_state=contact.sms_state, email_state=contact.email_state,
        last_visit_at=contact.last_visit_at, last_no_show_at=contact.last_no_show_at,
        last_canceled_at=contact.last_canceled_at,
        has_future_booking=has_future, next_booking_at=next_at,
        maint_active=bool(counts.get("maint_active")), maint_last_sent_at=maint_last,
        open_issue=int(counts.get("open_issue") or 0), ig_active=int(counts.get("ig_active") or 0),
        ours_24h_ledger=int(counts.get("ours_24h") or 0) + int(counts.get("maint_24h") or 0),
        ghl_outbound_24h=int(ghl_summary["outbound_24h"]),
        other_flow_last_at=other_flow_last_at,
        ghl_sms_7d=int(ghl_summary["sms_7d"]), ledger_sms_7d=int(counts.get("ledger_sms_7d") or 0),
        ig_email_recent=int(counts.get("ig_email_recent") or 0),
        email_unsubscribed=bool(counts.get("email_unsubscribed")),
        suppressed_sms=bool(counts.get("suppressed_sms")), suppressed_email=bool(counts.get("suppressed_email")),
        replied_after_touch1=bool(ghl_summary["replied_after"]) if touch == 2 else False,
        ghl_sms_dnd=sms_dnd, ghl_email_dnd=email_dnd,
        shopify_sms_state=consent_sms, shopify_email_state=consent_email, consent_checked_at=checked_at,
        shopify_read_ok=shopify_ok,
        email_enabled=s.email_configured,
        planned_channels=tuple(planned_channels),
        check_window=window is not None, in_window=in_window, next_window_at=next_window_at, daily_cap_reached=cap,
        read_failures=tuple(dict.fromkeys(failures)),
        winback_max_days=s.WINBACK_MAX_DAYS, no_show_quiet_days=s.NO_SHOW_QUIET_DAYS,
        recent_cancel_days=s.RECENT_CANCEL_DAYS, other_flow_gap_days=s.OTHER_FLOW_GAP_DAYS,
        sms_max_per_7_days=s.SMS_MAX_PER_7_DAYS, consent_max_age_days=max_age_days,
        maint_quiet_days=s.MAINT_QUIET_DAYS,
    )
    return LoadResult(input=pi, ghl_contact=ghl_contact, consent_update=consent_update)


def _parse_acuity(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.strptime(str(v), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return _parse_dt(v)

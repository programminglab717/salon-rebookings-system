"""Plan job: end/advance cycles, create due touch-2 rows, pick new cycles (priority + daily cap), build facts,
run the writing graph and save drafts as ready / needs_review / waiting_ai.

The candidate selection (``pick_candidates``) is pure; ``run_plan`` does the I/O.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from ...clients.reachinbox import text_to_html
from ...clients.shopify import code_usable
from ...core import events, window
from ...core.policy import evaluate, load_policy_input
from ...log import get
from . import store, validate as V
from .catalog import Rules, load_catalog
from .facts import OpeningsCache, Offer, build_facts, load_occasions, occasion_for
from .graph import Item, WritingGraph
from .models import CatalogEntry, Client, CycleHistory
from .segment import Focus, featured_relevant, segment, winback_service

log = get("hqgrowth.plan")
FLOW = "rebook"


@dataclass
class Candidate:
    client: Client
    variant: str
    cycle_type: str
    service: CatalogEntry
    is_suggestion: bool
    stage_key: str | None = None
    why: str | None = None
    offer: Offer | None = None
    uses_focus: bool = False
    priority: tuple = ()
    days: int | None = None
    reason: str = ""


@dataclass
class Picked:
    candidates: list[Candidate] = field(default_factory=list)
    blocked: Counter = field(default_factory=Counter)
    unbookable_types: set[int] = field(default_factory=set)


# ------------------------------------------------------------------------------------------- pure
def flow_block(c: Client, h: CycleHistory, now: datetime, s: Any) -> str | None:
    """Flow-level reasons a client can't start a new cycle (F1-F4 + status)."""
    if c.excluded:
        return "excluded (staff / test / model)"
    if c.flow_status == "paused":
        return "paused"
    if c.flow_status == "opted_out":
        return "opted out"
    if c.next_booking_at and c.next_booking_at > now:
        return "has a booking"
    if h.has_active:
        return "in a cycle"                                                    # F1
    if h.last_ended_at and h.last_ended_at + timedelta(days=s.REST_DAYS) > now:
        return "resting"                                                       # F2
    if h.last_discarded_at and h.last_discarded_at + timedelta(days=s.REPICK_AFTER_DISCARD_DAYS) > now:
        return "resting"
    if h.unbooked_180d >= s.MAX_CYCLES_PER_180D and h.last_no_response_end and \
            h.last_no_response_end + timedelta(days=s.DORMANT_DAYS) > now:
        return "dormant"                                                       # F4
    return None


def featured_gap_ok(c: Client, h: CycleHistory, now: datetime, s: Any) -> bool:
    """F3: at most one featured cycle per FEATURED_MIN_GAP_DAYS."""
    last = max(filter(None, [h.last_featured_at]), default=None)
    return last is None or last + timedelta(days=s.FEATURED_MIN_GAP_DAYS) <= now


def pick_candidates(clients: list[Client], hists: dict[str, CycleHistory], rules: Rules,
                    catalog: dict[int, CatalogEntry], s: Any, now: datetime, *, focus: Focus | None,
                    weekly_offer: Offer | None, winback_offer: Offer | None) -> Picked:
    out = Picked()
    focus_entry = catalog.get(focus.appt_type_id) if focus else None
    focus_ok = bool(focus and focus.active and focus_entry and focus_entry.bookable)
    for c in clients:
        h = hists.get(c.client_key) or CycleHistory()
        blk = flow_block(c, h, now, s)
        if blk:
            out.blocked[blk] += 1
            continue
        seg = segment(c, rules, catalog, s, now)
        if seg.unbookable_type:
            out.unbookable_types.add(seg.unbookable_type)
        if seg.variant is None:
            out.blocked["no completed visit in 0-365 days"] += 1
            continue
        if seg.variant == "recent" and not s.VARIANT_A_ENABLED:
            out.blocked["variant A switched off"] += 1
            continue
        if seg.variant == "winback" and not s.VARIANT_B_ENABLED:
            out.blocked["variant B switched off"] += 1
            continue
        spend = float(c.spend_12m or 0)
        if seg.variant == "recent" and seg.due:
            assert seg.service is not None and seg.stage is not None
            offer = None
            uses_focus = bool(focus_ok and focus and focus.allows("recent")
                              and focus_entry and focus_entry.appt_type_id == seg.service.appt_type_id)
            if uses_focus and weekly_offer:
                offer = weekly_offer
            fam = c.last_family or ""
            out.candidates.append(Candidate(
                client=c, variant="recent", cycle_type="rebook", service=seg.service,
                is_suggestion=seg.service.appt_type_id not in (c.types_12m or []),
                stage_key=f"{fam}:{seg.stage.key}", why=seg.stage.why, offer=offer, uses_focus=uses_focus,
                priority=(1, -seg.overdue, -spend), days=seg.days, reason=f"due: {fam}:{seg.stage.key}"))
            continue
        if seg.variant == "winback" and (h.last_winback_at is None or
                                         h.last_winback_at + timedelta(days=s.WINBACK_REPEAT_DAYS) < now):
            svc, sugg, uses_focus = winback_service(c, focus if focus_ok else None, focus_entry, rules, catalog, s)
            if svc is None:
                out.blocked["no bookable win-back service"] += 1
                continue
            last_ts = c.last_visit_at.timestamp() if c.last_visit_at else 0
            out.candidates.append(Candidate(
                client=c, variant="winback", cycle_type="winback", service=svc, is_suggestion=sugg,
                offer=winback_offer, uses_focus=uses_focus, priority=(2, -last_ts, -spend), days=seg.days,
                reason="win-back"))
            continue
        if (s.FEATURED_ENABLED and focus_ok and focus and focus_entry and focus.allows(seg.variant)
                and featured_relevant(focus_entry.family, c.families_12m, rules)):
            if not featured_gap_ok(c, h, now, s):
                out.blocked["featured message in the last 21 days"] += 1
                continue
            out.candidates.append(Candidate(
                client=c, variant=seg.variant, cycle_type="featured", service=focus_entry,
                is_suggestion=focus_entry.appt_type_id not in (c.types_12m or []), offer=weekly_offer,
                uses_focus=True, priority=(3, -spend), days=seg.days, reason="featured"))
            continue
        if seg.variant == "winback":
            out.blocked["had a win-back in the last 180 days"] += 1
        else:
            out.blocked[f"not due: {seg.not_due_reason or 'n/a'}"] += 1
    out.candidates.sort(key=lambda x: x.priority)
    return out


def touch1_planned_for(now: datetime, s: Any) -> datetime:
    return window.next_window_start(now, s)


def validation_context(facts: dict[str, Any], catalog: dict[int, CatalogEntry], rules: Rules, s: Any,
                       featured_name: str | None) -> V.Context:
    names = [e.display_name for e in catalog.values()] + [f.label for f in rules.families.values()]
    meta = facts.get("_meta") or {}
    return V.Context(facts=facts, link=meta.get("link") or "", service_names=names,
                     stylist_names=list(s.STYLIST_NAMES), featured_service=featured_name,
                     recommend_family_label=meta.get("recommend_family_label"))


# ------------------------------------------------------------------------------------------- offers
def weekly_offer_for(focus: Focus | None, shopify: Any, now: datetime) -> tuple[Offer | None, str | None]:
    """(offer, warning). A code that isn't usable drops the offer (the cycle goes without it)."""
    if not focus or not focus.offer_text:
        return None, None
    if focus.offer_code:
        ok, why = _code_ok(shopify, focus.offer_code, now)
        if not ok:
            return None, f"Weekly offer code {focus.offer_code} is not active in Shopify ({why})"
    return Offer("weekly", focus.offer_text, focus.offer_code, focus.offer_terms), None


def winback_offer_for(s: Any, shopify: Any, now: datetime) -> tuple[Offer | None, str | None]:
    if not s.WINBACK_OFFER_ENABLED or not s.WINBACK_OFFER_TEXT.strip():
        return None, None
    code = s.WINBACK_OFFER_CODE or None
    if code:
        ok, why = _code_ok(shopify, code, now)
        if not ok:
            return None, f"Win-back offer code {code} is not active in Shopify ({why})"
    return Offer("winback", s.WINBACK_OFFER_TEXT.strip(), code, s.WINBACK_OFFER_TERMS.strip() or None), None


def _code_ok(shopify: Any, code: str, now: datetime) -> tuple[bool, str]:
    if shopify is None:
        return False, "Shopify not configured"
    try:
        info = shopify.discount_code(code)
    except Exception:
        return False, "Shopify could not be read"
    if not info:
        return False, "code not found"
    return (True, "") if code_usable(info, now) else (False, f"status {info.get('status')}")


# ------------------------------------------------------------------------------------------- job
@dataclass
class Ctx:
    conn: Any
    settings: Any
    apis: Any
    rules: Rules
    now: datetime
    run_id: int | None
    graph: WritingGraph | None = None
    runner: Any = None


def _offer_warning(ctx: Ctx, text: str, kind: str) -> None:
    events.emit(ctx.conn, flow_key=FLOW, kind="outcome", code=f"{kind}_offer_invalid", severity="warning",
                title=text[:119], dedupe_key=f"rebook:{kind}_offer_invalid:{events.la_date(ctx.now)}",
                data={"reason": text, "run_id": ctx.run_id})


def current_focus(ctx: Ctx, when: datetime) -> Focus | None:
    r = store.load_focus(ctx.conn, store.week_start(when.astimezone(store.LA).date()))
    return Focus.from_row(r) if r else None


def run_plan(ctx: Ctx) -> dict[str, Any]:
    from . import track

    s, conn, now = ctx.settings, ctx.conn, ctx.now
    mode = s.SEND_MODE
    counts: dict[str, Any] = {"mode": mode}
    counts.update(track.settle_cycles(ctx))                 # 1. end / advance cycles
    counts["touch2_created"] = create_touch2(ctx)           # 2. due touch-2 rows

    # 3. pick new cycles
    catalog = load_catalog(conn)
    planned_for = touch1_planned_for(now, s)
    focus = current_focus(ctx, planned_for)
    weekly, w1 = weekly_offer_for(focus, ctx.apis.shopify, planned_for)
    winback, w2 = winback_offer_for(s, ctx.apis.shopify, planned_for)
    if w1:
        _offer_warning(ctx, w1, "weekly")
    if w2:
        _offer_warning(ctx, w2, "winback")
    clients = store.load_clients(conn)
    hists = store.load_histories(conn, mode, clients, now)
    picked = pick_candidates(list(clients.values()), hists, ctx.rules, catalog, s, now, focus=focus,
                             weekly_offer=weekly, winback_offer=winback)
    for tid in picked.unbookable_types:
        events.emit(conn, flow_key=FLOW, kind="outcome", code="stage_service_unbookable", severity="warning",
                    subject_type="appointment_type", subject_id=str(tid),
                    title=f"Rebook stage service {tid} is not bookable (inactive, private or unknown)",
                    dedupe_key=f"rebook:unbookable:{tid}:{events.la_date(now)}", data={"run_id": ctx.run_id})
    start, end = store.la_day_bounds(now)
    started_today = conn.execute("SELECT count(*) AS n FROM growth.cycles WHERE mode = %s AND started_at >= %s "
                                 "AND started_at < %s AND status <> 'discarded'", (mode, start, end)).fetchone()["n"]
    cap = max(0, s.MAX_NEW_CYCLES_PER_DAY - started_today)
    synced = store.visits_synced_at(conn)
    created = 0
    plan_skips: Counter = Counter()
    for cand in picked.candidates:
        if created >= cap:
            break
        contact = store.contact_for(cand.client, s, synced)
        lr = load_policy_input(conn=conn, contact=contact, settings=s, now=now, touch=1, acuity=ctx.apis.acuity,
                               ghl=ctx.apis.ghl, shopify=ctx.apis.shopify)
        store.save_client_side_effects(conn, cand.client.client_key, ghl_contact=lr.ghl_contact,
                                       consent=lr.consent_update)
        dec = evaluate(lr.input)
        for ch in dec.opted_out_channels:
            if store.mark_opted_out(conn, cand.client.client_key, ch, dec.reason):
                _opted_out_event(ctx, cand.client, ch)
        if dec.action != "send":
            plan_skips[f"{dec.rule}: {dec.reason.split(' (')[0]}"] += 1
            continue
        create_cycle(ctx, cand, dec.channels, planned_for, focus, mode)
        created += 1
    counts.update({"candidates": len(picked.candidates), "new_cycles": created, "cap": cap,
                   "blocked": dict(picked.blocked), "plan_policy": dict(plan_skips)})
    counts.update(draft_pending(ctx, catalog))               # 4-6. facts, graph, save
    return counts


def _opted_out_event(ctx: Ctx, c: Client, channel: str) -> None:
    events.emit(ctx.conn, flow_key=FLOW, kind="outcome", code="opted_out", subject_type="growth_client",
                subject_id=c.client_key,
                title=f"Opted out of {'SMS' if channel == 'sms' else 'email'}: {c.first_name or 'client'}",
                dedupe_key=f"rebook:opted_out:{c.client_key}:{channel}",
                data={"channels": [channel], "reason": "opt-out detected", "run_id": ctx.run_id})


def create_cycle(ctx: Ctx, cand: Candidate, channels: list[str], planned_for: datetime, focus: Focus | None,
                 mode: str) -> int:
    svc = cand.service
    with ctx.conn.transaction():
        row = ctx.conn.execute("""
            INSERT INTO growth.cycles (client_key, mode, variant, cycle_type, stage_key, service_type_id, service_name,
              service_price, service_link, offer_kind, offer_text, offer_code, offer_terms, focus_week,
              service_is_suggestion, why, started_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (cand.client.client_key, mode, cand.variant, cand.cycle_type, cand.stage_key, svc.appt_type_id,
             svc.display_name, svc.price, svc.link, cand.offer.kind if cand.offer else "none",
             cand.offer.text if cand.offer else None, cand.offer.code if cand.offer else None,
             cand.offer.terms if cand.offer else None, focus.week_start if (cand.uses_focus and focus) else None,
             cand.is_suggestion, cand.why, ctx.now)).fetchone()
        cid = row["id"]
        ctx.conn.execute("""INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for,
                              first_planned_for, status) VALUES (%s, %s, 1, %s, %s, %s, 'planned')""",
                         (cid, cand.client.client_key, channels, planned_for, planned_for))
        ctx.conn.execute("UPDATE growth.clients SET flow_status = 'in_cycle', updated_at = now() "
                         "WHERE client_key = %s AND flow_status NOT IN ('paused', 'opted_out')",
                         (cand.client.client_key,))
    return cid


def create_touch2(ctx: Ctx) -> int:
    """Touch-2 rows for active rebook/win-back cycles whose touch 1 went out TOUCH2_DELAY_DAYS ago (by today's end)."""
    s = ctx.settings
    _, day_end = store.la_day_bounds(ctx.now)
    rows = ctx.conn.execute("""
        SELECT m.cycle_id, m.client_key, m.sent_at, m.channels, m.sms_sent, m.email_sent, m.status
        FROM growth.messages m JOIN growth.cycles c ON c.id = m.cycle_id
        WHERE m.touch = 1 AND m.status IN ('sent', 'shadow') AND c.status = 'active'
          AND c.cycle_type IN ('rebook', 'winback')
          AND m.sent_at + make_interval(days => %s) < %s
          AND NOT EXISTS (SELECT 1 FROM growth.messages t WHERE t.cycle_id = m.cycle_id AND t.touch = 2)""",
        (s.TOUCH2_DELAY_DAYS, day_end)).fetchall()
    n = 0
    for r in rows:
        when = max(r["sent_at"] + timedelta(days=s.TOUCH2_DELAY_DAYS), window.next_window_start(ctx.now, s))
        # touch 2 = one channel: SMS if touch 1 could text them, else email (re-decided just in time)
        t1_channels = list(r["channels"] or [])
        ch = ["sms"] if "sms" in t1_channels else ["email"]
        ctx.conn.execute("""INSERT INTO growth.messages (cycle_id, client_key, touch, channels, planned_for,
                              first_planned_for, status) VALUES (%s, %s, 2, %s, %s, %s, 'planned')
                            ON CONFLICT (cycle_id, touch) DO NOTHING""",
                         (r["cycle_id"], r["client_key"], ch, when, when))
        n += 1
    return n


# ------------------------------------------------------------------------------------------- drafting
def cycle_offer(cyc: dict[str, Any]) -> Offer | None:
    if cyc.get("offer_kind") in ("weekly", "winback") and cyc.get("offer_text"):
        return Offer(cyc["offer_kind"], cyc["offer_text"], cyc.get("offer_code"), cyc.get("offer_terms"))
    return None


def current_cycle_offer(ctx: Ctx, cyc: dict[str, Any], when: datetime) -> tuple[Offer | None, Focus | None]:
    """The offer this cycle may use NOW (re-checked: the focus row and code validity can change)."""
    focus = None
    if cyc.get("focus_week"):
        r = store.load_focus(ctx.conn, cyc["focus_week"])
        focus = Focus.from_row(r) if r else None
    kind = cyc.get("offer_kind")
    if kind == "weekly":
        if not focus or not focus.active or focus.appt_type_id != cyc["service_type_id"]:
            return None, focus
        off, _ = weekly_offer_for(focus, ctx.apis.shopify, when)
        return off, focus
    if kind == "winback":
        off, _ = winback_offer_for(ctx.settings, ctx.apis.shopify, when)
        return off, focus
    return None, focus


def facts_for_message(ctx: Ctx, msg: dict[str, Any], cyc: dict[str, Any], client: Client,
                      catalog: dict[int, CatalogEntry], openings: OpeningsCache, occasions: list[dict[str, Any]],
                      item_id: str = "m") -> tuple[dict[str, Any] | None, str | None, str | None]:
    """(facts, featured_service_name, problem). problem -> the message can't be drafted."""
    svc = catalog.get(int(cyc["service_type_id"]))
    if svc is None or not svc.bookable:
        return None, None, "the recommended service is no longer bookable"
    offer, focus = current_cycle_offer(ctx, cyc, ctx.now)
    if cycle_offer(cyc) and not offer:
        ctx.conn.execute("UPDATE growth.cycles SET offer_kind = 'none', offer_text = NULL, offer_code = NULL, "
                         "offer_terms = NULL WHERE id = %s", (cyc["id"],))
    angle = focus.angle if (focus and cyc.get("focus_week") and focus.active) else None
    featured_name = svc.display_name if cyc.get("focus_week") else None
    prev = None
    if msg["touch"] == 2:
        t1 = ctx.conn.execute("SELECT sms_text, email_subject, sent_at FROM growth.messages "
                              "WHERE cycle_id = %s AND touch = 1", (cyc["id"],)).fetchone()
        if t1 and t1["sent_at"]:
            d = t1["sent_at"].astimezone(store.LA).date()
            prev = {"sms": t1["sms_text"] or t1["email_subject"] or "", "sent_text": f"{d:%b} {d.day}"}
    today = ctx.now.astimezone(store.LA).date()
    facts = build_facts(
        item_id=item_id, touch=int(msg["touch"]), channels=list(msg["channels"]), cycle_type=cyc["cycle_type"],
        variant=cyc["variant"], client=client, service=svc, is_suggestion=bool(cyc.get("service_is_suggestion")),
        why=cyc.get("why"), offer=offer, featured_angle=angle, openings=openings.text(svc.appt_type_id),
        occasion=occasion_for(today, occasions), previous_touch=prev, catalog=catalog, rules=ctx.rules, now=ctx.now,
        focus_fp=focus.fingerprint() if focus and cyc.get("focus_week") else None)
    return facts, featured_name, None


def draft_pending(ctx: Ctx, catalog: dict[int, CatalogEntry]) -> dict[str, Any]:
    conn, s = ctx.conn, ctx.settings
    rows = conn.execute("""
        SELECT m.*, c.status AS cycle_status FROM growth.messages m JOIN growth.cycles c ON c.id = m.cycle_id
        WHERE m.status IN ('planned', 'waiting_ai') ORDER BY m.touch, m.planned_for, m.id""").fetchall()
    if not rows:
        return {"drafted": 0}
    clients = store.load_clients(conn, list({r["client_key"] for r in rows}))
    openings = OpeningsCache(ctx.apis.acuity, ctx.now.astimezone(store.LA).date())
    occasions = load_occasions()
    items: list[Item] = []
    msg_by_id: dict[int, dict[str, Any]] = {}
    skipped = 0
    for m in rows:
        if m["cycle_status"] != "active":
            conn.execute("UPDATE growth.messages SET status = 'skipped', skip_reason = 'cycle ended', "
                         "updated_at = now() WHERE id = %s", (m["id"],))
            skipped += 1
            continue
        cyc = conn.execute("SELECT * FROM growth.cycles WHERE id = %s", (m["cycle_id"],)).fetchone()
        client = clients.get(m["client_key"])
        facts, featured_name, problem = (None, None, "client not found") if client is None else \
            facts_for_message(ctx, m, cyc, client, catalog, openings, occasions)
        if problem or facts is None:
            skip_message(ctx, m, cyc, problem or "no facts", end_cycle="discarded" if m["touch"] == 1 else None)
            skipped += 1
            continue
        conn.execute("UPDATE growth.messages SET facts = %s, updated_at = now() WHERE id = %s",
                     (Jsonb(facts), m["id"]))
        ctxv = validation_context(facts, catalog, ctx.rules, s, featured_name)
        items.append(Item(key=m["id"], facts=facts, channels=list(m["channels"]), ctx=ctxv))
        msg_by_id[m["id"]] = m
    if ctx.graph is None:
        return {"drafted": 0, "draft_skipped": skipped, "pending": len(items)}
    out_counts: Counter = Counter()
    ai_down = False
    for touch in (1, 2):
        group = [it for it in items if int(it.facts["touch"]) == touch]
        for i in range(0, len(group), s.AI_BATCH_SIZE):
            batch = group[i:i + s.AI_BATCH_SIZE]
            if ai_down:
                for it in batch:
                    it.outcome = "waiting_ai"
                results = batch
            else:
                results = ctx.graph.run(batch)
                if all(it.outcome == "waiting_ai" for it in results) and ctx.runner is not None \
                        and ctx.runner.all_down():
                    ai_down = True
            for it in results:
                save_draft(ctx, it, msg_by_id[it.key])
                out_counts[it.outcome or "waiting_ai"] += 1
    if ai_down:
        _ai_unavailable_event(ctx)
    return {"drafted": sum(out_counts.values()), "draft_skipped": skipped, "drafts": dict(out_counts)}


def _ai_unavailable_event(ctx: Ctx) -> None:
    r = ctx.conn.execute("SELECT max(at) AS at FROM growth.ai_calls WHERE ok").fetchone()
    last_ok = (r or {}).get("at")
    long_down = last_ok is None or last_ok < ctx.now - timedelta(hours=24)
    events.emit(ctx.conn, flow_key=FLOW, kind="error", code="ai_unavailable", severity="warning",
                title="AI writers unavailable (Codex and fallback): messages wait for the next plan run",
                dedupe_key=f"rebook:ai_unavailable:{events.la_date(ctx.now)}", needs_action=long_down,
                data={"reason": "all AI providers down", "run_id": ctx.run_id})


def save_draft(ctx: Ctx, it: Item, m: dict[str, Any]) -> None:
    conn = ctx.conn
    status = it.outcome or "waiting_ai"
    validation = {"problems": it.problems, "warnings": it.warnings, "log": it.log}
    if status == "waiting_ai":
        conn.execute("""UPDATE growth.messages SET status = 'waiting_ai', ai_attempts = ai_attempts + %s,
                          validation = %s, updated_at = now() WHERE id = %s""",
                     (it.attempts, Jsonb(validation), m["id"]))
        return
    fin = it.final()
    html = text_to_html(fin["email_body"]) if fin.get("email_body") else None
    conn.execute("""UPDATE growth.messages SET status = %s, sms_text = %s, email_subject = %s, email_body_text = %s,
                      email_body_html = %s, ai_provider = %s, ai_attempts = ai_attempts + %s, validation = %s,
                      review = %s, updated_at = now() WHERE id = %s""",
                 (status, fin.get("sms"), fin.get("email_subject"), fin.get("email_body"), html, it.provider,
                  it.attempts, Jsonb(validation), Jsonb(it.review) if it.review else None, m["id"]))
    if status == "needs_review":
        cyc = conn.execute("SELECT * FROM growth.cycles WHERE id = %s", (m["cycle_id"],)).fetchone()
        name = (it.facts.get("client") or {}).get("first_name") or "client"
        events.emit(conn, flow_key=FLOW, kind="outcome", code="needs_review", severity="warning",
                    subject_type="growth_client", subject_id=m["client_key"],
                    title=f"Rebook draft needs review: {name} ({cyc['service_name']})",
                    dedupe_key=f"rebook:needs_review:{m['id']}", needs_action=True,
                    data={"variant": cyc["variant"], "cycle_type": cyc["cycle_type"], "service": cyc["service_name"],
                          "touch": m["touch"], "channels": list(m["channels"]), "reason": "; ".join(it.problems)[:500],
                          "checks": {"problems": it.problems}, "run_id": ctx.run_id})


def skip_message(ctx: Ctx, m: dict[str, Any], cyc: dict[str, Any] | None, reason: str, *,
                 end_cycle: str | None = None, decision: dict[str, Any] | None = None) -> None:
    conn = ctx.conn
    conn.execute("UPDATE growth.messages SET status = 'skipped', skip_reason = %s, decision = coalesce(%s, decision), "
                 "updated_at = now() WHERE id = %s", (reason[:300], Jsonb(decision) if decision else None, m["id"]))
    if end_cycle and cyc:
        conn.execute("UPDATE growth.cycles SET status = %s, stop_reason = %s, ended_at = %s "
                     "WHERE id = %s AND status = 'active'", (end_cycle, reason[:300], ctx.now, cyc["id"]))
    name = None
    if cyc:
        r = conn.execute("SELECT first_name FROM growth.clients WHERE client_key = %s", (m["client_key"],)).fetchone()
        name = (r or {}).get("first_name")
    events.emit(conn, flow_key=FLOW, kind="outcome", code="skipped", subject_type="growth_client",
                subject_id=m["client_key"], title=f"Rebook message skipped: {name or 'client'} ({reason})"[:119],
                dedupe_key=f"rebook:skipped:{m['id']}",
                data={"variant": (cyc or {}).get("variant"), "cycle_type": (cyc or {}).get("cycle_type"),
                      "service": (cyc or {}).get("service_name"), "touch": m["touch"],
                      "channels": list(m["channels"] or []), "reason": reason,
                      "checks": (decision or {}).get("checks") or {}, "run_id": ctx.run_id})

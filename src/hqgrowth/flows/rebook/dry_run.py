"""Dry run (09): sync -> segment -> policy -> plan -> graph against the fixtures and fakes, in memory.

No database and no network (unless ``--ai codex``). Writes a readable Markdown report of who would get what
and why. PII: the fixtures are anonymised; the report shows first names only, never phones or emails.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ... import settings as settings_mod
from ...ai.providers import CodexProvider, GeminiProvider, Provider
from ...ai.runner import AiRunner, MemoryLog, MemoryState
from ...clients.fakes import FakeAcuity, FakeGhl, FakeShopify
from ...core.policy import Contact, evaluate, load_policy_input
from ...core import identity
from .catalog import build_catalog, load_rules
from .facts import OpeningsCache, Offer, build_facts, load_occasions, occasion_for
from .fake_ai import fake_provider
from .graph import Item, WritingGraph
from .models import CycleHistory
from .plan import pick_candidates, touch1_planned_for, validation_context
from .segment import Focus, segment
from .sync import LA, assign_client_keys, build_clients, visit_from_appointment

DEFAULT_FEATURED = 74055852          # Genie Ponytail: a sample focus so the report shows a featured message
DEFAULT_ANGLE = "Holiday glam: be party-ready"


@dataclass
class DryRunResult:
    report_path: Path
    counts: dict[str, Any]
    items: list[Item]
    ai_calls: list[dict[str, Any]]


def _settings(overrides: dict[str, str]) -> settings_mod.Settings:
    return settings_mod.resolve(settings_mod.load_defaults(), {"SEND_MODE": "shadow"}, overrides)


def run(*, fixtures_dir: Path, now: datetime, ai: str = "fake", limit: int = 30, out_path: Path,
        featured_type: int | None = DEFAULT_FEATURED, featured_angle: str | None = DEFAULT_ANGLE,
        winback_offer: tuple[str, str | None] | None = None, overrides: dict[str, str] | None = None,
        providers: list[Provider] | None = None) -> DryRunResult:
    s = _settings({"REACHINBOX_CAMPAIGN_ID": "DRYRUN", **(overrides or {})})
    rules = load_rules()
    acuity = FakeAcuity.from_fixtures(fixtures_dir)
    catalog, unmapped = build_catalog(acuity.appointment_types(), rules)
    today = now.astimezone(LA).date()
    appts = acuity.appointments(today - timedelta(days=400), today + timedelta(days=180))
    visits = [v for a in appts if (v := visit_from_appointment(a, rules, now))]
    assign_client_keys(visits)
    clients = build_clients(visits, rules, now=now, exclude_contacts=s.EXCLUDE_CONTACTS,
                            exclude_domains=s.EXCLUDE_EMAIL_DOMAINS)
    for c in clients.values():
        phone = identity.normalize_phone(c.phone_e164)
        c.sms_state = "ok" if identity.sms_capable(phone, s.ALLOW_INTL_SMS) else "no_phone"
        c.email_state = "ok" if c.email else "no_email"

    # ---- simulated state of the other flows (documented in the report) ----
    maint = {k for k, c in clients.items()
             if c.last_family == "wig" and c.last_visit_at and (now - c.last_visit_at).days <= 60}

    def db_counts(phone: str | None, email: str | None, ghl_id: str | None) -> dict[str, Any]:
        key = phone or (f"email:{email}" if email else None)
        return {"maint_active": 1 if key in maint else 0}

    ghl, shopify = FakeGhl(), FakeShopify()
    planned_for = touch1_planned_for(now, s)
    focus = None
    if featured_type and featured_type in catalog:
        ws = planned_for.astimezone(LA).date()
        focus = Focus(week_start=ws - timedelta(days=ws.weekday()), appt_type_id=featured_type, angle=featured_angle)
    wb_offer = Offer("winback", winback_offer[0], winback_offer[1], None) if winback_offer else None

    # ---- segments (for the counts) ----
    seg_counts: Counter = Counter()
    due_counts: Counter = Counter()
    for c in clients.values():
        seg = segment(c, rules, catalog, s, now)
        seg_counts[seg.variant or "none (no completed visit in 0-365 days)"] += 1
        if seg.due:
            due_counts[f"{c.last_family}:{seg.stage.key if seg.stage else '?'}"] += 1
        elif seg.variant == "recent":
            due_counts[f"not due - {seg.not_due_reason}"] += 1

    hists = {k: CycleHistory() for k in clients}
    picked = pick_candidates(list(clients.values()), hists, rules, catalog, s, now, focus=focus,
                             weekly_offer=None, winback_offer=wb_offer)

    # ---- plan-time policy for every candidate; cycles start in priority order up to the cap ----
    policy_counts: Counter = Counter()
    started: list[tuple[Any, Any]] = []
    for cand in picked.candidates:
        c = cand.client
        contact = Contact(key=c.client_key, phone_e164=c.phone_e164,
                          phone_sms_capable=c.sms_state == "ok", email=c.email, sms_state=c.sms_state,
                          email_state=c.email_state, excluded=c.excluded, excluded_reason=c.excluded_reason,
                          last_visit_at=c.last_visit_at, last_no_show_at=c.last_no_show_at,
                          last_canceled_at=c.last_canceled_at, next_booking_at=c.next_booking_at,
                          consent_checked_at=None, visits_synced_at=now)
        lr = load_policy_input(conn=None, contact=contact, settings=s, now=now, touch=1, acuity=acuity, ghl=ghl,
                               shopify=shopify, db_counts=db_counts)
        dec = evaluate(lr.input)
        policy_counts[f"{dec.rule}: {dec.reason.split(' (')[0]}"] += 1
        if dec.action == "send" and len(started) < s.MAX_NEW_CYCLES_PER_DAY:
            started.append((cand, dec))

    # ---- facts + writing graph ----
    occasions = load_occasions()
    openings = OpeningsCache(acuity, today)
    items: list[Item] = []
    for n, (cand, dec) in enumerate(started):
        facts = build_facts(
            item_id=f"m{n + 1}", touch=1, channels=dec.channels, cycle_type=cand.cycle_type, variant=cand.variant,
            client=cand.client, service=cand.service, is_suggestion=cand.is_suggestion, why=cand.why,
            offer=cand.offer, featured_angle=(focus.angle if (cand.uses_focus and focus) else None),
            openings=openings.text(cand.service.appt_type_id), occasion=occasion_for(today, occasions),
            previous_touch=None, catalog=catalog, rules=rules, now=now)
        featured_name = cand.service.display_name if cand.uses_focus else None
        items.append(Item(key=(n, cand, dec), facts=facts, channels=list(dec.channels),
                          ctx=validation_context(facts, catalog, rules, s, featured_name)))

    if providers is None:
        providers = [fake_provider("fake")] if ai == "fake" else (
            [CodexProvider(model=s.CODEX_MODEL, reasoning=s.CODEX_REASONING)] if ai == "codex"
            else [GeminiProvider(model=s.GEMINI_MODEL)])
    calllog = MemoryLog()
    runner = AiRunner(providers, state=MemoryState(), log=calllog, cooldown_min=s.AI_COOLDOWN_MIN,
                      limit_patterns=s.AI_LIMIT_PATTERNS, auth_patterns=s.AI_AUTH_PATTERNS, log_text=False,
                      timeout_s=s.AI_TIMEOUT_S, now=lambda: now)
    graph = WritingGraph(runner, max_attempts=s.AI_MAX_ATTEMPTS, review_touch2=s.AI_REVIEW_TOUCH2)
    done: list[Item] = []
    for i in range(0, len(items), s.AI_BATCH_SIZE):
        done += graph.run(items[i:i + s.AI_BATCH_SIZE])

    counts = {
        "now": now.isoformat(), "clients": len(clients), "visits": len(visits),
        "unmapped_types": [e.appt_type_id for e in unmapped],
        "variants": dict(seg_counts), "due": dict(due_counts), "blocked": dict(picked.blocked),
        "candidates": dict(Counter(c.cycle_type for c in picked.candidates)), "policy": dict(policy_counts),
        "new_cycles": len(started), "cap": s.MAX_NEW_CYCLES_PER_DAY,
        "new_by_type": dict(Counter(c.cycle_type for c, _ in started)),
        "outcomes": dict(Counter(it.outcome for it in done)),
        "excluded": dict(Counter(c.excluded_reason for c in clients.values() if c.excluded)),
        "simulated_maintenance": len(maint),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render(counts, done, calllog.rows, limit, ai, focus, catalog, planned_for), encoding="utf-8")
    return DryRunResult(out_path, counts, done, calllog.rows)


def _table(d: dict[str, Any], h1: str, h2: str = "Clients") -> str:
    if not d:
        return "_none_\n"
    rows = [f"| {h1} | {h2} |", "|---|---|"] + [f"| {k} | {v} |" for k, v in sorted(d.items(), key=lambda x: -x[1]
                                                                                       if isinstance(x[1], int) else 0)]
    return "\n".join(rows) + "\n"


def render(counts: dict[str, Any], items: list[Item], calls: list[dict[str, Any]], limit: int, ai: str,
           focus: Focus | None, catalog: dict[int, Any], planned_for: datetime) -> str:
    L: list[str] = []
    L.append("# hq-growth dry run: salon rebooking\n")
    L.append(f"- **Now:** {counts['now']} (LA: {datetime.fromisoformat(counts['now']).astimezone(LA):%a %b %d %H:%M})")
    L.append(f"- **Mode:** shadow (nothing is sent). **AI:** {ai}. **Touch 1 planned for:** "
             f"{planned_for.astimezone(LA):%a %b %d %H:%M} LA")
    L.append(f"- **Data:** {counts['visits']} appointments of {counts['clients']} clients (anonymised fixtures).")
    L.append("- **Simulated (no DB):** no previous cycles; no GHL history, DND or Shopify opt-outs; "
             f"{counts['simulated_maintenance']} wig clients with a wig visit in the last 60 days are treated as "
             "active in the wig-maintenance flow (P4).")
    if focus:
        e = catalog.get(focus.appt_type_id)
        L.append(f"- **Featured week (simulated):** {e.display_name if e else focus.appt_type_id} "
                 f"({e.price_text if e else ''}), angle \"{focus.angle}\", no weekly offer.")
    L.append(f"- **Unmapped Acuity types:** {counts['unmapped_types'] or 'none'}\n")
    L.append("## Counts\n")
    L.append("### Clients per variant (days since last completed visit)\n")
    L.append(_table(counts["variants"], "Variant"))
    L.append("### Variant A: due by family and stage\n")
    L.append(_table(counts["due"], "Family:stage / reason"))
    L.append("### Not picked (flow rules, before the contact policy)\n")
    L.append(_table(counts["blocked"], "Reason"))
    L.append("### Candidates by cycle type (priority: rebook, win-back, featured)\n")
    L.append(_table(counts["candidates"], "Cycle type"))
    L.append("### Contact policy at plan time (every candidate)\n")
    L.append(_table(counts["policy"], "Rule: result"))
    L.append(f"### New cycles today: **{counts['new_cycles']}** (cap {counts['cap']})\n")
    L.append(_table(counts["new_by_type"], "Cycle type"))
    L.append("### Excluded clients (staff / test / model)\n")
    L.append(_table(counts["excluded"], "Reason"))
    L.append("## AI\n")
    ok = sum(1 for c in calls if c["ok"])
    rewrites = sum(1 for c in calls if c["task"] == "rewrite")
    L.append(f"- Calls: {len(calls)} (ok {ok}, failed {len(calls) - ok}); rewrite calls: {rewrites}")
    L.append(f"- Draft outcomes: {json.dumps(counts['outcomes'])}")
    first_pass = sum(1 for it in items if it.outcome == "ready" and it.attempts == 1)
    L.append(f"- Passed first time: {first_pass}; needed a rewrite: "
             f"{sum(1 for it in items if it.attempts > 1)}\n")
    L.append(f"## Sample messages (first {min(limit, len(items))} of {len(items)})\n")
    for it in items[:limit]:
        n, cand, dec = it.key
        f = it.facts
        lv, rec = f["last_visit"], f["recommend"]
        fin = it.final()
        L.append(f"### {n + 1}. {f['client']['first_name'] or '(no first name)'} - {cand.cycle_type} "
                 f"({cand.variant}), {rec['service']} {rec['price_text']}")
        L.append(f"- **Why picked:** {cand.reason}; last visit {lv['service']} on {lv['date_text']} "
                 f"({cand.days} days ago); visits in 12 months: {f['client']['visits_12m']}")
        L.append(f"- **Policy:** {dec.rule} - {dec.reason}; channels: {', '.join(dec.channels)}")
        facts_short = {k: f[k] for k in ("recommend", "offer", "featured", "openings", "occasion")}
        L.append(f"- **Facts:** `{json.dumps(facts_short, ensure_ascii=False)}`")
        L.append(f"- **Outcome:** {it.outcome} after {it.attempts} attempt(s); provider {it.provider}")
        if it.problems:
            L.append(f"- **Problems:** {'; '.join(it.problems)}")
        if it.warnings:
            L.append(f"- **Warnings:** {'; '.join(it.warnings)}")
        if it.review:
            L.append(f"- **Review:** {it.review.get('verdict')} (accuracy {it.review.get('accuracy')}, "
                     f"relevance {it.review.get('relevance')}, tone {it.review.get('tone')})")
        if fin.get("sms"):
            L.append(f"\n> **SMS** ({len(fin['sms'])} chars): {fin['sms']}")
        if fin.get("email_subject"):
            body = (fin.get("email_body") or "").replace("\n", "\n> ")
            L.append(f"\n> **Email subject:** {fin['email_subject']}\n>\n> {body}")
        L.append("")
    return "\n".join(L) + "\n"


def parse_now(s: str | None) -> datetime:
    if not s:
        return datetime.fromisoformat("2026-12-02T18:00:00+00:00")
    return datetime.fromisoformat(s.replace("Z", "+00:00"))

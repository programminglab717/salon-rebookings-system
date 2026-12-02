"""Segments (06-service-rules.md): variant A/B, due stage, stage-service resolution, featured affinity.

Pure functions only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from .catalog import Rules, Stage
from .models import CatalogEntry, Client

LA = ZoneInfo("America/Los_Angeles")


@dataclass
class Focus:
    week_start: date
    appt_type_id: int
    angle: str | None = None
    offer_text: str | None = None
    offer_code: str | None = None
    offer_terms: str | None = None
    audience: str = "all"
    active: bool = True
    updated_at: datetime | None = None

    @staticmethod
    def from_row(r: dict[str, Any]) -> "Focus":
        return Focus(week_start=r["week_start"], appt_type_id=int(r["appt_type_id"]), angle=r.get("angle"),
                     offer_text=r.get("offer_text"), offer_code=r.get("offer_code"), offer_terms=r.get("offer_terms"),
                     audience=r.get("audience") or "all", active=bool(r.get("active", True)),
                     updated_at=r.get("updated_at"))

    def fingerprint(self) -> str:
        return "|".join(str(x) for x in (self.week_start, self.appt_type_id, self.angle, self.offer_text,
                                          self.offer_code, self.offer_terms, self.audience, self.active))

    def allows(self, variant: str) -> bool:
        return self.audience == "all" or self.audience == variant


@dataclass
class Segment:
    variant: str | None             # recent | winback | None
    days: int | None                # days since the last completed visit (LA dates)
    family: str | None              # last family
    stage: Stage | None = None      # due stage (variant A)
    service: CatalogEntry | None = None   # the due stage's resolved, bookable service
    not_due_reason: str | None = None
    unbookable_type: int | None = None    # a stage service that resolved but isn't bookable (warn once a day)

    @property
    def due(self) -> bool:
        return self.stage is not None and self.service is not None

    @property
    def overdue(self) -> int:
        return (self.days or 0) - (self.stage.from_day if self.stage else 0)


def la_date(dt: datetime) -> date:
    return dt.astimezone(LA).date()


def days_since(dt: datetime | None, now: datetime) -> int | None:
    if dt is None:
        return None
    return (la_date(now) - la_date(dt)).days


def variant_for(days: int | None, settings: Any) -> str | None:
    if days is None or days < 0:
        return None
    if days <= settings.RECENT_MAX_DAYS:
        return "recent"
    if days <= settings.WINBACK_MAX_DAYS:
        return "winback"
    return None


def resolve_service(spec: Any, client: Client, rules: Rules) -> int | None:
    """Stage/main service spec -> appointment type id (06 'Stage service resolution')."""
    if spec is None:
        return None
    if isinstance(spec, int) or (isinstance(spec, str) and spec.isdigit()):
        return int(spec)
    s = str(spec).strip()
    if s == "same":
        return client.last_type_id
    if s == "next_install":
        td = rules.families.get("take_down")
        return td.next_install.get(client.last_type_id or -1) if td else None
    if s.startswith("last_in_family:"):
        fam, _, fallback = s[len("last_in_family:"):].partition("|")
        for v in client.history:  # newest first
            if v.family == fam and v.appt_type_id:
                return v.appt_type_id
        return int(fallback) if fallback.strip().isdigit() else None
    return None


def segment(client: Client, rules: Rules, catalog: dict[int, CatalogEntry], settings: Any, now: datetime) -> Segment:
    days = days_since(client.last_visit_at, now)
    variant = variant_for(days, settings)
    seg = Segment(variant=variant, days=days, family=client.last_family)
    if variant != "recent":
        seg.not_due_reason = "not in variant A"
        return seg
    fam = rules.families.get(client.last_family or "")
    if fam is None:
        seg.not_due_reason = "last service has no family"
        return seg
    if fam.owned_by == "maintenance":
        seg.not_due_reason = "wig family belongs to the maintenance flow"
        return seg
    if not fam.stages:
        seg.not_due_reason = "no rebook timing for this service"
        return seg
    stage = next((s for s in fam.stages if s.from_day <= days <= s.to_day), None)
    if stage is None:
        seg.not_due_reason = "not due yet" if days < fam.stages[0].from_day else "past the last stage"
        return seg
    if settings.live and not stage.confirmed and not settings.ALLOW_UNCONFIRMED_STAGES:
        seg.not_due_reason = "timing not confirmed by the owner (live mode)"
        return seg
    tid = resolve_service(stage.service, client, rules)
    entry = catalog.get(tid) if tid else None
    if entry is None or not entry.bookable:
        seg.not_due_reason = "stage service is not bookable"
        seg.unbookable_type = tid
        return seg
    seg.stage, seg.service = stage, entry
    return seg


def featured_relevant(focus_family: str | None, client_families: list[str], rules: Rules) -> bool:
    if not focus_family:
        return False
    aud = rules.featured_audience.get(focus_family) or []
    return "*" in aud or bool(set(aud) & set(client_families))


def winback_service(client: Client, focus: Focus | None, focus_entry: CatalogEntry | None, rules: Rules,
                    catalog: dict[int, CatalogEntry], settings: Any) -> tuple[CatalogEntry | None, bool, bool]:
    """(service, is_suggestion, uses_focus) for a win-back cycle (06 'Variant B service choice')."""
    if (focus and focus_entry and focus.active and focus_entry.bookable and focus.audience in ("all", "winback")
            and featured_relevant(focus_entry.family, client.families_12m, rules)):
        return focus_entry, focus_entry.appt_type_id not in (client.types_12m or []), True
    fam = rules.families.get(client.last_family or "")
    if fam is not None:
        tid = resolve_service(fam.main_service, client, rules)
        e = catalog.get(tid) if tid else None
        if e is not None and e.bookable:
            return e, e.appt_type_id not in (client.types_12m or []), False
    e = catalog.get(int(settings.WINBACK_FALLBACK_SERVICE))
    if e is not None and e.bookable:
        return e, True, False
    return None, True, False

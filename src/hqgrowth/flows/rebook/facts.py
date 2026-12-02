"""The facts object per message (07 'Facts object'). Code decides every fact; the AI only writes words.

``messages.facts`` = the AI facts plus a ``_meta`` key (never sent to the AI) used for the freshness check.
Never included: phone, email, last name, client_key, notes, no-shows or cancellations.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from ...settings import config_dir
from .catalog import Rules
from .models import CatalogEntry, Client

LA = ZoneInfo("America/Los_Angeles")
WEEKDAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def md_text(d: date) -> str:
    return f"{d:%b} {d.day}"


# ---------------------------------------------------------------- occasions (config/seasons.yaml)
def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = ((h + l_ - 7 * m + 114) % 31) + 1
    return date(y, month, day)


def _nth_weekday(y: int, month: int, weekday: str, n: int) -> date:
    wd = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"].index(weekday.upper()[:3])
    d = date(y, month, 1)
    while d.weekday() != wd:
        d += timedelta(days=1)
    return d + timedelta(weeks=n - 1)


def _mmdd(y: int, s: str) -> date:
    m, d = (int(x) for x in s.split("-"))
    return date(y, m, d)


def load_occasions(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or config_dir() / "seasons.yaml"
    return list((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("occasions") or [])


def occasion_for(today: date, occasions: list[dict[str, Any]], window_days: int = 21) -> dict[str, str] | None:
    """Nearest upcoming occasion within 21 days; a range counts while inside it or starting within 21 days.
    Single-day occasions are preferred over seasons (ranges); see docs/BUILD_NOTES.md."""
    best: tuple[tuple[int, int], dict[str, str]] | None = None
    for o in occasions:
        for y in (today.year, today.year + 1):
            if "date" in o:
                start = end = _mmdd(y, o["date"])
            elif "from" in o:
                start, end = _mmdd(y, o["from"]), _mmdd(y, o["to"])
            elif o.get("rule") == "easter":
                start = end = _easter(y)
            elif o.get("rule") == "nth_weekday":
                start = end = _nth_weekday(y, int(o["month"]), str(o["weekday"]), int(o["n"]))
            else:
                continue
            if end < today:
                continue
            dist = max((start - today).days, 0)
            if dist > window_days:
                continue
            text = md_text(start) if start == end else f"{md_text(start)} - {md_text(end)}"
            cand = {"name": str(o["name"]), "date_text": text}
            # a single-day occasion beats an ongoing season (else Mother's Day could never win over prom season)
            rank = (0 if start == end else 1, dist)
            if best is None or rank < best[0]:
                best = (rank, cand)
    return best[1] if best else None


# ---------------------------------------------------------------- openings
def openings_text(dates: list[date], today: date) -> str | None:
    """From Acuity free dates: weekdays of the first two dates in the next 7 days (07 'openings')."""
    upcoming = sorted(d for d in set(dates) if today < d <= today + timedelta(days=7))
    if not upcoming:
        return None
    week_end = today + timedelta(days=6 - today.weekday())   # Sunday of this week
    first_two = upcoming[:2]
    this_week = [d for d in first_two if d <= week_end]
    if not this_week:
        return "openings next week"
    names = [WEEKDAY[d.weekday()] for d in this_week]
    return "openings this " + " and ".join(names)


class OpeningsCache:
    """Acuity availability per type per run (cached). A failed read = no openings fact (never invented)."""

    def __init__(self, acuity: Any, today: date):
        self.acuity = acuity
        self.today = today
        self._cache: dict[int, str | None] = {}

    def text(self, type_id: int) -> str | None:
        if type_id in self._cache:
            return self._cache[type_id]
        dates: list[date] = []
        months = sorted({self.today.strftime("%Y-%m"), (self.today + timedelta(days=7)).strftime("%Y-%m")})
        try:
            for m in months:
                for s in self.acuity.availability_dates(type_id, m):
                    try:
                        dates.append(date.fromisoformat(str(s)[:10]))
                    except ValueError:
                        pass
            t = openings_text(dates, self.today)
        except Exception:
            t = None
        self._cache[type_id] = t
        return t


# ---------------------------------------------------------------- facts
@dataclass
class Offer:
    kind: str           # weekly | winback
    text: str
    code: str | None
    terms: str | None

    def as_fact(self) -> dict[str, Any]:
        return {"kind": self.kind, "text": self.text, "code": self.code or None, "terms": self.terms or None}


def service_label(type_name: str | None, catalog: dict[int, CatalogEntry], type_id: int | None) -> str | None:
    if type_id and type_id in catalog:
        return catalog[type_id].display_name
    if not type_name:
        return None
    return type_name.split(" + ")[0].strip() or None


def fingerprint(service: CatalogEntry | None, offer: Offer | None, focus_fp: str | None) -> str:
    parts = [
        str(service.appt_type_id) if service else "-", service.display_name if service else "-",
        service.price_text if service else "-", service.link if service else "-",
        str(service.bookable) if service else "-",
        "|".join([offer.kind, offer.text, offer.code or "", offer.terms or ""]) if offer else "no-offer",
        focus_fp or "no-focus",
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def build_facts(*, item_id: str, touch: int, channels: list[str], cycle_type: str, variant: str, client: Client,
                service: CatalogEntry, is_suggestion: bool, why: str | None, offer: Offer | None,
                featured_angle: str | None, openings: str | None, occasion: dict[str, str] | None,
                previous_touch: dict[str, str] | None, catalog: dict[int, CatalogEntry], rules: Rules,
                now: datetime, focus_fp: str | None = None) -> dict[str, Any]:
    days = (now.astimezone(LA).date() - client.last_visit_at.astimezone(LA).date()).days if client.last_visit_at else 0
    lv_date = client.last_visit_at.astimezone(LA).date() if client.last_visit_at else None
    is_usual = (service.appt_type_id in (client.types_12m or [])) and not is_suggestion
    facts: dict[str, Any] = {
        "id": item_id,
        "touch": touch,
        "channels": list(channels),
        "cycle_type": cycle_type,
        "variant": variant,
        "client": {"first_name": client.first_name, "visits_12m": int(client.visits_12m),
                   "is_regular": int(client.visits_12m) >= 3},
        "last_visit": {
            "service": service_label(client.last_type_name, catalog, client.last_type_id),
            "family_label": rules.label(client.last_family),
            "date_text": md_text(lv_date) if lv_date else None,
            "weeks_ago": round(days / 7),
            "months_ago": days // 30,
        },
        "recommend": {
            "service": service.display_name,
            "price_text": service.price_text,
            "is_their_usual": bool(is_usual),
            "why": why,
            "about": (service.description or "")[:300] or None,
        },
        "offer": offer.as_fact() if offer else None,
        "featured": {"angle": featured_angle} if featured_angle else None,
        "openings": {"text": openings} if openings else None,
        "occasion": occasion,
        "previous_touch": previous_touch,
    }
    facts["_meta"] = {
        "fingerprint": fingerprint(service, offer, focus_fp),
        "drafted_on": now.astimezone(LA).date().isoformat(),
        "link": service.link,
        "service_type_id": service.appt_type_id,
        "recommend_family_label": rules.label(service.family),
    }
    return facts


def ai_view(facts: dict[str, Any]) -> dict[str, Any]:
    """The facts as sent to the AI (no _meta)."""
    return {k: v for k, v in facts.items() if not k.startswith("_")}

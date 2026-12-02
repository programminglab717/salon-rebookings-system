"""Service rules (config/service_rules.yaml) and the Acuity catalog -> growth.service_catalog."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from ...core import events
from ...settings import config_dir
from .models import CatalogEntry

BOOKING_URL = "https://HairQueenLA.as.me/?appointmentType={id}"


@dataclass
class Stage:
    key: str
    from_day: int
    to_day: int
    service: Any
    confirmed: bool
    why: str | None


@dataclass
class Family:
    key: str
    label: str
    type_ids: list[int]
    main_service: Any
    stages: list[Stage]
    owned_by: str | None = None
    next_install: dict[int, int] = field(default_factory=dict)


@dataclass
class Rules:
    display_names: dict[int, str]
    retired: list[tuple[re.Pattern[str], str]]
    families: dict[str, Family]
    featured_audience: dict[str, list[str]]
    type_family: dict[int, str]

    def family_of(self, type_id: int | None, type_name: str | None = None) -> str | None:
        if type_id is not None and type_id in self.type_family:
            return self.type_family[type_id]
        name = (type_name or "").strip()
        for pat, fam in self.retired:
            if pat.search(name):
                return fam
        return None

    def display_name(self, type_id: int, acuity_name: str) -> str:
        return self.display_names.get(type_id) or " ".join((acuity_name or "").split())

    def label(self, family: str | None) -> str | None:
        f = self.families.get(family or "")
        return f.label if f else None


def load_rules(path: Path | None = None) -> Rules:
    p = path or config_dir() / "service_rules.yaml"
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    families: dict[str, Family] = {}
    type_family: dict[int, str] = {}
    for key, f in (raw.get("families") or {}).items():
        stages = [Stage(key=s["key"], from_day=int(s["from_day"]), to_day=int(s["to_day"]), service=s["service"],
                        confirmed=bool(s.get("confirmed", False)), why=s.get("why")) for s in f.get("stages") or []]
        fam = Family(key=key, label=f.get("label") or key, type_ids=[int(x) for x in f.get("type_ids") or []],
                     main_service=f.get("main_service"), stages=sorted(stages, key=lambda s: s.from_day),
                     owned_by=f.get("owned_by"),
                     next_install={int(k): int(v) for k, v in (f.get("next_install") or {}).items()})
        families[key] = fam
        for t in fam.type_ids:
            if t in type_family:
                raise ValueError(f"type {t} is in two families: {type_family[t]} and {key}")
            type_family[t] = key
    retired = [(re.compile(r["pattern"], re.I), r["family"]) for r in raw.get("retired_type_patterns") or []]
    return Rules(display_names={int(k): str(v) for k, v in (raw.get("display_names") or {}).items()},
                 retired=retired, families=families,
                 featured_audience={k: list(v) for k, v in (raw.get("featured_audience") or {}).items()},
                 type_family=type_family)


def _price(v: Any) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def entry_from_acuity(t: dict[str, Any], rules: Rules) -> CatalogEntry:
    tid = int(t["id"])
    return CatalogEntry(
        appt_type_id=tid,
        name=str(t.get("name") or ""),
        display_name=rules.display_name(tid, str(t.get("name") or "")),
        category=(str(t.get("category") or "").strip() or None),
        price=_price(t.get("price")),
        duration_min=int(t["duration"]) if str(t.get("duration") or "").isdigit() else None,
        active=bool(t.get("active", True)),
        private=bool(t.get("private", False)),
        family=rules.family_of(tid),
        link=str(t.get("schedulingUrl") or BOOKING_URL.format(id=tid)),
        description=(str(t.get("description") or "").strip() or None),
    )


def build_catalog(types: list[dict[str, Any]], rules: Rules) -> tuple[dict[int, CatalogEntry], list[CatalogEntry]]:
    """(catalog by id, unmapped entries). Unmapped types get family None (never recommended) and a warning."""
    cat = {}
    unmapped = []
    for t in types:
        e = entry_from_acuity(t, rules)
        cat[e.appt_type_id] = e
        if e.family is None:
            unmapped.append(e)
    return cat, unmapped


# ------------------------------------------------------------------------------------------------- DB

UPSERT_SQL = """
INSERT INTO growth.service_catalog (appt_type_id, name, display_name, category, price, duration_min, active, private,
                                    family, link, description, synced_at)
VALUES (%(appt_type_id)s, %(name)s, %(display_name)s, %(category)s, %(price)s, %(duration_min)s, %(active)s,
        %(private)s, %(family)s, %(link)s, %(description)s, now())
ON CONFLICT (appt_type_id) DO UPDATE SET name = EXCLUDED.name, display_name = EXCLUDED.display_name,
  category = EXCLUDED.category, price = EXCLUDED.price, duration_min = EXCLUDED.duration_min,
  active = EXCLUDED.active, private = EXCLUDED.private, family = EXCLUDED.family, link = EXCLUDED.link,
  description = EXCLUDED.description, synced_at = now()
"""


def sync_catalog(conn: Any, acuity: Any, rules: Rules, *, now: datetime, run_id: int | None = None) -> dict[str, int]:
    types = acuity.appointment_types()
    cat, unmapped = build_catalog(types, rules)
    with conn.transaction():
        with conn.cursor() as cur:
            for e in cat.values():
                cur.execute(UPSERT_SQL, e.__dict__)
            # never delete: types missing from Acuity are marked inactive
            cur.execute("UPDATE growth.service_catalog SET active = false, synced_at = now() "
                        "WHERE NOT (appt_type_id = ANY(%s)) AND active", (list(cat.keys()),))
            deactivated = cur.rowcount
            for fam, aud in rules.featured_audience.items():
                cur.execute("""INSERT INTO growth.family_audience (family, label, audience_families, synced_at)
                               VALUES (%s, %s, %s, now())
                               ON CONFLICT (family) DO UPDATE SET label = EXCLUDED.label,
                                 audience_families = EXCLUDED.audience_families, synced_at = now()""",
                            (fam, rules.label(fam), aud))
        for e in unmapped:
            events.emit(conn, flow_key="rebook", kind="error", code="unmapped_type", severity="warning",
                        subject_type="appointment_type", subject_id=str(e.appt_type_id),
                        title=f"New Acuity service is not mapped to a family: {e.display_name}"[:119],
                        dedupe_key=f"rebook:unmapped_type:{e.appt_type_id}:{events.la_date(now)}",
                        data={"service": e.display_name, "reason": "add it to config/service_rules.yaml",
                              "run_id": run_id}, needs_action=True)
    return {"types": len(cat), "unmapped": len(unmapped), "deactivated": deactivated}


def load_catalog(conn: Any) -> dict[int, CatalogEntry]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM growth.service_catalog")
        rows = cur.fetchall()
    out = {}
    for r in rows:
        out[int(r["appt_type_id"])] = CatalogEntry(
            appt_type_id=int(r["appt_type_id"]), name=r["name"], display_name=r["display_name"],
            category=r["category"], price=r["price"], duration_min=r["duration_min"], active=r["active"],
            private=r["private"], family=r["family"], link=r["link"], description=r["description"])
    return out

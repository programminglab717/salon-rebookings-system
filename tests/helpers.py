"""Builders shared by the tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from conftest import NOW

LA = ZoneInfo("America/Los_Angeles")

TYPE_NAMES = {
    73797595: "Wig Install", 74054262: "Traditional Sew In", 87792196: "Sew-In Maintenance ",
    74054569: "Silk Press", 79843393: "Quick Weave", 74054323: "Tape Ins", 86803913: "Sew In Take Down ",
    74055852: "Genie Ponytail", 74054914: "Full Glam Makeup", 74871614: "Full Balayage", 74056479: "Closure sew-in Install",
    74057069: "Bestie Deal", 87792518: "Clip-In/Tape-in Maintenance ", 74055027: "Extension Maintenance",
}


def acuity_dt(dt: datetime) -> str:
    return dt.astimezone(LA).strftime("%Y-%m-%dT%H:%M:%S%z")


def appt(appt_id: int, days_ago: float, type_id: int, *, phone: str | None = "(323) 555-0101",
         email: str | None = "kiara@example.com", first: str = "Kiara", canceled: bool = False,
         labels: list[str] | None = None, created_days_ago: float | None = None, price: str = "300.00",
         type_name: str | None = None, now: datetime = NOW) -> dict[str, Any]:
    when = now - timedelta(days=days_ago)
    created = now - timedelta(days=created_days_ago if created_days_ago is not None else days_ago + 10)
    return {
        "id": appt_id, "firstName": first, "lastName": "Example", "phone": phone or "", "email": email or "",
        "datetime": acuity_dt(when), "datetimeCreated": acuity_dt(created), "price": price, "priceSold": price,
        "type": type_name or TYPE_NAMES.get(type_id, f"Type {type_id}"), "appointmentTypeID": type_id,
        "canceled": canceled, "labels": [{"id": i, "name": n, "color": "x"} for i, n in enumerate(labels or [])],
    }


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=timezone.utc)

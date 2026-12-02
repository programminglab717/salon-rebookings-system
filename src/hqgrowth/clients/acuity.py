"""Acuity Scheduling (read only). HTTP Basic: user = Acuity user ID, password = API key."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from .base import ApiError, HttpClient, json_or_empty

BASE = "https://acuityscheduling.com/api/v1"
MAX_RANGE_DAYS = 200


class AcuityClient(HttpClient):
    service = "acuity"

    def __init__(self, user_id: str, api_key: str, *, transport: httpx.BaseTransport | None = None, **kw: Any):
        super().__init__(BASE, auth=(user_id, api_key), transport=transport, min_interval_s=0.5, **kw)

    def appointment_types(self) -> list[dict[str, Any]]:
        r = self.read("GET", "/appointment-types")
        data = json_or_empty(r)
        if not isinstance(data, list):
            raise ApiError(self.service, r.status_code, "unexpected appointment-types shape")
        return data

    def appointments(self, min_date: date, max_date: date) -> list[dict[str, Any]]:
        """Every appointment in the range, cancelled included (showall=true), split into <= 200-day ranges."""
        out: dict[int, dict[str, Any]] = {}
        start = min_date
        while start <= max_date:
            end = min(start + timedelta(days=MAX_RANGE_DAYS - 1), max_date)
            r = self.read("GET", "/appointments", params={
                "minDate": start.isoformat(), "maxDate": end.isoformat(), "max": 5000,
                "showall": "true", "excludeForms": "true"})
            data = json_or_empty(r)
            if not isinstance(data, list):
                raise ApiError(self.service, r.status_code, "unexpected appointments shape")
            for a in data:
                out[int(a["id"])] = a
            start = end + timedelta(days=1)
        return list(out.values())

    def future_appointments(self, *, today: date, email: str | None = None,
                            phone: str | None = None) -> list[dict[str, Any]]:
        """Just-in-time 'has a future booking?' check (showall=false: no cancelled)."""
        params: dict[str, Any] = {"minDate": today.isoformat(), "showall": "false", "max": 20}
        if email:
            params["email"] = email
        elif phone:
            params["phone"] = phone
        else:
            return []
        r = self.read("GET", "/appointments", params=params)
        data = json_or_empty(r)
        if not isinstance(data, list):
            raise ApiError(self.service, r.status_code, "unexpected appointments shape")
        return data

    def availability_dates(self, appt_type_id: int, month: str) -> list[str]:
        r = self.read("GET", "/availability/dates", params={
            "month": month, "appointmentTypeID": appt_type_id, "timezone": "America/Los_Angeles"})
        data = json_or_empty(r)
        if r.status_code == 404 or not isinstance(data, list):
            return []
        return [str(d.get("date")) for d in data if d.get("date")]

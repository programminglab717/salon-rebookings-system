"""In-memory fakes with the same interface as the real clients.

Used by tests and the dry run. Every call is recorded in ``calls`` so tests can assert what happened.
Failure injection: set ``fail_reads`` / ``fail_sends`` to an exception instance (or a callable returning one).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .base import ApiError, SendTimeout


@dataclass
class _Recorder:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    fail_reads: Exception | None = None
    fail_sends: Exception | None = None

    def _rec(self, name: str, **kw: Any) -> None:
        self.calls.append((name, kw))

    def _read(self, name: str, **kw: Any) -> None:
        self._rec(name, **kw)
        if self.fail_reads is not None:
            raise self.fail_reads

    def _send(self, name: str, **kw: Any) -> None:
        self._rec(name, **kw)
        if self.fail_sends is not None:
            raise self.fail_sends

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


class FakeAcuity(_Recorder):
    def __init__(self, types: list[dict[str, Any]] | None = None, appointments: list[dict[str, Any]] | None = None,
                 availability: dict[int, list[str]] | None = None):
        super().__init__()
        self.types = types or []
        self.appts = appointments or []
        self.availability = availability  # None = every weekday Tue-Sat has openings

    @classmethod
    def from_fixtures(cls, fixtures_dir: Path) -> "FakeAcuity":
        types = json.loads((fixtures_dir / "acuity_appointment_types.json").read_text())
        appts = json.loads((fixtures_dir / "acuity_appointments_anonymized.json").read_text())
        return cls(types, appts)

    def appointment_types(self) -> list[dict[str, Any]]:
        self._read("appointment_types")
        return [dict(t) for t in self.types]

    def appointments(self, min_date: date, max_date: date) -> list[dict[str, Any]]:
        self._read("appointments", min_date=min_date, max_date=max_date)
        out = []
        for a in self.appts:
            d = datetime.strptime(a["datetime"], "%Y-%m-%dT%H:%M:%S%z").date()
            if min_date <= d <= max_date:
                out.append(dict(a))
        return out

    def future_appointments(self, *, today: date, email: str | None = None, phone: str | None = None):
        self._read("future_appointments", email=email, phone=phone)
        out = []
        for a in self.appts:
            if a.get("canceled"):
                continue
            d = datetime.strptime(a["datetime"], "%Y-%m-%dT%H:%M:%S%z").date()
            if d < today:
                continue
            if email and (a.get("email") or "").strip().lower() == email.lower():
                out.append(dict(a))
        return out

    def availability_dates(self, appt_type_id: int, month: str) -> list[str]:
        self._read("availability_dates", appt_type_id=appt_type_id, month=month)
        if self.availability is not None:
            return [d for d in self.availability.get(appt_type_id, []) if d.startswith(month)]
        y, m = (int(x) for x in month.split("-"))
        d = date(y, m, 1)
        out = []
        while d.month == m:
            if d.weekday() in (1, 3, 5):  # Tue, Thu, Sat
                out.append(d.isoformat())
            d += timedelta(days=1)
        return out


class FakeGhl(_Recorder):
    """contacts: {key(phone or email): contact dict}; messages: {contact_id: [msg, ...]}."""

    def __init__(self, contacts: dict[str, dict[str, Any]] | None = None,
                 messages: dict[str, list[dict[str, Any]]] | None = None):
        super().__init__()
        self.contacts = contacts or {}
        self.messages = messages or {}
        self.upsert_contact_result: dict[str, Any] | None = None
        self._n = 0

    def find_contact(self, *, phone: str | None = None, email: str | None = None):
        self._read("find_contact", phone=phone, email=email)
        c = self.contacts.get(phone or "") if phone else self.contacts.get((email or "").lower())
        return dict(c) if c else None

    def recent_messages(self, contact_id: str, limit: int = 50):
        self._read("recent_messages", contact_id=contact_id)
        return [dict(m) for m in self.messages.get(contact_id, [])]

    def upsert_contact(self, *, phone: str, first_name: str | None = None):
        self._rec("upsert_contact", phone=phone, first_name=first_name)
        if self.fail_reads is not None:
            raise self.fail_reads
        if self.upsert_contact_result is not None:
            return dict(self.upsert_contact_result)
        c = self.contacts.get(phone)
        if not c:
            self._n += 1
            c = {"id": f"fake-ghl-{self._n}", "firstName": first_name, "dnd": False, "dndSettings": {}}
            self.contacts[phone] = c
        return dict(c)

    def send_sms(self, *, contact_id: str, message: str):
        self._send("send_sms", contact_id=contact_id, message=message)
        self._n += 1
        return {"conversationId": f"conv-{contact_id}", "messageId": f"msg-{self._n}"}

    def add_tags(self, *, contact_id: str, tags: list[str]):
        self._rec("add_tags", contact_id=contact_id, tags=tags)


class FakeReachInbox(_Recorder):
    def __init__(self, leads: dict[str, Any] | None = None):
        super().__init__()
        self.leads = leads or {}  # email -> lead id

    def find_lead(self, campaign_id: str, email: str):
        self._read("find_lead", campaign_id=campaign_id, email=email)
        return self.leads.get(email)

    def delete_lead(self, campaign_id: str, lead_id: Any):
        self._rec("delete_lead", campaign_id=campaign_id, lead_id=lead_id)

    def add_lead(self, *, campaign_id: str, email: str, first_name: str | None, subject: str, body_html: str):
        self._send("add_lead", campaign_id=campaign_id, email=email, first_name=first_name, subject=subject,
                   body_html=body_html)
        return {"message": "Leads are being added"}

    def send_email(self, *, campaign_id: str, email: str, first_name: str | None, subject: str, body_html: str):
        lead = self.find_lead(campaign_id, email)
        if lead is not None:
            self.delete_lead(campaign_id, lead)
        return self.add_lead(campaign_id=campaign_id, email=email, first_name=first_name, subject=subject,
                             body_html=body_html)


class FakeShopify(_Recorder):
    def __init__(self, consents: dict[str, dict[str, str | None]] | None = None,
                 codes: dict[str, dict[str, Any]] | None = None):
        super().__init__()
        self.consents = consents or {}   # phone or email -> {'sms':..., 'email':...}
        self.codes = codes or {}         # CODE -> {'status': 'ACTIVE', 'endsAt': None}

    def consent(self, *, phone: str | None = None, email: str | None = None):
        self._read("consent", phone=phone, email=email)
        for k in (phone, (email or "").lower()):
            if k and k in self.consents:
                return dict(self.consents[k])
        return None

    def discount_code(self, code: str):
        self._read("discount_code", code=code)
        c = self.codes.get(code)
        return dict(c) if c else None


__all__ = ["FakeAcuity", "FakeGhl", "FakeReachInbox", "FakeShopify", "ApiError", "SendTimeout"]

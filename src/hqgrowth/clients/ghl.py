"""GoHighLevel (LeadConnector API v2): SMS + contact checks."""

from __future__ import annotations

from typing import Any

import httpx

from .base import ApiError, HttpClient, json_or_empty

BASE = "https://services.leadconnectorhq.com"
V_CONTACTS = "2021-07-28"
V_CONVERSATIONS = "2021-04-15"


class GhlClient(HttpClient):
    service = "ghl"

    def __init__(self, token: str, location_id: str, *, transport: httpx.BaseTransport | None = None, **kw: Any):
        super().__init__(BASE, headers={"Authorization": f"Bearer {token}"}, transport=transport,
                         min_interval_s=0.12, **kw)
        self.location_id = location_id

    # ---------- reads ----------
    def find_contact(self, *, phone: str | None = None, email: str | None = None) -> dict[str, Any] | None:
        params: dict[str, Any] = {"locationId": self.location_id}
        if phone:
            params["number"] = phone
        elif email:
            params["email"] = email
        else:
            return None
        r = self.read("GET", "/contacts/search/duplicate", params=params, headers={"Version": V_CONTACTS})
        if r.status_code == 404:
            return None
        data = json_or_empty(r)
        c = data.get("contact") if isinstance(data, dict) else None
        return c or None

    def recent_messages(self, contact_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Messages of the contact's newest conversation (unsorted as returned; callers sort by dateAdded)."""
        r = self.read("GET", "/conversations/search", params={
            "locationId": self.location_id, "contactId": contact_id, "limit": 5},
            headers={"Version": V_CONVERSATIONS})
        convs = (json_or_empty(r) or {}).get("conversations") or []
        if not convs:
            return []
        newest = max(convs, key=lambda c: c.get("lastMessageDate") or 0)
        r = self.read("GET", f"/conversations/{newest['id']}/messages", params={"limit": limit},
                      headers={"Version": V_CONVERSATIONS})
        body = json_or_empty(r) or {}
        msgs = body.get("messages") or {}
        if isinstance(msgs, dict):
            msgs = msgs.get("messages") or []
        if not isinstance(msgs, list):
            raise ApiError(self.service, r.status_code, "unexpected messages shape")
        return msgs

    # ---------- writes (live only) ----------
    def upsert_contact(self, *, phone: str, first_name: str | None = None) -> dict[str, Any]:
        """Send only the phone (plus firstName for a NEW contact), so existing contacts are never changed."""
        body: dict[str, Any] = {"locationId": self.location_id, "phone": phone, "source": "Acuity (salon rebooking)"}
        if first_name:
            body["firstName"] = first_name
        r = self.write("POST", "/contacts/upsert", json=body, headers={"Version": V_CONTACTS})
        data = json_or_empty(r) or {}
        c = data.get("contact") or {}
        if not c.get("id"):
            raise ApiError(self.service, r.status_code, "upsert returned no contact id")
        return c

    def send_sms(self, *, contact_id: str, message: str) -> dict[str, Any]:
        """SEND. No retry, ever."""
        r = self.send("POST", "/conversations/messages", json={"type": "SMS", "contactId": contact_id,
                                                               "message": message},
                      headers={"Version": V_CONVERSATIONS})
        return json_or_empty(r) or {}

    def add_tags(self, *, contact_id: str, tags: list[str]) -> None:
        self.write("POST", f"/contacts/{contact_id}/tags", json={"tags": tags}, headers={"Version": V_CONTACTS})

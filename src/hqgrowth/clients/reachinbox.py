"""ReachInbox: one email = (find lead -> delete if found, wait 5 s) -> add lead with subject/body variables."""

from __future__ import annotations

import html
import re
import time
from typing import Any, Callable

import httpx

from .base import HttpClient, json_or_empty

BASE = "https://api.reachinbox.ai/api/v1"
_URL = re.compile(r"https?://[^\s<>\"']+")


def text_to_html(text: str) -> str:
    """Escape & < > ", blank line -> <p>, single newline -> <br>, URLs -> <a href> (04, 07)."""
    paras = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    out = []
    for p in paras:
        lines = [_link(html.escape(line.strip(), quote=True)) for line in p.split("\n")]
        out.append("<p>" + "<br>".join(lines) + "</p>")
    return "".join(out)


def _link(escaped: str) -> str:
    def rep(m: re.Match[str]) -> str:
        url = m.group(0)
        trail = ""
        while url and url[-1] in ".,;:!?)":
            trail = url[-1] + trail
            url = url[:-1]
        return f'<a href="{url}">{url}</a>{trail}'

    return _URL.sub(rep, escaped)


class ReachInboxClient(HttpClient):
    service = "reachinbox"

    def __init__(self, api_key: str, *, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep, **kw: Any):
        super().__init__(BASE, headers={"Authorization": f"Bearer {api_key}"}, transport=transport,
                         min_interval_s=0.25, sleep=sleep, **kw)

    def find_lead(self, campaign_id: str, email: str) -> str | int | None:
        r = self.read("GET", "/leads/details", params={"campaignId": campaign_id, "email": email})
        if r.status_code == 404:
            return None
        data = json_or_empty(r) or {}
        d = data.get("data") if isinstance(data, dict) else None
        if isinstance(d, list):
            d = d[0] if d else None
        if isinstance(d, dict):
            return d.get("id") or d.get("leadId") or d.get("lead_id")
        return None

    def delete_lead(self, campaign_id: str, lead_id: str | int) -> None:
        self.write("POST", "/leads/action", json={"campaignId": int(campaign_id), "action": "delete",
                                                  "includeLeadIds": [lead_id]})

    def add_lead(self, *, campaign_id: str, email: str, first_name: str | None, subject: str, body_html: str) -> dict:
        """SEND. No retry, ever."""
        r = self.send("POST", "/leads/add", json={
            "campaignId": int(campaign_id),
            "leads": [{"email": email, "firstName": first_name or "", "subject": subject, "body": body_html}],
            "newCoreVariables": ["subject", "body"],
        })
        return json_or_empty(r) or {}

    def send_email(self, *, campaign_id: str, email: str, first_name: str | None, subject: str,
                   body_html: str) -> dict[str, Any]:
        """The verified 3-step sequence. Only the final add is a send."""
        lead = self.find_lead(campaign_id, email)
        if lead is not None:
            self.delete_lead(campaign_id, lead)
            self._sleep(5)
        return self.add_lead(campaign_id=campaign_id, email=email, first_name=first_name, subject=subject,
                             body_html=body_html)

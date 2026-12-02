"""Shopify Admin GraphQL (read only): marketing consent and discount-code status."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .base import ApiError, HttpClient, json_or_empty

API_VERSION = "2026-10"

CONSENT_QUERY = """query($q: String!) { customers(first: 1, query: $q) { nodes { id firstName
  defaultPhoneNumber { smsMarketingConsent { state } } defaultEmailAddress { marketingState } } } }"""

CODE_QUERY = """query($c: String!) { codeDiscountNodeByCode(code: $c) { id codeDiscount {
  ... on DiscountCodeBasic { title status startsAt endsAt }
  ... on DiscountCodeBxgy { title status startsAt endsAt }
  ... on DiscountCodeFreeShipping { title status startsAt endsAt } } } }"""


class ShopifyClient(HttpClient):
    service = "shopify"

    def __init__(self, domain: str, client_id: str, client_secret: str, *,
                 transport: httpx.BaseTransport | None = None, **kw: Any):
        super().__init__(f"https://{domain}", transport=transport, min_interval_s=0.2, **kw)
        self._cid = client_id
        self._secret = client_secret
        self._token: str | None = None
        self._token_until = 0.0

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_until:
            return self._token
        r = self.read("POST", "/admin/oauth/access_token", json={
            "client_id": self._cid, "client_secret": self._secret, "grant_type": "client_credentials"})
        data = json_or_empty(r) or {}
        tok = data.get("access_token")
        if not tok:
            raise ApiError(self.service, r.status_code, "no access token in response")
        self._token = tok
        self._token_until = time.time() + max(int(data.get("expires_in") or 3600) - 3600, 60)
        return tok

    def _gql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        r = self.read("POST", f"/admin/api/{API_VERSION}/graphql.json", json={"query": query, "variables": variables},
                      headers={"X-Shopify-Access-Token": self._access_token()})
        data = json_or_empty(r) or {}
        if data.get("errors"):
            raise ApiError(self.service, r.status_code, "graphql errors")
        return data.get("data") or {}

    def consent(self, *, phone: str | None = None, email: str | None = None) -> dict[str, str | None] | None:
        """{'sms': state, 'email': state} or None when no customer is found (= unknown, allowed: D2)."""
        q = f"phone:{phone}" if phone else (f"email:{email}" if email else None)
        if not q:
            return None
        nodes = ((self._gql(CONSENT_QUERY, {"q": q}).get("customers") or {}).get("nodes")) or []
        if not nodes and phone and email:
            nodes = ((self._gql(CONSENT_QUERY, {"q": f"email:{email}"}).get("customers") or {}).get("nodes")) or []
        if not nodes:
            return None
        n = nodes[0]
        sms = (((n.get("defaultPhoneNumber") or {}).get("smsMarketingConsent")) or {}).get("state")
        em = (n.get("defaultEmailAddress") or {}).get("marketingState")
        return {"sms": sms, "email": em}

    def discount_code(self, code: str) -> dict[str, Any] | None:
        node = self._gql(CODE_QUERY, {"c": code}).get("codeDiscountNodeByCode")
        if not node:
            return None
        return node.get("codeDiscount") or {}


def code_usable(info: dict[str, Any] | None, send_day: datetime) -> bool:
    """Usable only if it exists, status ACTIVE, and endsAt is null or after the send day + 7 days (04)."""
    if not info or str(info.get("status") or "").upper() != "ACTIVE":
        return False
    ends = info.get("endsAt")
    if not ends:
        return True
    try:
        end = datetime.fromisoformat(str(ends).replace("Z", "+00:00"))
    except ValueError:
        return False
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end > send_day + timedelta(days=7)

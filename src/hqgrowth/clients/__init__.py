"""Thin, typed API clients (04). Reads retry; sends never retry."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from .base import ApiError, SendTimeout


@dataclass
class Apis:
    acuity: Any
    ghl: Any
    reachinbox: Any
    shopify: Any
    fake: bool = False

    def close(self) -> None:
        for c in (self.acuity, self.ghl, self.reachinbox, self.shopify):
            close = getattr(c, "close", None)
            if close:
                close()


def build_real() -> Apis:
    """Real clients from env. A client whose credentials are missing is None (its reads then fail -> postpone)."""
    from .acuity import AcuityClient
    from .ghl import GhlClient
    from .reachinbox import ReachInboxClient
    from .shopify import ShopifyClient

    e = os.environ.get
    acuity = AcuityClient(e("ACUITY_USER_ID", ""), e("ACUITY_API_KEY", "")) if e("ACUITY_API_KEY") else None
    ghl = GhlClient(e("GHL_TOKEN", ""), e("GHL_LOCATION_ID", "")) if e("GHL_TOKEN") else None
    ri = ReachInboxClient(e("REACHINBOX_API_KEY", "")) if e("REACHINBOX_API_KEY") else None
    shop = (ShopifyClient(e("SHOPIFY_STORE_DOMAIN", ""), e("SHOPIFY_CLIENT_ID", ""), e("SHOPIFY_CLIENT_SECRET", ""))
            if e("SHOPIFY_CLIENT_SECRET") else None)
    return Apis(acuity, ghl, ri, shop, fake=False)


__all__ = ["Apis", "ApiError", "SendTimeout", "build_real"]

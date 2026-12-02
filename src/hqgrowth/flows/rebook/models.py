"""Plain data objects used by the pure flow logic (sync, segment, plan, facts). DB rows map onto these."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any


@dataclass
class CatalogEntry:
    appt_type_id: int
    name: str
    display_name: str
    category: str | None
    price: Decimal | None
    duration_min: int | None
    active: bool
    private: bool
    family: str | None
    link: str
    description: str | None = None

    @property
    def bookable(self) -> bool:
        return self.active and not self.private and self.family is not None

    @property
    def price_text(self) -> str:
        if self.price is None:
            return ""
        p = Decimal(self.price)
        return f"${p:,.0f}" if p == p.to_integral_value() else f"${p:,.2f}"


@dataclass
class Visit:
    appt_id: int
    client_key: str | None
    appt_type_id: int | None
    type_name: str | None
    family: str | None
    starts_at: datetime
    booked_at: datetime | None
    price: Decimal | None
    status: str                    # completed | upcoming | canceled | no_show
    labels: list[str] = field(default_factory=list)
    first_name: str | None = None  # cleaned
    phone_e164: str | None = None
    phone_is_us: bool = False
    email: str | None = None
    canceled_at: datetime | None = None


@dataclass
class Client:
    client_key: str
    first_name: str | None = None
    phone_e164: str | None = None
    phone_is_us: bool = False
    email: str | None = None
    first_visit_at: datetime | None = None
    last_visit_at: datetime | None = None
    last_visit_appt_id: int | None = None
    last_type_id: int | None = None
    last_type_name: str | None = None
    last_family: str | None = None
    visits_12m: int = 0
    spend_12m: Decimal = Decimal(0)
    families_12m: list[str] = field(default_factory=list)
    types_12m: list[int] = field(default_factory=list)
    next_booking_at: datetime | None = None
    last_canceled_at: datetime | None = None
    last_no_show_at: datetime | None = None
    excluded: bool = False
    excluded_reason: str | None = None
    sms_state: str = "unknown"
    email_state: str = "unknown"
    shopify_sms_consent: str | None = None
    shopify_email_consent: str | None = None
    consent_checked_at: datetime | None = None
    ghl_contact_id: str | None = None
    flow_status: str = "eligible"
    rest_until: datetime | None = None
    dormant_until: datetime | None = None
    last_message_at: datetime | None = None
    last_featured_at: datetime | None = None
    updated_at: datetime | None = None
    # completed visits (newest first) for stage-service resolution; not a DB column
    history: list[Visit] = field(default_factory=list)

    @staticmethod
    def from_row(r: dict[str, Any]) -> "Client":
        c = Client(client_key=r["client_key"])
        for k in c.__dataclass_fields__:
            if k in r and k != "history":
                setattr(c, k, r[k])
        c.families_12m = list(r.get("families_12m") or [])
        c.spend_12m = Decimal(r.get("spend_12m") or 0)
        c.phone_is_us = bool(c.phone_e164 and c.phone_e164.startswith("+1") and len(c.phone_e164) == 12)
        return c


@dataclass
class CycleHistory:
    """What the planner needs from a client's past cycles (in the current mode)."""

    has_active: bool = False
    last_ended_at: datetime | None = None
    last_end_status: str | None = None
    last_winback_at: datetime | None = None
    last_featured_at: datetime | None = None
    unbooked_180d: int = 0
    last_discarded_at: datetime | None = None
    last_no_response_end: datetime | None = None

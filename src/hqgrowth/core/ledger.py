"""Shared send ledger (03 'Shared ledger row').

- One ``public.ig_followup_sends`` row per LIVE SMS, address = SHA-256 hex of the E.164 phone, so the
  maintenance flow and the IG follow-ups count our texts. contact_id = '<flow>:<client_key>'.
- Emails are NEVER written there (the IG follow-up writer would read it as "already contacted").
"""

from __future__ import annotations

from typing import Any

LEDGER_SQL = """
INSERT INTO public.ig_followup_sends (contact_id, channel, address)
VALUES (%(contact_id)s, 'sms', encode(sha256(convert_to(%(phone)s::text, 'UTF8')), 'hex'))
"""


def record_sms(conn: Any, *, flow_key: str, client_key: str, phone_e164: str) -> None:
    if not phone_e164:
        raise ValueError("phone required for the SMS ledger")
    with conn.cursor() as cur:
        cur.execute(LEDGER_SQL, {"contact_id": f"{flow_key}:{client_key}", "phone": phone_e164})


def record_email(*_: Any, **__: Any) -> None:  # pragma: no cover - documented no-op
    """Emails are recorded in the flow's own messages table only (see module docstring)."""
    return None

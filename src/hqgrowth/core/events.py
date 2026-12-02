"""ops.events / ops.trace writers. Always ON CONFLICT (dedupe_key) DO NOTHING.

Titles use the first name only (never a phone or email) and stay under 120 characters.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

LA = ZoneInfo("America/Los_Angeles")

EVENT_SQL = """
INSERT INTO ops.events (flow_key, kind, code, severity, subject_type, subject_id, title, body, data,
                        needs_action, dedupe_key)
VALUES (%(flow_key)s, %(kind)s, %(code)s, %(severity)s, %(subject_type)s, %(subject_id)s, %(title)s, %(body)s,
        %(data)s, %(needs_action)s, %(dedupe_key)s)
ON CONFLICT (dedupe_key) DO NOTHING
"""

DATA_KEYS = ("variant", "cycle_type", "service", "touch", "channels", "reason", "checks", "run_id")


def la_date(dt: datetime) -> str:
    return dt.astimezone(LA).date().isoformat()


def emit(conn: Any, *, flow_key: str, kind: str, code: str, title: str, dedupe_key: str,
         severity: str = "info", subject_type: str | None = None, subject_id: str | None = None,
         body: str | None = None, data: dict[str, Any] | None = None, needs_action: bool = False) -> bool:
    """Insert one event; returns True if it was new."""
    payload = {k: None for k in DATA_KEYS}
    payload["checks"] = {}
    payload.update(data or {})
    with conn.cursor() as cur:
        cur.execute(EVENT_SQL, {
            "flow_key": flow_key, "kind": kind, "code": code, "severity": severity,
            "subject_type": subject_type, "subject_id": subject_id, "title": title[:119], "body": body,
            "data": Jsonb(_clean(payload)), "needs_action": needs_action, "dedupe_key": dedupe_key,
        })
        return cur.rowcount == 1


def resolve(conn: Any, *, dedupe_key: str, by: str, note: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE ops.events SET resolved_at = now(), resolved_by = %s, resolution_note = %s "
            "WHERE dedupe_key = %s AND resolved_at IS NULL", (by, note, dedupe_key))


def trace(conn: Any, *, enabled: bool, flow_key: str, step: str, subject_id: str | None,
          data: dict[str, Any] | None = None) -> None:
    """ops.trace row. Off by default (TRACE_ENABLED): the pack does not give ops.trace's columns."""
    if not enabled:
        return
    with conn.cursor() as cur:
        cur.execute("INSERT INTO ops.trace (flow_key, step, subject_id, data) VALUES (%s, %s, %s, %s)",
                    (flow_key, step, subject_id, Jsonb(_clean(data or {}))))


def _clean(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_clean(x) for x in v]
    if hasattr(v, "__float__") and not isinstance(v, (int, float, bool)):
        return float(v)
    return v

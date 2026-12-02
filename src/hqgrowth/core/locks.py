"""Postgres advisory locks so two jobs never overlap.

Each job takes its own lock; plan, send and track also share the 'pipeline' lock, so `send` never overlaps
`plan` (02). Locks are session-level on a dedicated connection and released when the block ends.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from typing import Any, Iterator

PIPELINE_JOBS = {"plan", "send", "track"}


def lock_id(name: str) -> int:
    h = hashlib.sha256(f"hq-growth:{name}".encode()).digest()
    return int.from_bytes(h[:8], "big", signed=True)


@contextmanager
def advisory(conn: Any, names: list[str]) -> Iterator[bool]:
    """Try to take every lock in ``names``. Yields True if all were taken (released on exit), else False."""
    taken: list[int] = []
    ok = True
    try:
        with conn.cursor() as cur:
            for n in names:
                lid = lock_id(n)
                cur.execute("SELECT pg_try_advisory_lock(%s) AS ok", (lid,))
                row = cur.fetchone()
                got = row["ok"] if isinstance(row, dict) else row[0]
                if not got:
                    ok = False
                    break
                taken.append(lid)
        yield ok
    finally:
        with conn.cursor() as cur:
            for lid in reversed(taken):
                cur.execute("SELECT pg_advisory_unlock(%s)", (lid,))


def locks_for(job: str) -> list[str]:
    return ["pipeline", job] if job in PIPELINE_JOBS else [job]

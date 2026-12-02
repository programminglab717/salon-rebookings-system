"""Send days / send window, in Los Angeles time. Nothing is ever sent outside 09:00-20:00 LA (hard limit)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..settings import DAY_NAMES

LA = ZoneInfo("America/Los_Angeles")


def in_window(now: datetime, s: Any) -> bool:
    la = now.astimezone(LA)
    if DAY_NAMES[la.weekday()] not in s.SEND_DAYS:
        return False
    t = la.time()
    return s.send_start_effective <= t < s.send_end_effective


def is_send_day(now: datetime, s: Any) -> bool:
    return DAY_NAMES[now.astimezone(LA).weekday()] in s.SEND_DAYS


def next_window_start(now: datetime, s: Any) -> datetime:
    """``now`` if inside a send window, else the start of the next one."""
    la = now.astimezone(LA)
    st, en = s.send_start_effective, s.send_end_effective
    for add in range(0, 15):
        d = (la + timedelta(days=add)).date()
        if DAY_NAMES[d.weekday()] not in s.SEND_DAYS:
            continue
        start = datetime(d.year, d.month, d.day, st.hour, st.minute, tzinfo=LA)
        end = datetime(d.year, d.month, d.day, en.hour, en.minute, tzinfo=LA)
        if add == 0:
            if la < start:
                return start
            if la < end:
                return now
            continue
        return start
    return now + timedelta(days=365)  # no send days configured: effectively never

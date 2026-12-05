"""Windows host clock can use any timezone. Exchange calendar bounds are UTC."""

from datetime import datetime, time, timedelta
from functools import lru_cache
import os
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


@lru_cache(maxsize=8)
def exchange_windows(day, exchange):
    import pandas_market_calendars as calendars

    cal = calendars.get_calendar(exchange)
    table = cal.schedule(day - timedelta(days=1), day + timedelta(days=2))
    return [
        (
            idx.date(),
            row.market_open.timestamp(),
            row.market_close.timestamp(),
            [
                (row[a].timestamp(), row[b].timestamp())
                for a, b in [("break_start", "break_end")]
                if a in row and b in row and row[a] == row[a] and row[b] == row[b]
            ],
        )
        for idx, row in table.iterrows()
    ]


def active(stamp, mode, start="07:00", stop="16:15"):
    local = datetime.fromtimestamp(stamp, ET)
    if mode not in ("full", "premarket", "custom"):
        raise ValueError("Invalid schedule mode")
    if mode == "premarket":
        for day, _, closed, _ in exchange_windows(local.date(), "NYSE"):
            begin = datetime.combine(day, time(7), ET).timestamp()
            if begin <= stamp < closed + 900:
                return True
        return False
    for _, opened, closed, breaks in exchange_windows(local.date(), "CME_Equity"):
        if opened <= stamp < closed and not any(a <= stamp < b for a, b in breaks):
            if mode == "full":
                return True
            a, b = time.fromisoformat(start), time.fromisoformat(stop)
            t = local.time()
            return a <= t < b if a < b else (t >= a or t < b)
    return False


def current(stamp):
    return active(
        stamp,
        os.getenv("QD_SCHEDULE", "full"),
        os.getenv("QD_START_ET", "07:00"),
        os.getenv("QD_STOP_ET", "16:15"),
    )

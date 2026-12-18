"""Equity index futures paper clock. Store the ending ET trade date and UTC instants."""
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
HOURS = "MES / MNQ · Sun–Fri · 6 PM to 5 PM ET · Daily break 5–6 PM · Holiday hours vary"


@lru_cache(maxsize=1)
def calendar():
    import exchange_calendars as xc
    return xc.get_calendar("CMES", end=(datetime.now(UTC).date()+timedelta(days=3*366)).isoformat())


@lru_cache(maxsize=64)
def bounds(day):
    cal = calendar()
    if day.weekday() >= 5 or not cal.is_session(str(day)):
        return None
    # Generic CMES includes the maintenance hour in some calendar versions.
    evening = datetime.combine(day-timedelta(days=1), time(18), ET).astimezone(UTC)
    afternoon = datetime.combine(day, time(17), ET).astimezone(UTC)
    opened = max(evening, cal.session_open(str(day)).to_pydatetime())
    closed = min(afternoon, cal.session_close(str(day)).to_pydatetime())
    if not evening <= opened < closed <= afternoon:
        raise ValueError("invalid futures schedule")
    return opened, closed


def window(now):
    if now.tzinfo is None:
        raise ValueError("timezone required")
    local = now.astimezone(ET)
    day = local.date() + timedelta(days=int(local.hour >= 18))
    times = bounds(day)
    if not times:
        return None
    opened, closed = times
    return (day, opened, closed) if opened <= now < closed + timedelta(minutes=30) else None


def phase(now):
    try:
        current = window(now)
    except Exception:
        return "Schedule unavailable"
    if not current or now >= current[2]:
        return "Closed"
    local = now.astimezone(ET)
    period = "Overnight" if local.hour >= 18 or local.time() < time(9, 30) else "Daytime"
    return f"{period} · closes {current[2].astimezone(ET):%H:%M} ET"

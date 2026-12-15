"""Pure breakout rules shared by the live paper producer and read-only replay."""
from datetime import timedelta
import os
from statistics import median

from chart_match import HORIZON, WINDOWS
from kli_review import valid_bar
from market_session import rth_bounds
from terminal_data import numeric, time_or_none

NAME = "Chart Match Breakout"
MIN_DAYS = 3
MAX_DEBIT = 3000
MINUTE = timedelta(minutes=1)


def entries_enabled():
    """New reservations and fills can pause without stopping management of open positions."""
    return os.getenv("QD_CHART_MATCH_PAPER_ENTRIES", "true").strip().lower() in ("true", "1", "yes")


def wait(reason, **evidence):
    return dict(status="WAIT", direction=0, reason=reason, **evidence)


def _paths(rows, day):
    """Only earlier, unique sessions with both measured endpoints can vote."""
    values, seen = {}, set()
    for row in rows:
        date = row["day"]
        if date in seen:
            values.pop(date, None)
            continue
        seen.add(date)
        path = row.get("forward") or []
        if date < day and len(path) == HORIZON+1 and path[0] == 0:
            pair = {h: numeric(path[h]) for h in (5,HORIZON)}
            if None not in pair.values():
                values[date] = pair
    return values


def assess(day, prefix, one, three):
    """Evaluate a single as-of close. Never inspect the reference's forward path."""
    bounds = rth_bounds(day)
    minute = len(prefix)
    if not bounds or minute < 30:
        return wait("Collecting 30 completed minutes for the 3m chart.")
    end = bounds[0] + minute*MINUTE
    if end + HORIZON*MINUTE > bounds[1]:
        return wait("Fewer than 15 minutes remain in this session.")
    for i, bar in enumerate(prefix[-4:]):
        if (not valid_bar(bar) or bar.get("forming") or bar.get("closed") is False
                or time_or_none(bar.get("time_utc")) != end-(4-i)*MINUTE):
            return wait("Waiting for four consecutive completed candles.")
    for interval, result in ((1,one),(3,three)):
        current = result.get("current") or {}
        if (current.get("day") != day or current.get("minute") != minute
                or len(current.get("path", [])) != WINDOWS[interval]):
            return wait(result.get("reason") or "Waiting for aligned 1m and 3m charts.")
    # Use paired dates, even when the two charts choose different times on a day.
    matches = {1:_paths(one["matches"],day), 3:_paths(three["matches"],day)}
    same = _paths(one["baseline"],day)
    other = _paths(three["baseline"],day)
    days = sorted(d for d in same.keys() & matches[1].keys() & matches[3].keys()
                  if same[d] == other.get(d))
    count = len(days)
    stats = dict(days=days, n=count, checks=[])
    if count < MIN_DAYS:
        return wait(f"Only {count} prior sessions qualify on both charts and at the same clock time. "
                    f"Need at least {MIN_DAYS}.", **stats)
    for interval, group in matches.items():
        for horizon in (5, HORIZON):
            returns = [group[d][horizon] for d in days]
            delta = [group[d][horizon]-same[d][horizon] for d in days]
            stats["checks"].append(dict(interval=interval, horizon=horizon,
                higher=sum(x>0 for x in returns), lower=sum(x<0 for x in returns),
                median=median(returns), difference=median(delta)))
    side = next((s for s in (1,-1) if all(
        3*c["higher" if s==1 else "lower"] >= 2*count for c in stats["checks"])), 0)
    if not side:
        return wait("The two charts lack a two-thirds majority in one direction at both 5 and 15 minutes.", **stats)
    if any(c["difference"]*side <= 0 for c in stats["checks"]):
        return wait("Matched moves do not consistently beat the same-time comparison in that direction.", **stats)
    trends = [numeric(r["current"]["features"].get("regime")) for r in (one, three)]
    if trends[0] is None or trends[0] != trends[1] or side*trends[0] <= 0:
        return wait("The last four completed 5m candles do not confirm the historical direction.", **stats)
    high = max(b["high"] for b in prefix[-4:-1])
    low = min(b["low"] for b in prefix[-4:-1])
    close = prefix[-1]["close"]
    if high <= low:
        return wait("The prior three candles have no measurable range.", **stats)
    trigger, invalid = (high, low) if side==1 else (low, high)
    if side*(close-invalid) <= 0:
        return wait("Price reached the opposite edge of the prior three-minute range.", **stats)
    broken = side*(close-trigger) > 0
    crossing = "above" if side==1 else "below"
    reason = (f"The completed 1m candle closed {crossing} the prior three-minute range."
              if broken else f"Waiting for a 1m close {crossing} the prior three-minute range.")
    return dict(status="CONFIRMED" if broken else "WATCH", direction=side, reason=reason,
                trigger=trigger, invalidation=invalid, close=close, **stats)

"""Read-only daily analog study. The horizon starts after the last completed cash close."""
from copy import deepcopy
from functools import lru_cache
from math import ceil, fsum, sqrt

from contract_sources import clean_broker_record
from data_utils import DataError
from market_session import ET, active_session, calendar, rth_bounds
from terminal_data import positive, time_or_none

NO_DATE = "No estimate"
MIN_MATCHES = 20
MIN_HITS = 8
MIN_OTHER = 20


def _empty(reason, **extra):
    side = dict(window=NO_DATE, detail=reason, hits=0, baseline_hits=0, counts=[0, 0, 0])
    return dict(available=False, reason=reason, n=0, matches=0, trials=0, asof=None,
                horizon="Unavailable", crash=side, rally=deepcopy(side)) | extra


@lru_cache(maxsize=32)
def _sessions(last):
    cal = calendar()
    # Anchor the three-session grid to a fixed NYSE session, independent of cache length.
    index = cal.sessions.get_loc(str(last))
    phase = (index - cal.sessions.get_loc("2010-01-04")) % 3
    days = tuple(t.date() for t in cal.sessions[max(0, index-365):index+1])
    future = tuple(t.date() for t in cal.sessions[index+1:index+4])
    return days, future, phase


def _dates(days):
    different_years = days[0].year != days[-1].year
    return " · ".join(f"{d:%b} {d.day}" + (f", {d.year}" if different_years else "")
                      for d in days) + ("" if different_years else f", {days[-1].year}")


def _condition(bars, i):
    # Each input is (high, low, close). Ranges are normalized by the previous close.
    ranges = [(bars[j][0] - bars[j][1]) / bars[j-1][2] for j in range(i-19, i+1)]
    return bars[i][2] >= bars[i-5][2], fsum(ranges[-5:]) * 4 > fsum(ranges)


def _lower(hits, n):
    # Wilson lower endpoint used as a conservative display filter, not calibrated odds.
    p, z = hits / n, 1.96
    return (p + z*z/(2*n) - z*sqrt((p*(1-p) + z*z/(4*n))/n)) / (1 + z*z/n)


def _side(values, matched, future):
    trials, n = len(values), len(matched)
    baseline, hits = sum(bool(v) for v in values), sum(bool(v) for v in matched)
    counts = [matched.count(j) for j in (1, 2, 3)]
    window = NO_DATE
    if n < MIN_MATCHES or trials-n < MIN_OTHER or hits < MIN_HITS:
        note = "Too few matches, other periods or touches."
    elif _lower(hits, n) <= baseline/trials:
        note = "No clear lift over the baseline."
    else:
        days = sorted(v for v in matched if v)
        lo, hi = days[ceil(.25*hits)-1], days[ceil(.75*hits)-1]
        window = _dates(future[lo-1:hi])
        note = "Middle half of first-touch times, conditional on a touch."
    detail = (f"{hits}/{n} matches" if n else "No matches") + f" · {baseline}/{trials} baseline. {note}"
    return dict(window=window, detail=detail, hits=hits, baseline_hits=baseline, counts=counts)


@lru_cache(maxsize=48)
def _study(last, bars):
    _, future, phase = _sessions(last)
    condition = _condition(bars, len(bars)-1)
    all_events, matches = [], []
    # Outcome windows are disjoint. A date gets one vote regardless of repeated touches.
    for i in range(len(bars)-4-phase, 19, -3):
        price = bars[i][2]
        following = bars[i+1:i+4]
        down = next((j for j, (_, low, _) in enumerate(following, 1) if low <= price*.98), 0)
        up = next((j for j, (high, _, _) in enumerate(following, 1) if high >= price*1.02), 0)
        all_events.append((down, up))
        if _condition(bars, i) == condition:
            matches.append((down, up))

    def side(index):
        return _side([e[index] for e in all_events], [e[index] for e in matches], future)

    trend, wide = condition
    label = ("Flat or up" if trend else "Down") + " over 5 sessions · 5-session range " + (
        "above" if wide else "at or below") + " the 20-session average"
    price = bars[-1][2]
    backdrop = (f"5 sessions {price/bars[-6][2]-1:+.2%} · 20 sessions {price/bars[-21][2]-1:+.2%}")
    levels = f"{last} · High {bars[-1][0]:,.2f} · Low {bars[-1][1]:,.2f} · Close {price:,.2f}"
    return dict(available=True, reason="", asof=str(last), reference=price,
                backdrop=backdrop, levels=levels,
                horizon=_dates(future), n=len(bars), condition=label, trials=len(all_events),
                matches=len(matches), crash=side(0), rally=side(1))


def _validated(rows, ticker, last, received):
    calendar_days, _, _ = _sessions(last)
    by_day = {}
    for row in rows:
        stamp = time_or_none(row.get("time_utc")) if isinstance(row, dict) else None
        if not stamp:
            return ()
        # Same UTC date convention as terminal_data.price_bars(daily=True).
        day = stamp.date()
        if day > last or day < calendar_days[0]:
            continue
        if (stamp > received or not clean_broker_record(row, "Schwab") or row.get("symbol", ticker) != ticker
                or row.get("closed") is not True or row.get("forming") or day in by_day):
            return ()
        o, h, l, c = [positive(row.get(k)) for k in ("open", "high", "low", "close")]
        if not all((o, h, l, c)) or not l <= min(o, c) <= max(o, c) <= h:
            return ()
        by_day[day] = h, l, c
    # Keep only a continuous tail. Never let missing sessions alter a first-hit date.
    result = []
    for day in reversed(calendar_days):
        if day not in by_day:
            break
        result.append(by_day[day])
    return tuple(reversed(result))


def outlook(ctx):
    """Do not query a retired provider, consume preview candles or project a stale date."""
    if ctx.preview or ctx.paused:
        return _empty("Daily estimates are off in preview or paused mode.")
    try:
        now = ctx.now
        last = active_session(now)
        cal = calendar()
        if rth_bounds(last)[1] > now:
            last = cal.previous_session(str(last)).date()
        _, future, _ = _sessions(last)
        extra = dict(horizon=_dates(future), asof=str(last))
        if not getattr(ctx, "schwab_store", None):
            return _empty("Schwab daily history unavailable.", **extra)
        rows, feed = ctx.history(daily=True)
        snap = feed.snapshot
        if feed.error or not snap:
            return _empty("Waiting for Schwab daily history.", **extra)
        received = time_or_none(snap.received_at)
        if (not received or not rth_bounds(last)[1] <= received <= now
                or not clean_broker_record(snap.meta, "Schwab") or snap.meta.get("source") != "Schwab"
                or snap.meta.get("symbol") != ctx.ticker or not clean_broker_record(feed.obj, "Schwab")
                or feed.obj.get("symbol", ctx.ticker) != ctx.ticker or rows != feed.obj.get("candles")):
            return _empty("Daily history source or cutoff unverified.", **extra)
        bars = _validated(rows, ctx.ticker, last, received)
        if len(bars) < 26:
            return _empty("Need 26 consecutive daily bars through the latest close.", n=len(bars), **extra)
        result = deepcopy(_study(last, bars))
        if now.astimezone(ET).date() == future[0] and now >= rth_bounds(future[0])[0]:
            result["reason"] = "First session underway. Timing reflects the prior close."
        return result
    except (DataError, OSError, TypeError, ValueError, KeyError, AttributeError, IndexError):
        return _empty("Daily calendar or history unavailable.")

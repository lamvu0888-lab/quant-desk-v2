"""Causal intraday price evidence for the Market Warnings research view.

Scores are bounded points, not calibrated probabilities or order signals.
All levels and scales use only the session prefix ending at the reported close.
The same reducer serves a live snapshot and historical bar-by-bar replay.
"""
from datetime import timedelta
from math import sqrt

from market_session import rth_bounds
from terminal_data import numeric, positive, time_or_none

MINUTE = timedelta(minutes=1)
WARMUP = 15


def _unavailable(reason):
    return dict(available=False, reason=reason, through=None, price=None, crash=None, rally=None,
                reversal=None, expansion=None, drivers=[], pattern="Waiting for data")


def _clip(x):
    return min(1., max(0., x))


def _minutes(bars, start, end, asof):
    """Keep invalid slots empty. A missing minute invalidates subsequent session anchors."""
    slots = {}
    for row in bars:
        if not isinstance(row, dict):
            continue
        at = time_or_none(row.get("time_utc"))
        if not at or not start <= at < end or at.second or at.microsecond:
            continue
        if at in slots:
            slots[at] = None
            continue
        slots[at] = None
        if (row.get("forming") or row.get("closed") is False or row.get("stale")
                or row.get("delayed") or row.get("realtime") is False
                or row.get("delay_minutes") is not None and numeric(row["delay_minutes"]) != 0):
            continue
        received = time_or_none(row.get("received_at"))
        if row.get("received_at") is not None and (not received or received < at+MINUTE or received > asof):
            continue
        o, h, l, c = [positive(row.get(k)) for k in ("open", "high", "low", "close")]
        if None in (o, h, l, c) or not l <= min(o, c) <= max(o, c) <= h:
            continue
        slots[at] = (o, h, l, c, numeric(row.get("volume")), row.get("symbol"), received)
    return slots


def _snapshot(through, prices, highs, lows, returns, anchor, label):
    # Price changes use basis points. A quiet baseline must not turn a few
    # ticks into a major alert, so every volatility scale has an absolute floor.
    last = prices[-1]
    moves = [10000*(last/prices[-1-n]-1) for n in (3, 5, 15)]
    earlier = returns[-35:-5]
    base = sqrt(sum(r*r for r in earlier)/len(earlier))
    recent = sqrt(sum(r*r for r in returns[-5:])/5)
    expansion = _clip(.6*recent/12 + .4*(recent/max(4, base)-1))
    gap = 10000*(last/anchor-1)
    top, bottom = max(highs[:15]), min(lows[:15])
    high5, low5 = max(highs[-6:-1]), min(lows[-6:-1])
    # Measure the leg into an extreme *before* the latest three minutes.
    # This avoids inferring the order of the high and low within a candle.
    prior = prices[-34:-3]
    high, low = max(prior), min(prior)
    retrace = min(_clip(10000*(high/prior[0]-1)/50), _clip(10000*(1-last/high)/45))
    rebound = min(_clip(10000*(1-low/prior[0])/50), _clip(10000*(last/low-1)/45))
    drivers = []

    def award(name, weight, down, up, detail):
        drivers.append(dict(name=name, weight=weight, crash=round(weight*_clip(down), 1),
                            rally=round(weight*_clip(up), 1), detail=detail))

    # Relative and absolute strength across overlapping horizons share one budget.
    scores = []
    for side in (-1, 1):
        scores.append(sum(_clip(side*move/max(floor, 2*base*sqrt(n)))
                          for move, floor, n in zip(moves, (30, 40, 85), (3, 5, 15)))/3)
    award("Price momentum", 30, *scores,
          " · ".join(f"{n}m {move/100:+.2f}%" for n, move in zip((3, 5, 15), moves)))
    scale = max(25, 3*base)
    award(label, 14, -gap/scale, gap/scale, f"{anchor:,.2f} · price {gap/100:+.2f}% from average")
    award("Range breaks", 16, .625*(last < low5)+.375*(last < bottom),
          .625*(last > high5)+.375*(last > top),
          f"Opening 15m {bottom:,.2f}–{top:,.2f} · prior 5m {low5:,.2f}–{high5:,.2f}")
    efficiency = sum(returns[-5:])/max(20, sum(abs(r) for r in returns[-5:]))
    award("Directional persistence", 16, -efficiency, efficiency,
          f"Five-minute net movement / path {efficiency:+.0%} · 20 bp minimum path")
    impulse = moves[1]/max(20, base*sqrt(5))
    award("Volatility expansion", 14, expansion*_clip(-impulse), expansion*_clip(impulse),
          f"One-minute RMS returns · last 5m {recent:.1f} bp · preceding {len(earlier)}m {base:.1f} bp")
    failed_up = retrace*_clip(-moves[0]/20)
    failed_down = rebound*_clip(moves[0]/20)
    award("Failed move", 10, failed_up, failed_down,
          f"Earlier closing range {low:,.2f}–{high:,.2f} · last 3m {moves[0]/100:+.2f}%")
    crash, rally = [round(sum(d[key] for d in drivers)) for key in ("crash", "rally")]
    if max(failed_up, failed_down) >= .55:
        pattern = "Failed rally" if failed_up > failed_down else "Failed selloff"
    elif max(crash, rally) < 40:
        pattern = "Volatility expansion" if expansion >= .7 else "Mixed or quiet"
    elif last > top or last < bottom:
        pattern = "Above opening range" if last > top else "Below opening range"
    else:
        pattern = "Downside pressure" if crash > rally else "Upside pressure"
    return dict(available=True, reason="", through=through.isoformat(), price=last, crash=crash, rally=rally,
                reversal=round(100*max(failed_down, failed_up)), expansion=round(100*expansion),
                drivers=drivers, pattern=pattern, anchor=anchor, anchor_label=label)


def _walk(bars, start, end, asof, history):
    slots = _minutes(bars, start, end, asof)
    symbols = set()
    prices, highs, lows, returns = [], [], [], []
    amount = volume = total = 0.
    volume_complete = True
    available_at = start
    for i in range((end-start)//MINUTE):
        at = start+i*MINUTE
        row = slots.get(at)
        if row is None:
            break
        o, h, l, c, v, symbol, received = row
        if symbol:
            symbols.add(str(symbol))
            if len(symbols) > 1:
                break
        if not prices:
            prices.append(o)
        returns.append(10000*(c/prices[-1]-1))
        prices.append(c)
        highs.append(h)
        lows.append(l)
        typical = (h+l+c)/3
        total += typical
        if v is None or v < 0:
            volume_complete = False
        elif volume_complete:
            amount += typical*v
            volume += v
        through = at+MINUTE
        if received:
            available_at = max(available_at, received)
        if i+1 < WARMUP or (not history and through != end):
            continue
        if history and available_at > through:
            # Replay cannot use a delayed observation at its nominal close.
            continue
        if volume_complete and volume:
            anchor, label = amount/volume, "Bar VWAP estimate"
        else:
            anchor, label = total/(i+1), "Time average · no complete volume"
        yield _snapshot(through, prices, highs, lows, returns, anchor, label)


def evaluate(bars, session, asof):
    """Return one snapshot through the latest completed NYSE minute."""
    bounds, now = rth_bounds(session), time_or_none(asof)
    if not bounds or not now:
        return _unavailable("No regular session or decision time")
    opened, closed = bounds
    end = min(now.replace(second=0, microsecond=0), closed)
    if end < opened+WARMUP*MINUTE:
        return _unavailable("Waiting for 15 completed minutes from the open")
    return next(_walk(bars, opened, end, now, False),
                _unavailable("Need uninterrupted, verified minutes from the open through the latest close"))


def replay(bars, session):
    """Historical close-by-close evidence. Never impute gaps or after-hours prices."""
    bounds = rth_bounds(session)
    if not bounds:
        return []
    opened, closed = bounds
    return list(_walk(bars, opened, closed, closed, True))

"""Closed-candle volume-profile and structure observations for shadow research.

Only the final two completed minutes test the frozen profile. The level that a
candle crossed is never calculated from that candle. A sweep is a price pattern,
not evidence of stop orders. This module has no broker, journal or order calls.
"""
from datetime import timedelta
from itertools import groupby
from statistics import median

from kli_levels import _full, _minutes
from market_session import calendar, rth_bounds
from structural_risk import buffered
from terminal_data import positive, time_or_none

MINUTE = timedelta(minutes=1)
TREND = {1: "Up", -1: "Down", 0: "Mixed"}


def _sessions(bars, previous_bounds, now, opened, end):
    """Do not infer yesterday's extremes from an incomplete prior session."""
    start, finish = previous_bounds
    rows, symbols = [], set()
    for row in bars:
        if not isinstance(row, dict):
            continue
        at = time_or_none(row.get("time_utc"))
        if not at or not (start <= at < finish or opened <= at < end):
            continue
        if row.get("received_at") is not None:
            received = time_or_none(row["received_at"])
            if not received or not at + MINUTE <= received <= now:
                continue
        if row.get("symbol"):
            symbols.add(str(row["symbol"]))
        rows.append(row)
    if len(symbols) > 1:
        return [], {}
    prices = _minutes(rows, next(iter(symbols), None), now)
    prior = _full(prices, start, finish)
    edges = {1: max(b["high"] for b in prior), -1: min(b["low"] for b in prior)} if prior else {}
    return [(t, prices[t]) for t in sorted(prices) if t >= opened], edges


def _structure(minutes, day_edges):
    """Confirm a pivot only after two right-hand closes. Reset at every gap."""
    events, tail = [], []
    for _, block in groupby(enumerate(minutes), key=lambda pair: pair[1][0] - pair[0]*MINUTE):
        tail = [item for _, item in block]
        pivots, swept, bias = {}, set(), 0
        for i, (start, bar) in enumerate(tail):
            close = bar["close"]
            stamp = (start + MINUTE).isoformat()
            for side, key in ((1, "high"), (-1, "low")):
                # Sweep of a high points down. A close above a high points up.
                swing = pivots.get(side)
                prior = day_edges.get(side)
                swept_here = set()
                for level, source in ((swing, "swing"), (prior, "prior session")):
                    if not level or side * (bar[key] - level) <= 0:
                        continue
                    if source == "prior session":
                        day_edges.pop(side)
                    elif side * (close - level) > 0:
                        events.append(dict(at=stamp, kind="CHoCH" if bias == -side else "BOS",
                                           side=side, price=level, source=source))
                        bias = side
                        pivots.pop(side)
                    if (side*(close-level) < 0 and side*(bar["open"]-level) <= 0
                            and level not in swept_here and (side, source) not in swept):
                        events.append(dict(at=stamp, kind="Sweep", side=-side, price=level,
                                           extreme=bar[key], source=source))
                        swept.add((side, source))
                        swept_here.add(level)
                if i >= 4:
                    center = tail[i-2][1][key]
                    if all(side*(center-tail[j][1][key]) > 0 for j in (i-4, i-3, i-1, i)):
                        pivots[side] = center
                        swept.discard((side, "swing"))
        # A gap can conceal an earlier break of the prior session reference.
        day_edges = {}
    return events, tail


def _frame(minutes, opened, width):
    """Aggregate only full session-aligned candles within a contiguous run."""
    start = (opened - minutes[0][0]) // MINUTE % width
    result = []
    for i in range(start, len(minutes)-width+1, width):
        bars = [b for _, b in minutes[i:i+width]]
        result.append(dict(high=max(b["high"] for b in bars), low=min(b["low"] for b in bars),
                           open=bars[0]["open"], close=bars[-1]["close"]))
    return result


def _direction(frame):
    a, b = frame[-2:]
    for side in (1, -1):
        if all(side*(b[key]-a[key]) > 0 for key in ("high", "low")):
            return side
    return 0


def _regime(fives, trend, poc):
    ranges = [max(b["high"], a["close"])-min(b["low"], a["close"]) for a, b in zip(fives, fives[1:])]
    atr = sum(ranges[-14:]) / len(ranges[-14:])
    if poc and len(fives) >= 4:
        values = [bar["close"]-poc for bar in fives[-5:]]
        if abs(values[-1]) <= atr*.25 and sum(a*b < 0 for a, b in zip(values, values[1:])) >= 2:
            return "Chop", atr
    if len(ranges) >= 4:
        base = median(ranges[-13:-1])
        if base > 0 and ranges[-1] >= 1.8*base:
            return "High volatility", atr
        if base > 0 and max(ranges[-2:]) <= .7*base:
            return "Compression", atr
    return {1: "Uptrend", -1: "Downtrend", 0: "Range"}[trend], atr


def _profile(raw, freeze):
    if not isinstance(raw, dict):
        return None
    if "through" in raw and time_or_none(raw["through"]) != freeze:
        return None
    val, poc, vah = (positive(raw.get(key)) for key in ("val", "poc", "vah"))
    if not val or not poc or not vah or not val <= poc <= vah or val == vah:
        return None
    result = dict(val=val, poc=poc, vah=vah)
    for key in ("nodes", "low_volume_nodes"):
        levels = raw.get(key, ())
        if not isinstance(levels, (list, tuple)) or any(positive(n) is None for n in levels):
            return None
        result[key] = list(map(float, levels))
    return result


def _ideas(rows, threes, events, profiles, regime, trend, atr, end):
    """Use the same tests with reversed inequalities for calls and puts."""
    before, test, last = rows[-3:]
    entry = last["close"]
    if entry == last["open"] or not atr:
        return [], "Waiting for a directional close and a nonzero 5m range."
    side = 1 if entry > last["open"] else -1
    high, low = ("high", "low") if side == 1 else ("low", "high")
    earlier, setup = threes[-2:]
    with_trend = trend != -side and side * (setup["close"]-earlier["close"]) > 0
    impulse = side*(entry-last["open"]) > median(b["high"]-b["low"] for b in rows[-6:-1])
    extension = side*(entry-max((b[high] for b in rows[-4:-1]), key=lambda p: side*p)) > 0
    shift = side*(entry-test[high]) > 0
    if regime == "Compression" and not (impulse and extension):
        return [], "Compression without a range-breaking impulse."
    test_at = (end-MINUTE).isoformat()
    sweeps = [e for e in events if e["at"] == test_at and e["kind"] == "Sweep"]
    sweep = sweeps[0] if sweeps and all(e["side"] == side for e in sweeps) else None
    signals, reasons = {}, []
    for name, profile in profiles.items():
        if not profile:
            continue
        val, poc, vah = profile["val"], profile["poc"], profile["vah"]
        near, far = (val, vah) if side == 1 else (vah, val)
        targets = sorted(set([val, poc, vah, *profile["nodes"]]), reverse=side < 0)
        ahead = [p for p in targets if side*(p-entry) > 0]

        def observe(label, level, reference, reason, *, reversal=False):
            state = {"High volatility": "Expanding", "Compression": "Compressing"}.get(regime, "Normal")
            policy = buffered(reference, side, atr, state)
            stop = policy["stop"]
            # Preserve the actual breakout boundary for the next cash check.
            trigger = test[high] if reversal else level
            if label == "Low-volume acceleration":
                trigger = max([level, *(b[high] for b in rows[-4:-1])], key=lambda p: side*p)
            risk = side*(entry-stop)
            if stop <= 0 or risk <= 0:
                return
            if reversal:
                if side*(poc-entry) <= 0:
                    reasons.append("Reversal has no remaining room to the POC.")
                    return
                tp1, tp2, basis = poc, far if far != poc else None, "POC"
            elif ahead:
                tp1, tp2, basis = ahead[0], ahead[1] if len(ahead)>1 else None, "Next profile level"
            else:
                tp1, tp2, basis = entry+side*1.5*risk, entry+side*2*risk, "Risk projection"
            if tp1 <= 0:
                return
            # A prior and developing match describe one opportunity.
            if label in signals:
                signals[label]["matched_profiles"].append(name)
                return
            signals[label] = dict(setup=label, side=side, entry=entry, stop=stop, tp1=tp1,
                                tp2=tp2 if tp2 and tp2 > 0 else None, target_basis=basis,
                                trigger=trigger, structural_risk=policy,
                                level=level, profile=name, matched_profiles=[name], reason=reason,
                                invalidation=reference, room_r=round(abs(tp1-entry)/risk, 3))

        # A reversal requires a break of the reclaim candle's opposite extreme.
        # Do not infer intrabar sequence from a single candle testing both sides.
        held = side*(last[low]-test[low]) >= 0
        reclaimed = (side*(test[low]-near) < 0 and val < test["close"] < vah
                     and side*(before["close"]-near) >= 0 and side*(entry-near) > 0)
        if reclaimed or sweep:
            pivot = near if reclaimed else sweep["price"]
            approach = side*(setup[low]-earlier[low]) <= 0 or side*(setup[low]-pivot) <= atr*.25
            if not (shift and held and approach):
                reasons.append("Reclaim needs a 3m approach and a 1m shift holding the extreme.")
            elif (test["low"] < val and test["high"] > vah) or len({e["side"] for e in sweeps}) > 1:
                reasons.append("Both edges swept in one minute. Sequence unknown.")
            else:
                if reclaimed:
                    observe("Value area reversal", near, test[low],
                            "Reclaimed the value edge and broke the reclaim candle.", reversal=True)
                if sweep:
                    observe("Liquidity sweep reversal", sweep["price"], test[low],
                            f"Failed {sweep['source']} break followed by a close beyond the sweep bar.",
                            reversal=True)

        retest = (side*(before["close"]-far) <= 0 and side*(test["close"]-far) > 0
                  and side*(last[low]-far) <= 0 and side*(entry-far) > 0)
        crossed = [p for p in profile["low_volume_nodes"] if side*(test["close"]-p) <= 0
                   and side*(last["open"]-p) <= 0 and side*(entry-p) > 0]
        if (retest or crossed) and not with_trend:
            reasons.append("Continuation lacks 3m momentum or opposes the 5m trend.")
            continue
        if retest:
            observe("Breakout retest", far, last[low], "Closed outside value and held the retest.")
        if crossed:
            if impulse and extension:
                observe("Low-volume acceleration", min(crossed, key=lambda p: side*p), last[low],
                        "Impulse crossed a low-volume node and broke the preceding three-minute range.")
            else:
                reasons.append("Low-volume crossing lacks an impulse through the preceding 3m range.")
    matches = list(signals.values())
    return matches, (matches[0]["reason"] if matches else next(iter(reasons), "No confirmed profile reaction."))


def evaluate(bars, session, asof, prior=None, developing=None):
    """Return as-of annotations and hypotheses only, using profiles in cash units."""
    result = dict(regime="Warming up", trend="Mixed", structure_3m="Mixed", events=[], signals=[],
                  reason="No completed regular-session minute.")
    bounds = rth_bounds(session)
    now = time_or_none(asof)
    if not bounds or not now or now <= bounds[0]:
        return result
    opened, closed = bounds
    end = min(now.replace(second=0, microsecond=0), closed)
    previous_bounds = rth_bounds(calendar().previous_session(str(session)).date())
    minutes, edges = _sessions(bars, previous_bounds, now, opened, end)
    if not minutes or minutes[0][0] != opened:
        edges = {}
    events, tail = _structure(minutes, edges)
    result.update(events=events, at=end.isoformat())
    if not tail or tail[-1][0]+MINUTE != end:
        result["reason"] = "Missing latest completed cash minute."
        return result
    fives, threes = _frame(tail, opened, 5), _frame(tail, opened, 3)
    if min(len(fives), len(threes)) < 2:
        result["reason"] = "Waiting for two uninterrupted completed 5m and 3m candles."
        return result
    profiles = {"prior": _profile(prior, previous_bounds[1]),
                "developing": _profile(developing, end-2*MINUTE)}
    active = profiles["developing"] or profiles["prior"] or {}
    trend = _direction(fives)
    regime, atr = _regime(fives, trend, active.get("poc"))
    result.update(regime=regime, trend=TREND[trend], structure_3m=TREND[_direction(threes)])
    if now >= closed:
        result["reason"] = "Regular session closed."
    elif not active:
        result["reason"] = "No usable frozen profile."
    elif regime == "Chop":
        result["reason"] = "Repeated POC crossings in a narrow range."
    else:
        result["signals"], result["reason"] = _ideas(
            [bar for _, bar in tail], threes, events, profiles, regime, trend, atr, end)
    return result

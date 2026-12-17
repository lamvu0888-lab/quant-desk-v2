"""Frozen signal replay and retrospective cash diagnostics. No broker or ledger writes."""

from datetime import timedelta

import rotation
from market_session import calendar, rth_bounds

from .store import eastern, stamp
from .vendor import safe_snapshot

MIN = timedelta(minutes=1)
VERSION = "cash.1"
BASE = "1m · structure / 15m"


def context(gamma, flow, at, symbol):
    # Model run time is distinct from receipt. Historical proxies use explicit lag assumptions.
    eligible = [
        g
        for g in gamma
        if stamp(g["requested"]) <= at and safe_snapshot(g, symbol, at) and stamp(g["time"]) + MIN <= at
    ]
    g = max(eligible, key=lambda x: x["time"], default={})
    levels = g.get("levels") or {}
    total = g.get("total")
    sign = None if total is None else "Positive" if total > 0 else "Negative" if total < 0 else "Flat"
    major = [
        (levels[k], s)
        for k, s in (("major_positive", 1), ("major_negative", -1))
        if isinstance(levels.get(k), (float, int)) and levels[k] > 0
    ]
    # Interval-start label, one minute to close plus one for publication. No carry.
    value = flow.get(at - 2 * MIN)
    return dict(regime=sign, major=major), value


def cash_path(bars, start, side, stop, target, hold=15, trail=False):
    """Anchor at the next completed close. Exclude its high/low from all labels."""
    if start + hold >= len(bars) or side not in (-1, 1):
        return None
    entry = bars[start]["close"]
    if side * (entry - stop) <= 0 or side * (target - entry) <= 0:
        return None
    best = worst = 0.0
    reason = "Time"
    distance = abs(entry - stop)
    for i in range(start + 1, start + hold + 1):
        b = bars[i]
        hi, lo = (b["high"], b["low"]) if side == 1 else (b["low"], b["high"])
        hit_stop, hit_target = side * (lo - stop) <= 0, side * (hi - target) >= 0
        price = b["close"]
        if side * (b["open"] - stop) <= 0 or side * (b["open"] - target) >= 0:
            reason = "Gap stop" if side * (b["open"] - stop) <= 0 else "Gap target"
            price = b["open"]
        elif hit_stop and hit_target:
            return dict(reason="Ambiguous bar", exit=eastern(stamp(b["time_utc"]) + MIN), move=None)
        elif hit_stop or hit_target:
            reason = "Stop" if hit_stop else "Target"
            price = stop if hit_stop else target
        else:
            best = max(best, side * (hi - entry))
            worst = min(worst, side * (lo - entry))
            if trail:
                stop = entry + side * (best - distance)
            continue
        best = max(best, side * (price - entry))
        worst = min(worst, side * (price - entry))
        break
    return dict(
        entry=eastern(stamp(bars[start]["time_utc"]) + MIN),
        exit=eastern(stamp(b["time_utc"]) + MIN),
        price=entry,
        exit_price=price,
        minutes=i - start,
        reason=reason,
        move=round(side * (price - entry), 5),
        mfe=round(best, 5),
        mae=round(worst, 5),
    )


def variants(bars, n, row):
    side, stop, target = row["side"], row["stop"], row["tp1"]
    for name, wait, hold, trail in (
        (BASE, 0, 15, False),
        ("3m boundary", (-n) % 3, 15, False),
        ("5m boundary", (-n) % 5, 15, False),
        ("Time 5m", 0, 5, False),
        ("Time 10m", 0, 10, False),
        ("Trailing 1R", 0, 15, True),
        ("Target 1R", 0, 15, False),
    ):
        start = n + wait
        if start >= len(bars):
            continue
        choice = target if name != "Target 1R" else 2 * bars[start]["close"] - stop
        if wait and any(
            (b["low"] <= min(stop, target) or b["high"] >= max(stop, target)) for b in bars[n:start]
        ):
            continue
        result = cash_path(bars, start, side, stop, choice, hold, trail)
        if result:
            yield dict(
                result,
                variant=name,
                delay=wait + 1,
                target=choice,
                missed=round(side * (bars[start]["close"] - row["entry"]), 4),
            )


def replay(symbol, day, history, gamma=(), timeline=()):
    """Chronological signal pass. All outcome calculations happen in a separate pass."""
    source, bars, _ = history[symbol][day]
    opened, closed = rth_bounds(day)
    if len(bars) * MIN != closed - opened or any(
        stamp(b["time_utc"]) != opened + i * MIN or b.get("forming") or b.get("closed") is not True
        for i, b in enumerate(bars)
    ):
        raise ValueError("Need contiguous completed bars")
    prev = str(calendar().previous_session(day).date())
    prior = history[symbol].get(prev)
    prior = prior[1][-1]["close"] if prior and prior[0] == source and prior[2] <= opened else None
    peers = [history[s].get(day) for s in ("SPY", "QQQ")]
    flow = {stamp(p["time"]): p.get("net_premium_usd") for p in timeline}
    if len(flow) != len(timeline):
        flow = {}
    decisions, signals = [], []
    for n in range(1, len(bars) + 1):
        at = opened + n * MIN
        prefix = bars[:n]
        pair = None
        if n >= 12 and all(p and p[0] == source and len(p[1]) == len(bars) for p in peers):
            pair = tuple(p[1][n - 1]["close"] / p[1][n - 11]["close"] - 1 for p in peers)
        vol = rotation.volume_context(prefix) if symbol != "SPX" else {}
        g, f = context(gamma, flow, at, symbol)
        result = rotation.evaluate(
            symbol, prefix, n, len(bars) - n, prefix[-1]["close"], prior=prior, volume=vol, gamma=g, pair=pair
        )
        decision = dict(
            at=eastern(at), regime=result["regime"], pick=result["pick"], reason=result["reason"], books={}
        )
        for name, row in result["rows"].items():
            decision["books"][name] = row["status"] if "side" in row else row["reason"]
            if "side" in row:
                signals.append(
                    (
                        n,
                        dict(
                            strategy=name,
                            signal=eastern(at),
                            regime=result["regime"],
                            auto=name == result["pick"],
                            side=row["side"],
                            score=row["score"],
                            stop=row["stop"],
                            trigger=row["trigger"],
                            why=row["reason"],
                            gamma=g["regime"],
                            flow=("Aligned" if f * row["side"] > 0 else "Opposed or flat")
                            if isinstance(f, (float, int)) and n >= 30
                            else None,
                            **{
                                f"flow_{m}": row["side"] * f > 0
                                if n >= m and isinstance(f, (float, int))
                                else None
                                for m in (5, 10, 15, 30)
                            },
                        ),
                        row,
                    )
                )
        decisions.append(decision)
    outcomes = []
    until = {}
    for n, event, row in signals:
        # Same non-overlapping observation cohort for all alternatives. No portfolio simulation.
        if n < until.get(event["strategy"], 0):
            continue
        until[event["strategy"]] = n + 15
        for path in variants(bars, n, row):
            outcomes.append(dict(event, **path))
    return decisions, outcomes


def level_study(bars, levels, legs):
    """First interaction with prepublished cash levels. Count subsequent closes only."""
    observations = []
    for label, value in levels.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            continue
        for i, b in enumerate(bars):
            if b["low"] <= value <= b["high"]:
                break
        else:
            observations.append(dict(level=value, label=label, event="Untouched"))
            continue
        before = bars[i - 1]["close"] if i else b["open"]
        if value in (before, b["close"]):
            event = "Indeterminate"
        elif (before - value) * (b["close"] - value) < 0:
            event = "Break"
        else:
            event = "Held" if before > value else "Rejected"
        side = 1 if b["close"] > value else -1
        later = bars[i + 1 :]
        retest = next((x for x in later if x["low"] <= value <= x["high"]), None)
        projected = [
            leg.get("target")
            for leg in legs.values()
            if isinstance(leg, dict)
            and leg.get("trigger") == value
            and leg.get("target")
            and side * (leg["target"] - value) > 0
        ]
        goal = min(projected, key=lambda x: abs(x - value), default=None)
        elapsed = (
            next((k for k, x in enumerate(later, 1) if x["low"] <= goal <= x["high"]), None) if goal else None
        )
        observations.append(
            dict(
                level=value,
                label=label,
                event=event,
                at=eastern(stamp(b["time_utc"]) + MIN),
                retest=side * (retest["close"] - value) > 0 if event == "Break" and retest else None,
                target=goal,
                minutes_to_target=elapsed,
                hit=elapsed is not None if goal else None,
            )
        )
    return observations

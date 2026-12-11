"""Point-in-time paper risk policy. ATR and time coefficients are research settings."""
from datetime import timedelta
from math import ceil, floor
import os

from terminal_data import positive, time_or_none

BUDGETS = (100, 150, 200)
SIZE_REASONS = {
    "ask_size": "Quoted ask size cannot cover one contract.",
    "debit_budget": "Single-contract debit exceeds the paper buying budget.",
    "remaining_daily_risk": "Remaining daily modeled loss capacity cannot cover one contract.",
    "per_trade_risk": "Per-trade modeled loss limit cannot cover one contract.",
}
MULTIPLE_SIZE_LIMITS = "Multiple sizing limits cannot cover one contract."
PRICE_REASONS = {
    (True, False): "Quoted spread exceeds the paper ranking limit.",
    (False, True): SIZE_REASONS["debit_budget"],
    (True, True): "Both quoted spread and single-contract debit exceed the paper limits.",
}


def paper_budget():
    # Upper arm of the requested paper experiment. Invalid explicit values block fills.
    return positive(os.getenv("QD_PAPER_TRADE_RISK", "200")) or 0.


def entry_risk_budget(symbol, mode, ask, multiplier, quantity=1):
    """SPX standalone paper risk scales with the premium actually committed."""
    if symbol == "SPX" and mode == "paper_atm":
        return ask * multiplier * quantity * .30
    return paper_budget()


def sizing_risk_budget(symbol, mode, ask, multiplier, loss_per_contract):
    one = entry_risk_budget(symbol, mode, ask, multiplier)
    if loss_per_contract > one:
        return one
    return entry_risk_budget(symbol, mode, ask, multiplier, 2)


def buffered(reference, side, atr, regime, accelerating=False):
    multiplier = (.50 if accelerating else .30) if regime == "Expanding" else (.10 if regime == "Compressing" else .20)
    raw = reference - side * atr * multiplier
    return dict(reference=reference, atr5=atr, multiplier=multiplier, buffer=atr * multiplier,
                stop=(floor(raw * 100) if side > 0 else ceil(raw * 100)) / 100)


def pivots(bars, side, width):
    """The third completed candle confirms the middle extreme. Never bridge a gap."""
    key = "low" if side > 0 else "high"
    delta = timedelta(minutes=width)
    for a, b, c in zip(bars, bars[1:], bars[2:]):
        times = [time_or_none(row.get("time_utc")) for row in (a, b, c)]
        if (None in times or times[1]-times[0] != delta or times[2]-times[1] != delta or
                any(row.get("forming") or not row.get("closed", True) for row in (a,b,c))):
            continue
        if side*(a[key]-b[key]) > 0 and side*(c[key]-b[key]) > 0:
            yield b[key], times[2]+delta


def entry_structure(setup, side, trigger, ones, threes, atr, regime, accelerating):
    key = "low" if side > 0 else "high"
    last = ones[-1]
    if "sweep" in setup.lower():
        reference, reason = last[key], "Reclaimed sweep extreme"
    elif any(word in setup.lower() for word in ("retest", "ema", "vwap")):
        for frame, width in ((ones,1),(threes,3)):
            candidates = [p for p,_ in pivots(frame[-6:],side,width) if abs(p-trigger)<=.5*atr
                          and side*(last["close"]-p)>0 and side*(last[key]-p)>=0]
            if candidates:
                reference = candidates[-1]
                reason = f"{setup}: confirmed {width}m swing at the tested level"
                break
        else:
            return None
    else:
        for frame, width in ((threes, 3), (ones, 1)):
            points = list(pivots(frame[-24:], side, width))
            if len(points) >= 2 and side*(points[-1][0]-points[-2][0]) > 0:
                reference = points[-1][0]
                reason = f"Confirmed {width}m " + ("higher low" if side > 0 else "lower high")
                break
        else:
            return None
    return dict(buffered(reference, side, atr, regime, accelerating), reason=reason)


def discretionary(trade, samples, now):
    """Two adjacent, nonoverlapping signed 3m windows, both fully after entry."""
    plan, side = trade["plan"], trade["plan"]["direction"]
    opened = time_or_none(trade["opened"])
    points = {}
    for s in samples:
        at = time_or_none(s.get("at"))
        if at and opened + timedelta(minutes=3) <= at <= now and s.get("source") == plan.get("source"):
            points[at] = s
    if not points:
        return None
    end = max(points)
    if now-end >= timedelta(seconds=90):
        return None
    latest = points[end]
    def opposed(s):
        return s and all((s.get(k) or 0)*side < 0 for k in ("net_pressure","footprint_pressure"))
    lost_expansion = plan.get("regime") == "Expanding" and latest.get("regime") in ("Normal", "Compressing")
    weak = ((latest.get("velocity") or 0)*side < 0 and
            (latest.get("failed") or (latest.get("sweep") or 0)*side < 0 or
             (latest.get("ema") or 0)*side < 0 or (latest.get("vwap_distance") or 0)*side < 0))
    if opposed(latest) and weak and opposed(points.get(end-timedelta(minutes=3))):
        return "EARLY EXIT"
    if weak or opposed(latest) or lost_expansion:
        return "WATCH EXIT"
    return "HOLD"

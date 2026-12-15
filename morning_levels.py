"""Display-only paths through the cash prices known to the premarket publication."""
from collections import defaultdict
from dataclasses import dataclass

from gemini_advisor import FLOW_CHOICES, LEGS
from terminal_data import positive

WINDOWS = {"RTH": "Prior session", "PRE": "Premarket", "ATH": "After-hours", "OVN": "Overnight"}
CASH_LABELS = {f"{code} {field}": f"{window} {field}" for code, window in WINDOWS.items()
               for field in ("open", "high", "low", "close")}


def price_text(price):
    # Keep sub-cent ETF checkpoints distinct without padding ordinary index prices.
    text = f"{price:,.4f}"
    return text[:-2] + text[-2:].rstrip("0")


@dataclass(frozen=True)
class Level:
    price: float
    labels: tuple
    higher: float | None
    lower: float | None
    notes: tuple


def _watch_points(cash, prices, legs):
    """Reference levels for Wait cards are observations only, never new scenarios."""
    ref = cash.get("PRE close") or cash.get("RTH close")
    points = {
        "C support": cash.get("PRE low") or cash.get("RTH low"),
        "C resistance": cash.get("PRE high") or cash.get("RTH high"),
    }
    if ref:
        points["A"] = next((p for p in prices if p > ref), None)
        points["B"] = next((p for p in reversed(prices) if p < ref), None)
    return {name: price for name, price in points.items() if price and legs[name]["setup"] == "Wait"}


def _condition(name, leg):
    setup = leg["setup"]
    up = LEGS[name] > 0
    side = "above" if up else "below"
    opposite = "below" if up else "above"
    if setup == "Breakout and retest":
        return f"Close {side}, then retest and close {side} again."
    if setup.startswith("Liquidity sweep"):
        return f"Sweep {opposite} first, then confirm back {side} on completed 5m bars."
    if setup == "Range reversal":
        return f"Look for a range-edge reversal and a close back {side}."
    if setup == "Breakout close":
        return f"Look for a breakout close {side}."
    return f"Watch for a {setup} with a close {side}."


def guide(levels, legs):
    """Combine equal prices, retaining all original roles. Never infer a price outside the cash set."""
    cash = {label: positive(value) for label, value in levels.items()
            if label in CASH_LABELS and positive(value)}
    labels, notes = defaultdict(list), defaultdict(list)
    for key, price in cash.items():
        labels[price].append(CASH_LABELS[key])
    for name, leg in legs.items():
        if leg["setup"] == "Wait":
            continue
        for field in ("trigger", "invalidation", "target"):
            price, key = leg[field], leg[field + "_label"]
            if positive(levels.get(key)) != price:
                raise ValueError("Scenario and cash level do not agree")
            if key not in cash and key not in labels[price]:
                labels[price].append(key)
        notes[leg["invalidation"]].append(f"{name} invalidation · The setup fails here.")
        notes[leg["target"]].append(f"{name} target · Reassess here before looking for continuation.")
    prices = sorted(labels)
    watches = _watch_points(cash, prices, legs)
    for name, anchor in watches.items():
        action = {"A": "reclaim", "B": "breakdown", "C support": "bounce", "C resistance": "rejection"}[name]
        qualifier = "Wait for a confirmed range." if name.startswith("C") else "Wait for a new setup."
        notes[anchor].append(f"{name} · Watch for a {action}. {qualifier}")
    for name, leg in legs.items():
        if leg["setup"] == "Wait":
            continue
        trigger, target = leg["trigger"], leg["target"]
        low, high = sorted((trigger, target))
        between = [p for p in prices if low < p < high]
        if LEGS[name] < 0:
            between.reverse()
        if between:
            route = "Watch " + " → ".join(price_text(p) for p in between) + f" → target {price_text(target)}."
        else:
            route = f"Target {price_text(target)} · No intermediate level in this plan."
        flow = "two aligned 5m flow closes" if leg["flow"] == FLOW_CHOICES[1] else "one aligned 5m flow close"
        confirmation = "a confirmed range reversal" if name.startswith("C") else "two 5m price bars"
        notes[trigger].insert(0, f"{name} trigger · {_condition(name, leg)} Require {confirmation} and {flow}. {route}")
    rows = [Level(p, tuple(labels[p]), prices[i+1] if i+1 < len(prices) else None,
                  prices[i-1] if i else None, tuple(notes[p])) for i,p in enumerate(prices)]
    return list(reversed(rows)), watches

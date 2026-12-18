"""Cash references for the premarket scenario cards."""
from dataclasses import dataclass

from terminal_data import positive

WINDOWS = {"RTH": "Prior session", "PRE": "Premarket", "ATH": "After-hours", "OVN": "Overnight"}
CASH_LABELS = {f"{code} {field}": f"{window} {field}" for code, window in WINDOWS.items()
               for field in ("open", "high", "low", "close")}
CASH_LABELS.update({f"Prior {minutes}m {field}": f"Prior session first {minutes}m {field}"
                    for minutes in (15, 60) for field in ("high", "low", "close")})


def price_text(price):
    # Keep sub-cent ETF checkpoints distinct without padding ordinary index prices.
    text = f"{price:,.4f}"
    return text[:-2] + text[-2:].rstrip("0")


@dataclass(frozen=True)
class Watch:
    price: float
    next_price: float | None


def watch_levels(levels, legs):
    """Reference levels for Wait cards are observations only, never new scenarios."""
    cash = {label: value for label in CASH_LABELS if (value := positive(levels.get(label)))}
    prices = set(cash.values())
    # Preserve any additional cash labels already validated for active cards.
    for leg in legs.values():
        if leg["setup"] != "Wait":
            for key in ("trigger", "invalidation", "target"):
                price = positive(levels.get(leg.get(key + "_label")))
                if price and price == leg.get(key):
                    prices.add(price)
    prices = sorted(prices)
    ref = cash.get("PRE close") or cash.get("RTH close")
    points = {
        "C support": cash.get("PRE low") or cash.get("RTH low"),
        "C resistance": cash.get("PRE high") or cash.get("RTH high"),
    }
    if ref:
        points["A"] = next((p for p in prices if p > ref), None)
        points["B"] = next((p for p in reversed(prices) if p < ref), None)
    watches = {}
    for name, price in points.items():
        if price and legs[name]["setup"] == "Wait":
            step = 1 if name in ("A", "C support") else -1
            index = prices.index(price) + step
            watches[name] = Watch(price, prices[index] if 0 <= index < len(prices) else None)
    return watches

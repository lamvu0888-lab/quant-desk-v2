"""Count-only diagnostics. Free-form feed and trade text stays in its original journal."""
from collections import Counter

# Only labels generated here, never source messages, are included in external aggregates.
FLOW = "Directional options flow"
QUOTE_SYNC = "Quote did not reach setup candle"
PRICE = "Current underlying quote unavailable"
CANDLES = "Completed candles or history unavailable"
CONTRACT = "Option contract or executable quote"
RISK = "Risk, debit or sizing limit"
SETUP = "Setup or reward/risk not confirmed"
WINDOW = "Entry or contract window elapsed"
OTHER = "Other or unspecified"
CATEGORIES = (FLOW, QUOTE_SYNC, PRICE, CANDLES, CONTRACT, RISK, SETUP, WINDOW, OTHER)


def reason_category(reason):
    text = reason.casefold() if isinstance(reason, str) else ""
    if "options-flow" in text or "options flow" in text:
        return FLOW
    if "quote from the setup candle close" in text:
        return QUOTE_SYNC
    if (any(k in text for k in ("current underlying price", "tradytics regular-session price",
                                "tradytics quote snapshot", "tradytics price feed", "fresh webull price"))
            or (text.startswith("schwab ") and "quote" in text)):
        return PRICE
    if "candle" in text and any(k in text for k in ("completed", "recent", "history")):
        return CANDLES
    if any(k in text for k in ("daily paper loss", "debit budget", "debit limit", "dollar-risk", "risk sizing")):
        return RISK
    if any(k in text for k in ("window elapsed", "window expired", "contract expired")):
        return WINDOW
    if any(k in text for k in ("option quote", "executable", "ranked contract", "exact-contract", "exact-expiry", "option root")):
        return CONTRACT
    if any(k in text for k in ("reward/risk", "no longer inside entry setup", "invalid trade plan")):
        return SETUP
    return OTHER


def count_waits(scans, health):
    """One count per category per non-entry row; row types and denominators stay separate."""
    result = {}
    for key, rows in (("directional_scans", scans), ("feed_health", health)):
        eligible = 0
        counts = Counter()
        for row in rows:
            p = row["payload"]
            if p.get("decision") in ("ENTER LONG", "ENTER SHORT"):
                continue
            eligible += 1
            labels = {reason_category(x) for x in (p.get("blockers") or []) if isinstance(x, str) and x}
            counts.update(labels)
        result[key] = {"observations": len(rows), "non_entry": eligible, "categories": dict(sorted(counts.items()))}
    return result


def public_wait_counts(diagnostics):
    """Revalidate the boundary even for an imported/older report."""
    safe = {}
    if not isinstance(diagnostics, dict):
        return safe
    for name in ("directional_scans", "feed_health"):
        src = diagnostics.get(name)
        if not isinstance(src, dict):
            continue
        values = src.get("categories")
        nonnegative = lambda n: type(n) is int and n >= 0
        safe[name] = {k: src[k] for k in ("observations", "non_entry") if nonnegative(src.get(k))}
        if isinstance(values, dict):
            safe[name]["categories"] = {k: values[k] for k in CATEGORIES if nonnegative(values.get(k))}
    return safe

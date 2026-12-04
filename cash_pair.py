"""Cash-pair provenance and market clocks shared by routing, plans and paper execution."""
from datetime import timedelta

from data_utils import field
from market_session import rth_bounds
from terminal_data import numeric, time_or_none

MINUTE = timedelta(minutes=1)
CASH_SOURCES = {"Schwab", "Webull", "Tradytics"}
CASH_STATES = frozenset({
    "READY", "LAGGING", "STALE", "MISSING", "BAR GAP", "QUOTE BEHIND SETUP", "ENTITLEMENT UNKNOWN",
    "DELAYED", "NO QUOTE", "NO CANDLES", "NO SESSION", "UNVERIFIED", "AUTH REQUIRED",
    "ACCESS DENIED", "SOURCE MISMATCH", "SYMBOL MISMATCH", "SYMBOL UNAVAILABLE", "RECEIPT AFTER SCAN",
    "COOLDOWN", "NOT CONFIGURED", "PROVIDER ERROR", "PRIOR SESSION", "OUTSIDE SESSION", "AUTH UNAVAILABLE", "AUTH RESPONSE", "TOKEN STORE",
    "PAUSED", "SESSION CLOSE", "QUOTE UNVERIFIED", "CLOCK SKEW",
    # Earlier diagnostic snapshots can still be rendered.
    "FRESH QUOTE", "AGED", "FUTURE", "WRONG SYMBOL", "QUOTE LAGS SETUP", "NOT FOUND", "ERROR", "SIMULATED",
})


def cash_quote_feed(ctx):
    if ctx.price_provider == "Schwab":
        return ctx.schwab_quote
    if ctx.price_provider == "Webull":
        return ctx.webull_price_feed("quote")
    return ctx.quote_feed()


def feed_issue(feed, symbol, now, source, event=None):
    if not feed or not feed.snapshot:
        return "MISSING"
    snap = feed.snapshot
    identities = (snap.meta.get("symbol"), feed.obj.get("symbol"), feed.obj.get("ticker"))
    if any(value not in (None, symbol) for value in identities):
        return "SYMBOL MISMATCH"
    origin = snap.meta.get("source")
    if (origin in CASH_SOURCES and origin != source or "future" in str(origin).lower()
            or snap.meta.get("reference_only") or feed.obj.get("reference_only")):
        return "SOURCE MISMATCH"
    received = time_or_none(snap.received_at)
    if not received:
        return "UNVERIFIED"
    if received > now:
        return "RECEIPT AFTER SCAN"
    if event and event > received:
        return "CLOCK SKEW"
    if (snap.meta.get("delayed") or snap.meta.get("realtime") is False
            or (numeric(snap.meta.get("delay_minutes")) or 0) > 0
            or (numeric(feed.obj.get("delay_minutes")) or 0) > 0):
        return "DELAYED"
    return None


def error_code(feed):
    error = getattr(feed, "error", None)
    if error is None:
        return None
    status = str(error.status).upper()
    # Map provider diagnostics without copying upstream responses into the dashboard.
    detail = str(error).upper()
    if status in {"AUTH UNAVAILABLE", "AUTH RESPONSE", "TOKEN STORE"}:
        return status
    if "AUTH" in status or "TOKEN AUTHORIZATION" in detail or "HTTP 401" in detail:
        return "AUTH REQUIRED"
    if "ACCESS DENIED" in status or "HTTP 403" in detail or "NOT_SUBSCRIBED" in detail:
        return "ACCESS DENIED"
    if "DELAY" in status:
        return "DELAYED"
    if "COOLDOWN" in status:
        return "COOLDOWN"
    if status in {"NO CANDLES", "NO QUOTE", "SYMBOL UNAVAILABLE", "NOT CONFIGURED", "NO SESSION"}:
        return status
    return "PROVIDER ERROR"


def cash_structure_issue(five_close, expected_five, minute_close, now):
    """Completed 5m structure after the first bucket is due, with the existing feed grace."""
    if expected_five is None:
        return None
    if (not five_close or five_close < expected_five) and minute_close and minute_close >= expected_five:
        return "Missing minutes within the latest completed five-minute cash candle."
    if not five_close or not timedelta(0) <= now - five_close <= 7 * MINUTE:
        return "No recent completed five-minute cash bar."
    return None


def clocks(ctx, prices, five_close, expected_five):
    quote_feed = cash_quote_feed(ctx)
    quote_at = time_or_none(field(ctx.quote(), "price_at", "time"))
    bars = prices["bars"]
    last_close = prices.get("minute_close")
    consecutive = 0
    for row in reversed(prices.get("candles", [])):
        at = time_or_none(row.get("time_utc"))
        if not at or not last_close or at != last_close - (consecutive + 1) * MINUTE:
            break
        consecutive += 1

    source = ctx.price_provider
    q_state = error_code(quote_feed) or feed_issue(quote_feed, ctx.ticker, ctx.now, source, quote_at)
    h_state = error_code(bars) or feed_issue(bars, ctx.ticker, ctx.now, source, last_close)
    if not h_state and source == "Webull" and ctx.ticker == "SPX" and bars.obj.get("delay_minutes") is None:
        h_state = "ENTITLEMENT UNKNOWN"
    bounds = rth_bounds(ctx.session)
    expected_minute = (min(ctx.now, bounds[1]).replace(second=0, microsecond=0)
                       if bounds and ctx.now >= bounds[0] + MINUTE else None)
    if not h_state:
        if not last_close:
            h_state = "NO CANDLES"
        elif (ctx.now - last_close).total_seconds() > 120:
            h_state = "STALE"
        elif expected_five and (not five_close or five_close < expected_five) and last_close >= expected_five:
            h_state = "BAR GAP"
        elif not prices.get("bars_usable"):
            h_state = "UNVERIFIED"
        elif expected_minute and last_close < expected_minute:
            h_state = "LAGGING"
        else:
            h_state = "READY"

    if not q_state and source == "Schwab":
        state = ctx.schwab_quote_state
        q_state = {"FRESH QUOTE": "READY", "AGED": "STALE"}.get(state, state)
    if not q_state:
        if not quote_at:
            q_state = "NO QUOTE"
        elif source == "Webull" and not ctx.webull_quality.get("quote_ready"):
            if (ctx.now - quote_at).total_seconds() > ctx.webull_store.settings.quote_max_age:
                q_state = "STALE"
            else:
                q_state = "UNVERIFIED"
        elif (ctx.now - quote_at).total_seconds() > 120 or ctx.quote().get("stale") is True:
            q_state = "STALE"
        else:
            q_state = "READY"
    if q_state == "READY" and last_close and quote_at and quote_at < last_close:
        q_state = "QUOTE BEHIND SETUP"

    def stamp(value):
        return value.isoformat() if value else None

    return {
        "quote_state": q_state, "candle_state": h_state, "observed_at": stamp(ctx.now),
        "quote_received_at": stamp(quote_feed.snapshot.received_at) if quote_feed.snapshot else None,
        "bar_received_at": stamp(bars.snapshot.received_at) if bars.snapshot else None,
        "expected_minute_close": stamp(expected_minute), "latest_5m_close": stamp(five_close), "expected_5m_close": stamp(expected_five),
        "contiguous_1m": consecutive, "setup_close": stamp(last_close),
        "setup_lag_seconds": (last_close - quote_at).total_seconds() if last_close and quote_at else None,
    }


def first_cash_gap(candles, opened, through, lookback=50):
    """Earliest missing expected regular-session minute in the recent decision lookback."""
    if not opened or not through or through <= opened:
        return None
    start = max(opened, through - lookback * MINUTE)
    observed = {time_or_none(bar.get("time_utc")) for bar in candles[-lookback:]}
    for i in range((through - start) // MINUTE):
        at = start + i * MINUTE
        if at not in observed:
            return at
    return None

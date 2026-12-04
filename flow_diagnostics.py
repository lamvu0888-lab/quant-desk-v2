"""Typed health for each closed options-flow window, separate from setup direction."""
from datetime import timedelta
from terminal_data import completed_boundary, feed_has_delay, numeric, time_or_none, closed_flow_rows


def flow_health(feed, ctx, minutes, price_close, side, floor, count):
    width = timedelta(minutes=minutes)
    expected = completed_boundary(ctx.now, ctx.session, width)
    received = feed.snapshot.received_at if feed and feed.snapshot else None
    rows = [] if not received else closed_flow_rows(feed.rows, ctx.session, min(ctx.now, received), f"{minutes}m")
    values = {time_or_none(r["time"])+width: r["net_premium_usd"] for r in rows}
    latest = max(values, default=None)
    bins = [numeric(values.get(expected-i*width)) for i in reversed(range(count))] if expected else [None]*count
    error = feed.error.status if feed and feed.error else None
    status = "fresh"
    reason = "Flow and cash close are synchronized"
    if ctx.paused:
        status, reason = "disabled", "Polling paused"
    elif error:
        status = {"CONFIG":"disabled","KEY REQUIRED":"disabled","DAILY QUOTA":"quota_blocked",
                  "COOLDOWN":"quota_blocked","DELAYED":"delayed","INTERVAL":"mismatched",
                  "CHECK SYMBOL":"mismatched","UNAVAILABLE":"missing"}.get(error,"error")
        reason = error
    elif not received or not latest:
        status, reason = "missing", "No eligible completed premium bin"
    elif feed_has_delay(feed) or feed.snapshot.meta.get("delayed"):
        status, reason = "delayed", "Provider marked data delayed"
    elif expected and latest < expected:
        status, reason = "late", "Latest flow close precedes the expected close"
    elif not expected or price_close != expected or latest != expected:
        status, reason = "mismatched", "Price and flow have different closes"
    elif received>ctx.now or minutes==1 and (ctx.now-received).total_seconds()>90:
        status, reason = "late", "Receipt outside the decision window"
    threshold = numeric(floor)
    if None in bins:
        confirmation = "missing_bins"
    elif status != "fresh":
        confirmation = "not_evaluated"
    elif not side:
        confirmation = "no_direction"
    elif all(side*v < 0 for v in bins):
        confirmation = "contrary"
    elif any(side*v < 0 for v in bins):
        confirmation = "mixed"
    elif not threshold or threshold<=0:
        confirmation = "floor_unavailable"
    elif all(side*v >= threshold for v in bins):
        confirmation = "confirmed"
    else:
        confirmation = "below_floor"
    def iso(at):
        return at.isoformat() if at else None
    return dict(source="Tradytics", interval=f"{minutes}m", symbol=ctx.ticker, status=status,
                reason=reason, expected_close=iso(expected), latest_close=iso(latest), price_close=iso(price_close),
                received_at=iso(received), age_seconds=(ctx.now-latest).total_seconds() if latest else None,
                confirmation=confirmation, required=count, available=sum(v is not None for v in bins))

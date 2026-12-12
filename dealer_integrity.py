"""One eligibility check for Tradytics dealer observations, charts and replay."""
from dealer_hedging import UNITS
from market_session import ET, active_session, rth_bounds
from terminal_data import numeric, positive, time_or_none, valid_date
from v3_provenance import display_only


def _delayed(record):
    return (record.get("stale") or record.get("delayed") or record.get("realtime") is False
            or record.get("delay_minutes") is not None and numeric(record["delay_minutes"]) != 0)


def same_day_sample(data, meta, envelope, *, stream=False):
    """REST has a dedicated 0DTE route. A generic stream must prove its expiry."""
    if not isinstance(data, dict) or not data.get("date"):
        return False
    for layer in (data, meta, envelope):
        if (not isinstance(layer, dict) or display_only(layer) or _delayed(layer)
                or layer.get("incomplete_sample") or layer.get("comparable") is False
                or layer.get("symbol") not in (None, "SPX")
                or layer.get("expiry") not in (None, data["date"])
                or layer.get("dte") is not None and numeric(layer["dte"]) != 0):
            return False
    return not stream or numeric(data.get("dte")) == 0 or data.get("expiry") == data["date"]


def observation_issue(feed, now):
    """Shared response-level checks for health badges and scoped consumers."""
    if not feed or not feed.snapshot or not feed.obj:
        return "Waiting for data"
    obj, meta = feed.obj, feed.snapshot.meta
    if not isinstance(meta, dict):
        return "Invalid exposure metadata"
    if _delayed(obj) or _delayed(meta):
        return "Delayed or stale"
    stamp = time_or_none(obj.get("time"))
    received = time_or_none(feed.snapshot.received_at)
    if not stamp or not received or not stamp <= received <= now:
        return "Invalid model or receipt time"
    # An envelope clock is never a substitute for the model run.
    for record in (obj, meta):
        if record.get("as_of") is not None:
            as_of = time_or_none(record["as_of"])
            if not as_of or not stamp <= as_of <= received:
                return "Invalid exposure as-of time"
    return ""


def validate_exposure(ctx, greek, expiry, feed, *, by="strike", display=False, max_age=420,
                      historical_sign=False):
    """Return the original object and an empty issue, or no data and a safe explanation.

    Only a closed-session chart may outlive the live age limit. The archived
    KLI sign can also use old records without units, never an explicit mismatch.
    Model time, HTTP receipt and decision cutoff are distinct clocks.
    """
    if getattr(ctx, "paused", False):
        return {}, "Paused"
    if feed and feed.error:
        return {}, "Provider error"
    if issue := observation_issue(feed, ctx.now):
        return {}, issue
    obj, meta = feed.obj, feed.snapshot.meta
    stamp = time_or_none(obj["time"])
    if stamp.astimezone(ET).date() != ctx.session or active_session(ctx.now) != ctx.session:
        return {}, "Wrong exposure session"
    opened, closed = rth_bounds(ctx.session)
    historical = display and ctx.now >= closed
    if stamp < opened or not historical and (ctx.now >= closed or (ctx.now - stamp).total_seconds() > max_age):
        return {}, "Missing or stale observation time"
    sign_only = historical and historical_sign and obj.get("unit") is None
    if greek not in UNITS or (not sign_only and obj.get("unit") != UNITS[greek]):
        return {}, "Missing or unexpected exposure unit"

    def scope_matches(record, *, expiry_row=False):
        return (record.get("symbol") in (None, ctx.ticker) and record.get("greek") in (None, greek)
                and record.get("unit") in (None, UNITS[greek]) and record.get("by") in (None, by)
                and (expiry_row and expiry is None or record.get("expiry") in (None, expiry)))

    for record in (obj, meta):
        if (not scope_matches(record) or record.get("date") not in (None, str(ctx.session))
                or valid_date(record.get("session")) not in (None, ctx.session)):
            return {}, "Exposure scope mismatch"
        if record.get("spot_at") is not None:
            spot_at = time_or_none(record["spot_at"])
            if (not spot_at or not opened <= spot_at <= stamp
                    or not historical and (ctx.now - spot_at).total_seconds() > max_age):
                return {}, "Invalid or stale model spot time"
    rows = obj.get("rows", [])
    if not isinstance(rows, list):
        return {}, "Invalid exposure rows"
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not scope_matches(row, expiry_row=by == "expiry") or _delayed(row):
            return {}, "Invalid or mismatched exposure row"
        if by == "strike" and (strike := positive(row.get("strike"))) is not None:
            if strike in seen:
                return {}, "Duplicate strike in response"
            seen.add(strike)
    return obj, ""

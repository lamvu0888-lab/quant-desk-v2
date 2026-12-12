"""Source timestamps and transformations shared by the terminal pages."""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from dataclasses import replace

from data_utils import DataError, field, utc
from market_session import ET, active_session, rth_bounds, session_state
from tradytics_feed import Feed, FeedError, Snapshot
from v3_provenance import display_only, simulated_feed

from instrument_universe import INDEX_SYMBOLS as INDICES, ticker_symbol
GREEK_UNITS = {
    "usd_per_1pct_move": "$ per 1% spot move",
    "shares": "shares",
    "usd_per_vol_point": "$ per IV point",
    "shares_per_day": "shares per day",
}


def numeric(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError):
        return None


def positive(value):
    n = numeric(value)
    return n if n is not None and n > 0 else None


def time_or_none(value):
    try:
        return utc(value)
    except DataError:
        return None


def et_time(value, *, short=False):
    ts = time_or_none(value)
    if ts is None:
        return "—"
    return ts.astimezone(ET).strftime("%I:%M:%S %p" if short else "%b %d · %I:%M:%S %p ET")


def eastern_timestamp(value, *, missing=""):
    """Format an instant at the UI boundary; storage and API exports stay UTC."""
    at = time_or_none(value)
    return at.astimezone(ET).strftime("%Y-%m-%d %I:%M:%S %p %Z") if at else missing


_ISO_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def eastern_display(value):
    """Format ISO instants in a presentation copy, without changing dates or text."""
    if isinstance(value, dict):
        return {(k.removesuffix("_utc") + "_et" if k.endswith("_utc") else k.replace(" (UTC)", " (ET)"))
                if isinstance(k, str) else k: eastern_display(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [eastern_display(item) for item in value]
    if isinstance(value, datetime) or isinstance(value, str) and _ISO_INSTANT.fullmatch(value):
        return eastern_timestamp(value, missing=value)
    return value


def valid_date(value):
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def expiration_date(session, dte):
    return (session + timedelta(days=dte)).isoformat() if dte is not None else None


def listed_dtes(feed, session):
    dates = {valid_date(row.get("expiry")) for row in feed.rows}
    return sorted((day - session).days for day in dates if day and day >= session)


def first_listed_dte(feed, ticker, session, now):
    if (not feed.snapshot or feed.error or feed_has_delay(feed) or feed.snapshot.meta.get("symbol") not in (None, ticker)
            or not 0 <= (now - feed.snapshot.received_at).total_seconds() <= 600
            or any(row.get("symbol") not in (None, ticker) for row in feed.rows)):
        return None
    return next(iter(listed_dtes(feed, session)), None)


def filter_expiration(rows, session, dte):
    if dte is None:
        return rows
    target = expiration_date(session, dte)
    return [row for row in rows if row.get("expiry") == target]


def interval_length(interval):
    return timedelta(minutes=int(interval[:-1])) if interval.endswith("m") else timedelta(hours=1)


def closed_flow_rows(rows, session, now, interval):
    """Validate interval bounds and remove the forming bar or another session."""
    bounds = _bounds(session.isoformat())
    if not bounds:
        return []
    opened, closed = bounds
    width = interval_length(interval)
    selected = {}
    duplicates = set()
    for row in rows:
        stamp = time_or_none(row.get("time"))
        if not stamp or not opened <= stamp or stamp + width > min(closed, now):
            continue
        if row.get("closed") is False or row.get("forming") or row.get("stale") or row.get("delayed"):
            continue
        if (stamp - opened) % width or row.get("date") not in (None, session.isoformat()):
            continue
        if numeric(row.get("net_premium_usd")) is None:
            continue
        if stamp in selected:
            duplicates.add(stamp)
        selected[stamp] = {**row, "time": stamp.isoformat(), "date": session.isoformat()}
    return [selected[t] for t in sorted(selected) if t not in duplicates]


def closed_dark_flow(feed, ticker, session, now):
    """Keep completed 5m dark-pool aggregates only. No individual trade price can be inferred."""
    snap = feed.snapshot
    if not snap:
        return feed
    if snap.received_at > now or snap.meta.get("stale") or snap.meta.get("delayed") or feed_has_delay(feed):
        return Feed(error=FeedError("UNVERIFIED", "Block flow was stale, delayed or received after this view."))
    # This endpoint normally omits row symbols, relying on the single-symbol request.
    fields = {"symbol": ticker, "date": str(session), "interval": "5m", "venue": "dark_pool"}
    def compatible(record):
        return all(record.get(k) in (None, v) for k, v in fields.items())

    bounds = _bounds(session.isoformat())
    if not bounds or not compatible(snap.meta):
        return Feed(error=FeedError("UNVERIFIED", "Block flow returned a different scope or session."))
    opened, closed = bounds
    end = min(now, closed, snap.received_at)
    width = timedelta(minutes=5)
    bins, duplicates = {}, set()
    for row in feed.rows:
        stamp = time_or_none(row.get("time"))
        if (not stamp or stamp < opened or stamp + width > end or (stamp - opened) % width
                or not compatible(row) or row.get("forming") or row.get("closed") is False
                or row.get("stale") or row.get("delayed")):
            continue
        total = numeric(row.get("dark_notional_usd"))
        count = numeric(row.get("dark_prints"))
        if (total is None or total < 0 or count is None or not count.is_integer() or count < 0
                or any(row.get(k) is not None and numeric(row[k]) != 0
                       for k in ("exchange_notional_usd", "exchange_prints"))):
            continue
        if stamp in bins:
            duplicates.add(stamp)
        bins[stamp] = {"time": stamp.isoformat(), "date": str(session), "dark_prints": int(count),
                       "dark_notional_usd": total, "net_notional_usd": numeric(row.get("net_notional_usd"))}
    rows = [bins[t] for t in sorted(bins) if t not in duplicates]
    return replace(feed, snapshot=replace(snap, data=rows, meta={**snap.meta, **fields}))


def chart_flow_rows(rows, session, now, interval):
    """Build a 3m display interval from three consecutive closed 1m bins."""
    if interval != "3m":
        return closed_flow_rows(rows, session, now, interval)
    bounds = _bounds(session.isoformat())
    if bounds is None:
        return []
    minute = timedelta(minutes=1)
    width = 3 * minute
    opened, closed = bounds
    values = {utc(row["time"]): numeric(row["net_premium_usd"])
              for row in closed_flow_rows(rows, session, now, "1m")}
    result = []
    for start in values:
        if (start - opened) % width or start + width > min(now, closed):
            continue
        window = [values.get(start + i * minute) for i in range(3)]
        if None not in window:
            result.append({"time": start.isoformat(), "date": session.isoformat(), "net_premium_usd": sum(window)})
    return result


def timeline_issue(feed):
    """Check each source before slicing bars or subtracting expiry totals."""
    if not feed or not feed.snapshot:
        return None
    meta = feed.snapshot.meta
    rows = feed.rows
    # DemoStore uses synthetic metadata for charts. Keep that provenance
    # attached, but never mix individual sandbox rows into real timelines.
    if meta.get("sandbox") or display_only(feed.obj) or any(display_only(row) for row in rows):
        return FeedError("SANDBOX", "Simulated options flow cannot confirm live entries.")
    if meta.get("stale") or feed.obj.get("stale"):
        return FeedError("STALE", "Provider marked options flow stale.")
    if any(record.get("delayed") or record.get("realtime") is False
           or (record.get("delay_minutes") is not None and numeric(record["delay_minutes"]) != 0)
           for record in (meta, feed.obj, *rows)):
        return FeedError("DELAYED", "Provider reported delayed options flow.")
    return None


def _checked_timeline(feed, now, interval):
    if not feed.snapshot:
        return feed
    meta = feed.snapshot.meta
    issue = timeline_issue(feed)
    if not issue and feed.snapshot.received_at > now:
        issue = FeedError("WAITING", "Options flow was received after this scan.")
    if not issue and (any(meta.get(k) not in (None, interval) for k in ("interval", "timeframe")) or any(
            row.get("interval") not in (None, interval) for row in feed.rows)):
        issue = FeedError("INTERVAL", "Provider returned a different flow interval.")
    if not issue:
        return feed
    if issue.status == "SANDBOX":
        meta = {**meta, "synthetic": True}
    return replace(feed, snapshot=replace(feed.snapshot, data=[], meta=meta), error=issue)


def exact_timeline(upper, lower, session, now, interval, *, symbol=None):
    """Recover one DTE by subtracting additive buckets at matching timestamps."""
    upper = _checked_timeline(upper, now, interval)
    lower = _checked_timeline(lower, now, interval)
    loading = upper.loading or lower.loading
    simulated = next((feed for feed in (upper, lower) if simulated_feed(feed)), None)
    issue = upper.error or lower.error
    if not issue and symbol and any(feed.snapshot and (feed.snapshot.meta.get("symbol") not in (None, symbol) or
            any(row.get("symbol") not in (None, symbol) for row in feed.rows)) for feed in (upper, lower)):
        issue = FeedError("CHECK SYMBOL", "The two expiry totals did not identify the selected ticker.")
    if issue or not upper.snapshot or not lower.snapshot:
        # Preserve provenance on failed pairs too. The opening price-only
        # fallback distinguishes simulated evidence from absent real flow.
        snap = replace(simulated.snapshot, data=[]) if simulated else None
        return Feed(snap, issue, loading)
    latest = max(upper.snapshot.received_at, lower.snapshot.received_at)
    if abs((upper.snapshot.received_at - lower.snapshot.received_at).total_seconds()) > 75:
        snap = replace(simulated.snapshot, data=[]) if simulated else None
        return Feed(snap, FeedError("WAITING", "Waiting for both expiry totals to refresh together."), loading)
    a = closed_flow_rows(upper.rows, session, min(now, upper.snapshot.received_at), interval)
    b = closed_flow_rows(lower.rows, session, min(now, lower.snapshot.received_at), interval)
    before = {row["time"]: row for row in b}
    fields = ("call_premium_usd", "put_premium_usd", "net_premium_usd", "net_delta_usd", "prints")
    result = []
    for row in a:
        match = before.get(row["time"])
        if match is None:
            continue
        values = {}
        for key in fields:
            x, y = numeric(row.get(key)), numeric(match.get(key))
            values[key] = x - y if x is not None and y is not None else None
        # Higher DTE threshold is a superset. A negative count implies out-of-sync data.
        if values["prints"] is not None and values["prints"] < 0:
            continue
        result.append({"time": row["time"], "date": row["date"], "price": row.get("price"), **values})
    delay = max(numeric(feed.snapshot.meta.get("delay_minutes")) or 0 for feed in (upper, lower))
    return Feed(Snapshot(result, {"date": str(session), "interval": interval, "matched_intervals": len(result), "delay_minutes": delay,
                                  "synthetic": bool(simulated),
                                  "source_intervals": max(len(a), len(b))}, latest), loading=upper.loading or lower.loading)


def scope_timeline(fetch, now, dte, *, symbol=None, interval="5m", session=None, first_dte=None):
    selected = session or active_session(now)
    params = {"symbol": symbol, "interval": interval, "date": str(session) if session else None}
    # An up-to-DTE total covers exactly one expiry when a current listing
    # verifies that no earlier expiry exists for this symbol.
    if dte is None or dte == 0 or symbol and dte == first_dte:
        feed = _checked_timeline(fetch("timeline", dte=dte, **params), now, interval)
        if not feed.snapshot:
            return feed
        if symbol and feed.snapshot.meta.get("symbol") not in (None, symbol):
            return replace(feed, snapshot=replace(feed.snapshot, data=[]),
                           error=FeedError("CHECK SYMBOL", "Options flow response identified a different ticker."))
        rows = closed_flow_rows(same_ticker(feed.rows, symbol) if symbol else feed.rows, selected, min(now, feed.snapshot.received_at), interval)
        return Feed(Snapshot(rows, {**feed.snapshot.meta, "interval": interval}, feed.snapshot.received_at, feed.snapshot.cursor), feed.error, feed.loading)
    upper = fetch("timeline", dte=dte, **params)
    lower = fetch("timeline", dte=dte - 1, **params)
    return exact_timeline(upper, lower, selected, now, interval, symbol=symbol)


def quote_row(feed, ticker):
    rows = feed.rows or ([feed.obj] if feed.obj else [])
    return next((row for row in rows if str(row.get("symbol", "")).upper() == ticker), {})


def exposure_obj(feed, ticker, greek):
    obj = feed.obj
    if obj.get("symbol") not in (ticker, None) or obj.get("greek") not in (greek, None):
        return {}
    return obj


def same_ticker(rows, ticker):
    return [row for row in rows if row.get("symbol") in (None, ticker)]


def session_rows(rows):
    """Use the latest dated session if an endpoint supplies more than one."""
    sessions = []
    for row in rows:
        ts = time_or_none(row.get("time"))
        sessions.append(valid_date(row.get("date")) or (ts.astimezone(ET).date() if ts else None))
    dates = [day for day in sessions if day is not None]
    if not dates:
        return rows
    latest = max(dates)
    return [row for row, day in zip(rows, sessions) if day == latest]


def source_stamp(name, feed, ticker=None):
    """Keep provider observation and HTTP receipt times separate."""
    if not feed.snapshot:
        return None
    if name in ("quotes", "indices") and ticker:
        q = quote_row(feed, ticker)
        return time_or_none(field(q, "price_at", "time")) or valid_date(q.get("date"))
    if name == "exposure":
        return time_or_none(feed.obj.get("time")) or valid_date(feed.obj.get("date"))
    if name == "volatility":
        # An as_of wrapper can be only an API reply time. The session still
        # tells us whether a surface is from today's or an earlier close.
        return valid_date(feed.obj.get("date")) or valid_date(feed.snapshot.meta.get("date"))
    fields = {"bars": ("time", "t"), "timeline": ("time",), "flow": ("time",),
              "dark_flow": ("time",), "signals": ("fired_at",), "chain": ("updated_at",)}
    if name in fields:
        stamps = [ts for row in feed.rows if (ts := time_or_none(field(row, *fields[name])))]
        if stamps:
            stamp = max(stamps)
            # Timeline rows are labeled by interval start; display the actual
            # completed bar time so a 10:05-10:10 bar is not shown as 10:05.
            if name in ("timeline", "dark_flow"):
                interval = feed.snapshot.meta.get("interval")
                if interval in ("1m", "3m", "5m", "15m", "1h"):
                    stamp += interval_length(interval)
            return stamp
    days = [d for row in feed.rows if (d := valid_date(row.get("date")))]
    return max(days) if days else valid_date(field(feed.snapshot.meta, "date", "session"))


def feed_has_delay(feed):
    return bool(feed.snapshot and (numeric(feed.snapshot.meta.get("delay_minutes")) or 0) > 0)


def completed_boundary(now, session, width):
    bounds = _bounds(session.isoformat())
    if not bounds or now < bounds[0] + width:
        return None
    opened, closed = bounds
    return opened + ((min(now, closed) - opened) // width) * width


def status(name, feed, now, ticker=None, *, preview=False, paused=False):
    stamp = source_stamp(name, feed, ticker)
    display = et_time(stamp) if isinstance(stamp, datetime) else stamp.isoformat() if stamp else "—"
    if preview:
        return "DEMO", display
    if feed.error:
        return ("CACHED" if feed.snapshot else feed.error.status), display
    if not feed.snapshot:
        return ("PAUSED" if paused else "LOADING"), display
    if paused:
        return "PAUSED", display
    if feed_has_delay(feed):
        return "DELAYED", display
    if name == "exposure":
        from dealer_integrity import observation_issue
        if issue := observation_issue(feed, now):
            return ("DELAYED" if issue == "Delayed or stale" else "CHECK DATA"), display
    if name in ("quotes", "indices") and not quote_row(feed, ticker):
        return "NO QUOTE", display
    if not feed.rows and not feed.obj:
        return "NO RECORDS", display
    today = now.astimezone(ET).date()
    if isinstance(stamp, datetime):
        age = (now - stamp).total_seconds()
        if age < -5:
            return "CHECK TIME", display
        if stamp.astimezone(ET).date() < today:
            return "PRIOR SESSION", display
        if name in ("flow", "signals"):
            return "TAPE", display
        if name in ("quotes", "indices", "bars", "chain", "exposure", "timeline", "dark_flow"):
            threshold = 420 if name == "exposure" else 120 if name in ("quotes", "indices") else 150
            if name in ("timeline", "dark_flow"):
                interval = feed.snapshot.meta.get("interval", "5m")
                threshold = interval_length(interval).total_seconds() + 60 if interval in ("1m", "3m", "5m", "15m", "1h") else 360
            if name in ("quotes", "indices") and quote_row(feed, ticker).get("stale") is True:
                return "AGED", display
            return ("RECENT" if age <= threshold else "AGED"), display
    elif isinstance(stamp, date):
        return ("PRIOR SESSION" if stamp < today else "SESSION DATA"), display
    return "SNAPSHOT", display


@lru_cache(maxsize=96)
def _bounds(day):
    return rth_bounds(day)


def price_bars(feed, ticker, now, *, daily=False):
    if feed.snapshot and feed.snapshot.meta.get("symbol") not in (None, ticker):
        return []
    parsed = {}
    for row in same_ticker(feed.rows, ticker):
        stamp = time_or_none(field(row, "time", "t"))
        if stamp is None:
            continue
        day = stamp.date() if daily else stamp.astimezone(ET).date()
        bounds = _bounds(day.isoformat())
        if not bounds or row.get("closed") is False or row.get("forming") is True:
            continue
        if daily:
            if bounds[1] > now:
                continue
        elif stamp.second or stamp.microsecond or not bounds[0] <= stamp or stamp + timedelta(minutes=1) > min(now, bounds[1]):
            continue
        o, h, l, c = (positive(field(row, key, short)) for key, short in
                      (("open", "o"), ("high", "h"), ("low", "l"), ("close", "c")))
        if None in (o, h, l, c) or not (l <= min(o, c) <= max(o, c) <= h):
            continue
        volume = None if ticker in INDICES else numeric(field(row, "volume", "v"))
        parsed[stamp] = {"time_utc": stamp.isoformat(), "open": o, "high": h, "low": l, "close": c,
                         "volume": volume if volume is not None and volume >= 0 else None,
                         "vwap": None if ticker in INDICES else positive(row.get("vwap")), "closed": True}
    return [parsed[stamp] for stamp in sorted(parsed)]


def chart_buckets(bars, minutes, *, estimate_vwap=False):
    """Aggregate complete RTH buckets and compute true session VWAP where supported."""
    groups = {}
    day = None
    total_volume = total_notional = 0
    estimated_volume = estimated_notional = 0
    vwap_complete = False
    estimate_complete = False
    expected = None
    for bar in bars:
        stamp = utc(bar["time_utc"])
        local_day = stamp.astimezone(ET).date()
        bounds = _bounds(local_day.isoformat())
        if not bounds:
            continue
        if local_day != day:
            day = local_day
            total_volume = total_notional = 0
            estimated_volume = estimated_notional = 0
            vwap_complete = True
            estimate_complete = estimate_vwap
            expected = bounds[0]
        volume, vwap = bar.get("volume"), bar.get("vwap")
        if expected != stamp or volume is None or (volume > 0 and vwap is None):
            vwap_complete = False
        if vwap_complete and volume > 0:
            total_volume += volume
            total_notional += vwap * volume
        if estimate_complete:
            estimate_complete = expected == stamp and volume is not None
            if estimate_complete and volume > 0:
                estimated_volume += volume
                estimated_notional += volume * (bar["high"] + bar["low"] + bar["close"]) / 3
        expected = stamp + timedelta(minutes=1)
        offset = int((stamp - bounds[0]).total_seconds() // 60)
        bucket = bounds[0] + timedelta(minutes=minutes * (offset // minutes))
        groups.setdefault(bucket, []).append((stamp, bar, total_notional / total_volume if vwap_complete and total_volume else None,
                                              estimated_notional / estimated_volume if estimate_complete and estimated_volume else None))
    result = []
    for stamp, group in sorted(groups.items()):
        if len(group) != minutes or any(row[0] != stamp + timedelta(minutes=i) for i, row in enumerate(group)):
            continue
        values = [row[1] for row in group]
        volumes = [bar.get("volume") for bar in values]
        result.append({"time_utc": stamp.isoformat(), "open": values[0]["open"], "close": values[-1]["close"],
                       "high": max(row["high"] for row in values), "low": min(row["low"] for row in values),
                       "volume": sum(volumes) if None not in volumes else None, "session_vwap": group[-1][2]})
        if estimate_vwap:
            result[-1]["estimated_session_vwap"] = group[-1][3] if group[-1][2] is None else None
    return result


def snapshot_forecast_gate(quote, candles, quote_feed, bar_feed, now, paused=False):
    session = session_state(now)
    reasons = []
    if session["status"] != "OPEN":
        reasons.append("Waiting for the regular session.")
    if paused:
        reasons.append("Polling is paused.")
    quote_stamp = time_or_none(field(quote, "price_at", "time"))
    today = now.astimezone(ET).date()
    if not quote_stamp or quote_stamp.astimezone(ET).date() != today or not -5 <= (now - quote_stamp).total_seconds() <= 120:
        reasons.append("Waiting for a current Tradytics quote timestamp.")
    delay = numeric(field(quote, "delay_minutes"))
    bar_delay = numeric(bar_feed.snapshot.meta.get("delay_minutes")) if bar_feed.snapshot else None
    quote_delay = numeric(quote_feed.snapshot.meta.get("delay_minutes")) if quote_feed.snapshot else None
    if any(value is not None and value > 0 for value in (delay, bar_delay, quote_delay)):
        reasons.append("Tradytics reports delayed data.")
    if quote.get("stale") is True or quote.get("session") not in (None, "regular"):
        reasons.append("Waiting for the current regular-session price.")
    if quote_feed.error or bar_feed.error:
        reasons.append("A price or candle request is waiting to recover.")
    if len(candles) < 121:
        reasons.append("At least 121 completed one-minute candles are needed.")
    else:
        bar_close = utc(candles[-1]["time_utc"]) + timedelta(minutes=1)
        if bar_close.astimezone(ET).date() != today or not 0 <= (now - bar_close).total_seconds() <= 150:
            reasons.append("Waiting for a recent completed one-minute candle.")
    return session, reasons


def flow_side(row):
    side = row.get("side")
    if side in ("bought", 1, "1"):
        return "Bought"
    if side in ("sold", -1, "-1"):
        return "Sold"
    if side in ("mid", 0, "0"):
        return "Mid"
    return "Unknown"


def display_exposure_unit(obj):
    unit = obj.get("unit")
    return GREEK_UNITS.get(unit, str(unit) if isinstance(unit, str) and len(unit) < 40 else "unit unavailable")

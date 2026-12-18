"""Read-only ES/MES activity for SPX; futures prices never replace index prices."""
from datetime import timedelta
import re
from data_utils import DataError, number, records, reported_delay, utc
from market_session import rth_bounds


def webull_price_denial(error):
    """Only return a fixed label for a confirmed price request HTTP 403."""
    if not error or not re.search(r"\bHTTP 403\b", str(error)):
        return None
    for stage in ("contracts", "candles", "snapshot"):
        if str(error).startswith("Futures " + stage + ":"):
            return stage
    return "price"


def footprint_distribution(row, buy_total, sell_total):
    """Preserve actual price bins only if both sides reconcile to the provider totals."""
    from terminal_data import numeric
    bins = {}
    for side, expected in (("buy_detail", buy_total), ("sell_detail", sell_total)):
        detail = row.get(side)
        if not isinstance(detail, dict):
            return {}
        total = 0.
        for key, value in detail.items():
            price, volume = numeric(key), numeric(value)
            if price is None or price <= 0 or volume is None or volume < 0:
                return {}
            total += volume
            bins[price] = bins.get(price, 0.) + volume
        if abs(total-expected) > max(1e-6, expected*1e-9):
            return {}
    return {str(price): volume for price, volume in bins.items() if volume > 0}


def choose_contract(rows, root, day):
    choices = [r for r in rows if isinstance(r, dict) and r.get('code') == root
               and re.fullmatch(re.escape(root) + r'[HMUZ][0-9]{1,2}', str(r.get('symbol', '')))
               and r.get('status') == 'OC'
               and str(r.get('last_trading_date', '')) >= str(day)]
    if not choices:
        raise DataError(f'No active {root} contract returned by Webull')
    return min(choices, key=lambda r: (str(r['last_trading_date']), str(r['symbol'])))['symbol']


def verified_bar_entitlement(payload, snapshot, contract, now):
    """Bars omit delay metadata; an exact, current snapshot can verify the same contract's price feed."""
    from terminal_data import positive, time_or_none
    delay = reported_delay(payload, contract)
    if delay is not None:
        if delay != 0:
            raise DataError("Futures candles are delayed.")
        return payload
    rows = records(snapshot, contract)
    quote = rows[0] if len(rows) == 1 else {}
    at = time_or_none(quote.get("quote_time")) or time_or_none(quote.get("last_trade_time"))
    if (quote.get("symbol") != contract or reported_delay(snapshot, contract) != 0
            or not positive(quote.get("price")) or not at or not timedelta(0) <= now-at <= timedelta(seconds=90)):
        raise DataError("Futures candles: exact-contract real-time snapshot entitlement unverified.")
    return {"symbol":contract, "delay_minutes":0, "result":records(payload,contract)}


def activity(bars_payload, footprint_payload, contract, now, day, *, session_bounds=None):
    bounds = session_bounds or rth_bounds(day)
    if not bounds or reported_delay(bars_payload, contract) != 0:
        raise DataError('Futures bars require explicit zero-delay data and a regular session')
    from terminal_data import positive
    bars = {}
    prices = {}
    for row in records(bars_payload, contract):
        stamp = utc(row.get('time'))
        if stamp.second or stamp.microsecond or not bounds[0] <= stamp < bounds[1] or stamp + timedelta(minutes=1) > now:
            continue
        if row.get("forming") or row.get("closed") is False:
            continue
        prices[stamp] = {key: positive(row.get(key)) for key in ("open", "high", "low", "close")}
        bars[stamp] = number(row.get('volume'), 'futures contracts', minimum=0)
    points = [{'time': (stamp + timedelta(minutes=1)).isoformat(), 'volume': volume,
               **prices[stamp], 'delta': None, 'cvd': None} for stamp, volume in sorted(bars.items())]
    if session_bounds is not None:
        return points  # The separate cash-hours footprint is never a Globex input.
    signed = footprint_points(footprint_payload, contract, now, day)
    return merge_footprint(points, signed) if signed else points


def footprint_points(payload, contract, now, day):
    """Only finalized exact-session and explicitly zero-delay provider prints."""
    bounds = rth_bounds(day)
    if payload is None or not bounds or reported_delay(payload, contract) != 0:
        return []
    points = {}
    duplicate = set()
    for row in records(payload, contract):
        try:
            stamp = utc(row.get("time"))
            if (stamp.second or stamp.microsecond or not bounds[0] <= stamp < bounds[1]
                    or stamp + timedelta(minutes=1) > now or row.get("forming") or row.get("closed") is False
                    or row.get("symbol", contract) != contract):
                continue
            buy = number(row.get("buy_total"), "buy contracts", minimum=0)
            sell = number(row.get("sell_total"), "sell contracts", minimum=0)
        except DataError:
            continue
        if stamp in points:
            duplicate.add(stamp)
        points[stamp] = dict(time=(stamp + timedelta(minutes=1)).isoformat(), delta=buy-sell, volume=buy+sell)
        distribution = footprint_distribution(row, buy, sell)
        if distribution:
            points[stamp]["volume_at_price"] = distribution
    return [points[stamp] for stamp in sorted(points) if stamp not in duplicate]


def merge_footprint(bars, signed):
    """Never substitute unsigned volume, a different minute, or a different source."""
    by_time = {point["time"]: point for point in signed}
    result, cumulative, previous = [], 0, None
    for bar in bars:
        stamp = utc(bar["time"])
        point = by_time.get(bar["time"])
        delta = point["delta"] if point and point["volume"] <= bar["volume"] * 1.1 else None
        if delta is None or (previous and stamp - previous != timedelta(minutes=1)):
            cumulative = 0
        if delta is not None:
            cumulative += delta
        result.append({**bar, "delta": delta, "cvd": cumulative if delta is not None else None})
        previous = stamp
    return result


def price_confirmation(points, close, contract):
    """Two exact consecutive completed futures closes, on the cash-index clock."""
    from early_flow import window
    if not close or not contract:
        return None
    a,b = window(points,"close",[close-timedelta(minutes=1),close])
    if a is None or b is None or min(a,b)<=0:
        return None
    return {"symbol":contract, "at":close.isoformat(), "change_pct":100*(b/a-1),
            "direction":int(b>a)-int(b<a), "source":"Webull"}


def recent_pressure(points, close, *, count=10):
    """Return a synchronized footprint window; never derive delta from OHLCV."""
    from terminal_data import time_or_none
    target = time_or_none(close)
    if target is None:
        return None
    matching = [p for p in points if time_or_none(p.get('time')) is not None
                and time_or_none(p['time']) <= target]
    tail = matching[-count:]
    if (len(tail) != count or time_or_none(tail[-1]['time']) != target
            or any(time_or_none(b['time']) - time_or_none(a['time']) != timedelta(minutes=1)
                   for a, b in zip(tail, tail[1:]))
            or any(p.get('delta') is None for p in tail)):
        return None
    return {'delta': sum(p['delta'] for p in tail), 'close': target.isoformat(),
            'volume': sum(p['volume'] for p in tail), 'count': count}


def standalone_footprint_health(feed, root, contract, close, now):
    # The raw footprint endpoint is independent of the futures candle entitlement.
    health = pressure_health(feed, contract, close, now)
    if not re.fullmatch(re.escape(root) + r"[HMUZ][0-9]{1,2}", contract):
        health["status"] = "unverified"
    elif getattr(feed.error, "status", None) == "FOOTPRINT ACCESS DENIED":
        health["status"] = "denied"
    return health


def pressure_health(feed, symbol, close, now, *, future=False, disabled=False):
    """Three observed signed closes establish source availability. Ten remain necessary for the 10m CVD."""
    from terminal_data import numeric, time_or_none
    from v3_provenance import simulated_feed
    snap = feed.snapshot if feed else None
    meta = snap.meta if snap else {}
    obj = feed.obj if snap else {}
    contract = obj.get("contract") if future else symbol
    received = time_or_none(obj.get("footprint_received_at")) if future else (snap.received_at if snap else None)
    expected = time_or_none(close)
    error = str(feed.error) if feed and feed.error else ""
    fp_state = obj.get("footprint_status", "")
    points = [p for p in obj.get("points",[]) if numeric(p.get("delta")) is not None]
    latest = max((t for p in points if (t:=time_or_none(p.get("time")))), default=None)
    times = [expected - timedelta(minutes=i) for i in (2,1,0)] if expected else []
    from early_flow import window
    count = sum(v is not None for v in window(points,"delta",times))
    if disabled:
        status = "disabled"
    elif "DENIED" in fp_state or "403" in error or "NOT_SUBSCRIBED" in error:
        status = "denied"
    elif "unverified" in error.lower() or "zero-delay" in error.lower():
        status = "unverified"
    elif error or fp_state in ("READ ERROR","DATA ERROR","COOLDOWN","WEBULL UNAVAILABLE"):
        status = "error"
    elif not snap:
        status = "missing"
    elif (simulated_feed(feed) or meta.get("delay_minutes") != 0 or not contract or meta.get("symbol") != contract or
          future and not re.fullmatch(re.escape(symbol)+r"[HMUZ][0-9]{1,2}",str(contract))):
        status = "unverified"
    elif not received or not latest or not expected:
        status = "missing"
    elif received>now or snap.received_at>now or latest>received:
        status = "unverified"
    elif latest<expected or (now-received).total_seconds()>90:
        status = "late"
    else:
        status = "aligned" if count==3 else "missing"
    def fmt(t):
        return t.isoformat() if t else None
    return dict(status=status,source="Webull",contract=contract,expected_close=fmt(expected),
                latest_close=fmt(latest),received_at=fmt(received),confirmed_minutes=count)

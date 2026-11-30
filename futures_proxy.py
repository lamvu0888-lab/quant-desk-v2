"""Read-only ES/MES activity for SPX; futures prices never replace index prices."""
from datetime import timedelta
from data_utils import DataError, number, records, reported_delay, utc
from market_session import rth_bounds


def choose_contract(rows, root, day):
    choices = [r for r in rows if isinstance(r, dict) and r.get('code') == root
               and str(r.get('symbol', '')).startswith(root) and r.get('status') == 'OC'
               and str(r.get('last_trading_date', '')) >= str(day)]
    if not choices:
        raise DataError(f'No active {root} contract returned by Webull')
    return min(choices, key=lambda r: (str(r['last_trading_date']), str(r['symbol'])))['symbol']


def activity(bars_payload, footprint_payload, contract, now, day):
    bounds = rth_bounds(day)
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
    delta = {}
    if footprint_payload is not None and reported_delay(footprint_payload, contract) == 0:
        for row in records(footprint_payload, contract):
            stamp = utc(row.get('time'))
            if stamp not in bars or row.get('buy_total') is None or row.get('sell_total') is None:
                continue
            buy, sell = number(row['buy_total'], 'buy contracts', minimum=0), number(row['sell_total'], 'sell contracts', minimum=0)
            if buy + sell <= bars[stamp] * 1.1:
                delta[stamp] = buy - sell
    points, cumulative, previous = [], 0, None
    for stamp, volume in sorted(bars.items()):
        if stamp not in delta or (previous and stamp - previous != timedelta(minutes=1)):
            cumulative = 0
        if stamp in delta:
            cumulative += delta[stamp]
        points.append({'time': (stamp + timedelta(minutes=1)).isoformat(), 'volume': volume,
                       **prices[stamp], 'delta': delta.get(stamp), 'cvd': cumulative if stamp in delta else None})
        previous = stamp
    return points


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

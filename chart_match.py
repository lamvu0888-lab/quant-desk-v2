"""Read-only session analogs. Inputs are already scoped and cut off by the caller.

Minutes count completed regular-session bars from the open. At minute k, the
last visible price is close[k-1]. Only after choosing the best match in a prior
session do we calculate outcomes. Scores measure resemblance, never hit odds.
"""
from datetime import timedelta

import numpy as np

from data_utils import DataError
from kli_review import valid_bar
from market_session import rth_bounds
from profile_context import _usable
from terminal_data import numeric, positive, time_or_none, valid_date

MINUTE = timedelta(minutes=1)
WINDOWS = {1: 20, 3: 10}
TOLERANCE = 30
HORIZON = 15
MIN_CORR = .70
FEATURES = ("gamma", "flow", "cvd", "profile", "vwap", "ema", "regime")


def _session(symbol, day, bars, source=None):
    """Enforce one uninterrupted prefix, and a whole session for each archive."""
    try:
        session = valid_date(day)
        bounds = rth_bounds(session) if session and session.isoformat() == day else None
    except DataError:
        return None
    if not bounds or not isinstance(bars, (list, tuple)) or not bars:
        return None
    opened, closed = bounds
    length = (closed - opened) // MINUTE
    if len(bars) > length or source and len(bars) != length:
        return None
    broker = source
    fast = slow = None
    amount = volume = 0.
    use_vwap = symbol != "SPX"
    data = []
    for i, row in enumerate(bars):
        if not valid_bar(row):
            return None
        if row.get("source") is not None:
            broker = broker or row["source"]
            if broker not in ("Webull", "Schwab") or row["source"] != broker:
                return None
        if (not _usable(row, symbol, broker) or row.get("simulated")
                or row.get("closed", not source) is not True
                or time_or_none(row.get("time_utc")) != opened + i*MINUTE):
            return None
        price = row["close"]
        # Session-reset EMA(9) and EMA(21) on the one-minute closes.
        fast = price if i == 0 else fast + (price-fast)/5
        slow = price if i == 0 else slow + (price-slow)/11
        ema = float(np.sign(fast-slow)) if i >= 20 else None
        # Do not substitute typical price or a time average for a missing VWAP.
        vwap = None
        if use_vwap:
            size, avg = numeric(row.get("volume")), positive(row.get("vwap"))
            if size is None or size < 0 or (size and (not avg or not row["low"] <= avg <= row["high"])):
                use_vwap = False
            else:
                volume += size
                amount += size*(avg or 0.)
                if volume:
                    vwap = float(np.sign(price - amount/volume))
        data.append((row["open"], price, ema, vwap))
    return np.asarray(data, dtype=float)


def _point(data, k, interval, context, symbol):
    """Features at minute k. Never read a partial 3m or 5m candle."""
    end = k - k % interval
    start = end - WINDOWS[interval]*interval
    prices = data[start+interval-1:end:interval, 1]
    if np.ptp(prices) <= prices[0]*1e-12:
        return None
    path = (prices - prices.mean()) / prices.std()
    # Signed efficiency over the last four finished five-minute candles.
    stop = k - k % 5
    five = data[stop-20:stop]
    moves = np.diff(five[4::5, 1], prepend=five[0, 0])
    distance = np.abs(moves).sum()
    regime = float(moves.sum()/distance) if distance else 0.
    context = context if isinstance(context, dict) else {}
    features = {}
    for key in FEATURES:
        value = numeric(context.get(key))
        features[key] = value if value is not None and -1 <= value <= 1 else None
    features["ema"] = numeric(data[k-1, 2])
    features["regime"] = regime
    if symbol == "SPX":
        features["vwap"] = None
    elif features["vwap"] is None:
        features["vwap"] = numeric(data[k-1, 3])
    return dict(minute=k, path=path.tolist(), features=features)


def _best(symbol, data, interval, query, snapshots):
    minute = query["minute"]
    first = max(WINDOWS[interval]*interval, minute-TOLERANCE)
    last = min(len(data)-HORIZON, minute+TOLERANCE)
    # Match the same phase of a 3m candle as the live query. Forward changes
    # and contextual readings are measured from k, including the extra 0-2m.
    first += (minute-first) % interval
    winner = None
    for k in range(first, last+1, interval):
        prior = _point(data, k, interval, snapshots.get(k), symbol)
        if not prior:
            continue
        corr = float(np.dot(query["path"], prior["path"]) / WINDOWS[interval])
        if corr < MIN_CORR:
            continue
        corr = min(corr, 1.)
        a, b = query["features"], prior["features"]
        shared = [key for key in FEATURES if a[key] is not None and b[key] is not None]
        # Fixed context budget. Missing inputs cannot improve a match's score.
        agreement = sum(1 - abs(a[key]-b[key])/2 for key in shared)
        score = 70*corr + 10*(1-abs(k-minute)/TOLERANCE) + 20*agreement/len(FEATURES)
        if winner is None or score > winner["score"]:
            winner = dict(prior, corr=corr, score=score, shared=shared)
    return winner


def _forward(data, k):
    closes = data[k-1:k+HORIZON, 1]
    return (100*(closes/closes[0] - 1)).tolist()


def match(symbol, day, bars, history, *, interval=1, context=None, contexts=None):
    """Find one match per earlier day and a same-clock control independent of rank.

    bars is the session prefix through the last confirmed close. history uses
    warning_history.archive's day -> (provider, minutes) mapping. Optional
    observations use the caller's validated, point-in-time signed readings.
    """
    out = dict(available=False, reason="", current={}, matches=[], baseline=[], eligible=0)
    if symbol not in ("SPX", "SPY", "QQQ") or type(interval) is not int or interval not in WINDOWS:
        return dict(out, reason="Choose SPX, SPY or QQQ and a 1m or 3m chart.")
    required = WINDOWS[interval]*interval
    if not bars or len(bars) < required:
        return dict(out, reason=f"Waiting for {required} completed minutes from the session open.")
    data = _session(symbol, day, bars)
    if data is None:
        return dict(out, reason="Need verified, uninterrupted cash candles from the session open.")
    minute = len(data)
    current = _point(data, minute, interval, context, symbol)
    if not current:
        return dict(out, reason="The selected closes are flat. Waiting for a measurable pattern.")
    out["current"] = dict(current, day=day)
    contexts = contexts if isinstance(contexts, dict) else {}
    history = history if isinstance(history, dict) else {}
    for session, item in history.items():
        if (not isinstance(session, str) or session >= day or not isinstance(item, (tuple, list))
                or len(item) != 2 or item[0] not in ("Schwab", "Webull")):
            continue
        source, rows = item
        earlier = _session(symbol, session, rows, source)
        if earlier is None or len(earlier) < minute - TOLERANCE + HORIZON:
            continue
        out["eligible"] += 1
        snapshots = contexts.get(session)
        winner = _best(symbol, earlier, interval, current, snapshots if isinstance(snapshots, dict) else {})
        if winner:
            out["matches"].append(dict(winner, day=session, source=source,
                                       forward=_forward(earlier, winner["minute"])))
        if minute + HORIZON <= len(earlier):
            out["baseline"].append(dict(day=session, forward=_forward(earlier, minute)))
    out["matches"].sort(key=lambda row: (row["score"], row["day"]), reverse=True)
    if not out["eligible"]:
        out["reason"] = "No earlier complete sessions cover this time and the next 15 minutes."
    elif not out["matches"]:
        out["reason"] = f"No earlier window reached the {MIN_CORR:.2f} price correlation minimum."
    else:
        out["available"] = True
    return out

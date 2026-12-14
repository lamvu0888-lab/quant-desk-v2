"""Point-in-time session volume profiles for paper research only."""
from collections import Counter
from datetime import timedelta
import math
import re

from kli_levels import _full, _minutes, _periods
from market_session import ET, rth_bounds
from terminal_data import numeric, positive, time_or_none
from v3_provenance import simulated_context, simulated_feed

MINUTE = timedelta(minutes=1)
ARCHIVE = "paper_rth_profile"


def distribution(bars, prints, opened, end, tick):
    """Use a complete print distribution or a separately labeled complete candle estimate."""
    times = [opened + i * MINUTE for i in range((end - opened) // MINUTE)]
    if not times:
        return None
    bins = Counter()
    exact = all(prints.get(t) for t in times)
    if exact:
        for t in times:
            for price, volume in prints[t].items():
                bins[round(float(price) / tick)] += volume
    else:
        rows = _full(bars, opened, end)
        if not rows or any(b["volume"] is None or b["volume"] < 0 for b in rows):
            return None
        for b in rows:
            price = b["vwap"] or (b["high"] + b["low"] + b["close"]) / 3
            bins[round(price / tick)] += b["volume"]
    prices = sorted(p for p in bins if bins[p] > 0)
    if not prices:
        return None
    peak = max(range(len(prices)), key=lambda i: bins[prices[i]])
    lo = hi = peak
    total = sum(bins.values())
    covered = bins[prices[peak]]
    while covered < .70 * total and (lo or hi < len(prices) - 1):
        if hi < len(prices) - 1 and (lo == 0 or bins[prices[hi+1]] > bins[prices[lo-1]]):
            hi += 1
            covered += bins[prices[hi]]
        else:
            lo -= 1
            covered += bins[prices[lo]]
    nodes = [prices[i] for i in range(1, len(prices)-1)
             if i != peak and bins[prices[i]] > max(bins[prices[i-1]], bins[prices[i+1]])
             and bins[prices[i]] >= .5 * bins[prices[peak]]]
    low_nodes = [prices[i] for i in range(1, len(prices)-1)
                 if bins[prices[i]] < min(bins[prices[i-1]], bins[prices[i+1]])
                 and bins[prices[i]] <= .25 * bins[prices[peak]]]
    return {"poc": round(prices[peak]*tick, 2), "val": round(prices[lo]*tick, 2),
            "vah": round(prices[hi]*tick, 2),
            "nodes": [round(p*tick, 2) for p in sorted(nodes, key=bins.get, reverse=True)[:2]],
            "low_volume_nodes": [round(p*tick, 2) for p in sorted(low_nodes, key=bins.get)[:2]],
            "method": "volume at price" if exact else "minute-bar approximation",
            "through": end.isoformat(), "minutes": len(times), "volume": total}


def verified(feed, symbol, asof):
    return bool(feed and feed.snapshot and not feed.error and not simulated_feed(feed)
                and feed.snapshot.meta.get("symbol") == symbol and feed.snapshot.meta.get("delay_minutes") == 0
                and feed.snapshot.received_at <= asof)


def print_bins(feed, symbol, asof):
    if not verified(feed, symbol, asof):
        return {}
    result = {}
    for point in feed.obj.get("points", []):
        end = time_or_none(point.get("time"))
        bins = point.get("volume_at_price") or {}
        if end and not end.second and not end.microsecond and end <= min(asof, feed.snapshot.received_at):
            start = end - MINUTE
            if start in result or not isinstance(bins, dict) or not all(positive(p) and positive(v) for p, v in bins.items()):
                result[start] = {}
            elif math.isclose(sum(float(v) for v in bins.values()), numeric(point.get("volume")) or 0, rel_tol=1e-9):
                result[start] = {str(p): float(v) for p, v in bins.items()}
    return result


def profile_test(profile, recent, plan, basis=0):
    """Test frozen edges against two later completed instrument bars. Positive basis = futures minus cash."""
    if not profile or len(recent) != 2:
        return {}
    side = plan.get("direction")
    if side not in (1, -1):
        return {}
    setup = str(plan.get("setup") or "").lower()
    reversal = any(key in setup for key in ("reversal", "sweep", "failed breakout", "key level rejection", "key level bounce"))
    edge = (profile["val"] if (side == 1) == reversal else profile["vah"]) - basis
    prior, bar = recent
    # Compare reactions in the original traded instrument, map only the output to cash.
    native_edge = edge + basis
    extreme = bar["low" if side == 1 else "high"]
    beyond = side * (bar["close"] - native_edge) > 0
    if reversal:
        supported = beyond and side * (extreme - native_edge) < 0
    elif "break" in setup and "retest" not in setup:
        supported = beyond and side * (prior["close"] - native_edge) <= 0
    elif "break" in setup:
        supported = beyond and side * (prior["close"] - native_edge) > 0 and side * (extreme-native_edge) <= 0
    elif "pullback" in setup or "vwap" in setup:
        supported = beyond and side * (extreme-native_edge) <= 0
    else:
        supported = None
    price = bar["close"] - basis
    entry, stop = positive(plan.get("entry")), positive(plan.get("stop"))
    levels = [profile["val"], profile["vah"], profile["poc"], *profile["nodes"]]
    obstacles = [p-basis for p in levels if side*(p-basis-price) > 0]
    distance = min((abs(p-price) for p in obstacles), default=None)
    target = positive(plan.get("tp1"))
    target_distance = side * (target-price) if target else None
    return {"supported": supported,
            "close_location": "above value" if bar["close"] > profile["vah"] else
                              "below value" if bar["close"] < profile["val"] else "inside value",
            "target_before_next_level": (distance is None or target_distance <= distance)
            if target_distance is not None and target_distance > 0 else None, "boundary": round(edge, 4), "poc_cash": round(profile["poc"]-basis, 4),
            "room_points": distance, "room_r": distance/abs(entry-stop)
            if distance is not None and entry and stop and entry != stop else None}


def capture(ctx, read, plans, *, archive=False, still_allowed=None):
    if ctx.ticker not in ("SPX", "SPY", "QQQ") or ctx.paused or simulated_context(ctx, read):
        return {}
    opened, closed = rth_bounds(ctx.session)
    expected = min(closed, ctx.now.replace(second=0, microsecond=0))
    snap = getattr(read.get("bars"), "snapshot", None)
    if (not read.get("bars_usable") or not snap or snap.received_at > ctx.now
            or time_or_none(read.get("minute_close")) != expected):
        return {"coverage": "Synchronized cash minutes unavailable"}
    cash = _minutes(read["candles"], ctx.ticker, ctx.now)
    recent = _full(cash, expected - 2*MINUTE, expected)
    if len(recent) != 2:
        return {"coverage": "Two completed cash minutes unavailable"}
    store = ctx.webull_store
    instrument, basis, feed = ctx.ticker, 0., None
    bars = cash
    source = ctx.price_provider if ctx.ticker != "SPX" else "Webull"
    sampled_start = None
    if instrument == "SPX":
        coverage = "Verified ES/MES futures bars unavailable"
        for root in ("ES", "MES"):
            futures = read.get("paper_futures_bars", {}).get(root)
            contract = futures.obj.get("contract") if futures else None
            if not re.fullmatch(root + r"[HMUZ]\d{1,2}", contract or "") or not verified(futures, contract, ctx.now):
                continue
            rows = []
            for row in futures.obj.get("points", []):
                end = time_or_none(row.get("time"))
                if end and end <= futures.snapshot.received_at:
                    rows.append({**row, "time_utc": (end-MINUTE).isoformat()})
            bars = _minutes(rows, contract, ctx.now)
            futures_recent = _full(bars, expected-2*MINUTE, expected)
            if len(futures_recent) != 2:
                coverage = "Futures and cash minute closes do not match"
                continue
            instrument = contract
            basis = futures_recent[-1]["close"] - recent[-1]["close"]
            recent = futures_recent
            if hasattr(store, "cached_futures_footprint"):
                _, feed = store.cached_futures_footprint(root, ctx.session)
            break
        else:
            if archive or not getattr(ctx, "schwab_store", None):
                return {"coverage": coverage}
            from schwab_profile import MIN_BARS, sample_window
            contract, rows, provider, status = sample_window(ctx)
            if len(rows) < MIN_BARS:
                return {"coverage": status}
            bars = _minutes(rows, contract, ctx.now)
            sampled_start = rows[0]["time_utc"]
            if not _full(bars, sampled_start, expected):
                return {"coverage": "Incomplete Schwab sample"}
            instrument, source = contract, provider
            basis = bars[expected-MINUTE]["close"] - recent[-1]["close"]
            recent = _full(bars, expected-2*MINUTE, expected)
    elif callable(getattr(store, "stock_footprint", None)):
        feed = store.stock_footprint(instrument, paused=True)
    prints = print_bins(feed, instrument, ctx.now)
    tick = .25 if ctx.ticker == "SPX" else .01
    if archive:
        if expected == closed:
            full = distribution(bars, prints, opened, closed, tick)
            if full and (still_allowed is None or still_allowed()):
                ctx.journal.insert(f"{ARCHIVE}:{instrument}:{ctx.price_provider}:{ctx.session}:{full['method']}", ctx.ticker, ARCHIVE, str(ctx.session),
                                   ctx.now, {"profile": full, "instrument": instrument, "source": ctx.price_provider
                                             if ctx.ticker != "SPX" else "Webull"})
        return {}
    # Freeze the developing profile before both test bars to avoid testing the breakout against itself.
    developing = distribution(bars, prints, sampled_start or opened, max(opened, expected-2*MINUTE), tick)
    if sampled_start and developing:
        from schwab_profile import BARS
        developing.update(start=sampled_start.isoformat(), volume_source=source)
        if source != BARS:
            developing["method"] = "Sampled quote estimate"
    _, prior, _ = _periods(ctx.session)
    previous_day = str(prior[0].astimezone(ET).date())
    archived = ctx.journal.records(ctx.ticker, ARCHIVE, scope=previous_day, limit=16)
    previous = None
    for row in archived:
        record = row["payload"]
        if (time_or_none(row["origin"]) <= ctx.now and record.get("instrument") == instrument
                and record.get("source") == source and record.get("profile")):
            if previous is None or record["profile"]["method"] == "volume at price":
                previous = record["profile"]
    previous = previous or distribution(bars, prints, *prior, tick)
    return {"instrument": instrument, "prints_source": "Webull" if prints else None, "session": str(ctx.session), "source": source,
            "basis": basis, "basis_at": expected.isoformat(), "prior": previous, "developing": developing,
            "tests": {family: {name: profile_test(profile, recent, plan, basis)
                               for name, profile in (("prior", previous), ("developing", developing))}
                      for family, plan in plans.items() if plan}}

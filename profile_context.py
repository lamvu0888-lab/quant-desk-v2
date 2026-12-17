"""Point-in-time RTH profiles for the chart and isolated structure research.

Inputs are normalized minute starts. The setup tests the last two *closed*
minutes against older levels. The chart can additionally show the whole
distribution through the latest completed minute. No provider refresh or
journal write belongs here.
"""
import math
import re

from cash_pair import CASH_SOURCES, feed_issue
from kli_levels import _full, _minutes
from market_session import ET, calendar, rth_bounds
from paper_session_profile import ARCHIVE, MINUTE, print_bins, verified
from terminal_data import numeric, positive, time_or_none
from v3_provenance import display_only, simulated_context

EXACT = "volume at price"
ESTIMATE = "minute-bar approximation"


def listed_contract(contract):
    """Require a named quarterly contract, never a continuous series or root."""
    return isinstance(contract, str) and bool(re.fullmatch(r"M?ES[HMUZ][0-9]{1,2}", contract))


def _empty(symbol, message):
    return dict(available=False, instrument=symbol if symbol in ("SPY", "QQQ") else "",
                coverage=message, basis=None, basis_at=None, through=None,
                prior=None, developing=None, current=None, migration=None)


def _usable(row, symbol, source=None):
    return (isinstance(row, dict) and not display_only(row) and not row.get("delayed")
            and not row.get("stale") and row.get("realtime") is not False
            and (source not in CASH_SOURCES or row.get("source") in (None, source))
            and (row.get("delay_minutes") is None or numeric(row["delay_minutes"]) == 0)
            and not row.get("forming") and row.get("closed") is not False
            and all(row.get(key, symbol) == symbol for key in ("symbol", "ticker", "contract")))


def _timely(row, end, asof):
    if "received_at" not in row:
        return True
    received = time_or_none(row["received_at"])
    return received is not None and end <= received <= asof


def _validated(rows, symbol, asof, *, source=None, preview=False, named=False):
    for row in rows:
        if not isinstance(row, dict) or not preview and not _usable(row, symbol, source):
            continue
        if named and not (row.get("symbol") or row.get("contract")):
            continue
        if "received_at" in row:
            at = time_or_none(row.get("time_utc"))
            if not at or not _timely(row, at+MINUTE, asof):
                continue
        yield row


def _width(span, tick):
    # Use readable 1/2/5 multiples, with at most ~48 bins across the range.
    ticks = max(1., span/(48*tick))
    unit = 10**math.floor(math.log10(ticks))
    return round(tick * next(n*unit for n in (1, 2, 5, 10) if n*unit >= ticks), 2)


def _profile(bars, prints, start, end, tick, basis, *, compare=None):
    """One distribution, never a mixture of prints and modeled minutes.

    Target about 48 intervals on a zero-anchored grid of whole ticks. For
    estimates, spread each minute's volume evenly across its low-to-high
    bins. This cannot identify actual trades at individual prices.
    """
    rows = _full(bars, start, end)
    if not rows:
        return None
    low, high = min(b["low"] for b in rows), max(b["high"] for b in rows)
    width = compare["bin_width"] if compare else _width(high-low, tick)
    first, last = round(low/width), round(high/width)
    volumes = [0.] * (last - first + 1)
    observed = [prints.get(start + i*MINUTE) for i in range(len(rows))]
    exact = (not compare or compare["method"] == EXACT) and all(
        bins and all(row["low"] <= float(p) <= row["high"] for p in bins)
        and (row["volume"] is None or math.isclose(sum(bins.values()), row["volume"], rel_tol=1e-9))
        for row, bins in zip(rows, observed))
    if exact:
        for bins in observed:
            for price, volume in bins.items():
                volumes[round(float(price)/width)-first] += volume
    else:
        for row in rows:
            if row["volume"] is None or row["volume"] < 0:
                return None
            lo, hi = round(row["low"]/width), round(row["high"]/width)
            for index in range(lo, hi+1):
                volumes[index-first] += row["volume"] / (hi-lo+1)

    total = sum(volumes)
    if not total or not math.isfinite(total):
        return None
    # Break POC ties nearest the volume-weighted center. Grow a contiguous
    # 70% value area, preferring the lower price on equal adjacent volume.
    # Empty bins are not evidence of a traded low-volume node.
    center = sum(i * (v/total) for i, v in enumerate(volumes))
    peak = max(range(len(volumes)), key=lambda i: (volumes[i], -abs(i-center)))
    lo = hi = peak
    covered = volumes[peak]
    while covered < .7 * total:
        if hi+1 < len(volumes) and (lo == 0 or volumes[hi+1] > volumes[lo-1]):
            hi += 1
            covered += volumes[hi]
        else:
            lo -= 1
            covered += volumes[lo]
    nodes, thin = [], []
    for i in range(1, len(volumes)-1):
        left, v, right = volumes[i-1:i+2]
        if i != peak and v > max(left, right) and v >= .5 * volumes[peak]:
            nodes.append(i)
        elif 0 < v < min(left, right) and v <= .25 * volumes[peak]:
            thin.append(i)

    def price(i):
        return round((first+i)*width-basis, 6)

    return dict(poc=price(peak), val=price(lo), vah=price(hi), nodes=[price(i) for i in nodes],
                low_volume_nodes=[price(i) for i in thin], high=round(high-basis, 6), low=round(low-basis, 6),
                method=EXACT if exact else ESTIMATE, minutes=len(rows), through=end.isoformat(),
                volume=round(total, 8), bin_width=width, bins=[[price(i), v] for i, v in enumerate(volumes)])


def _previous(journal, symbol, instrument, source, bounds, asof, basis):
    """A legacy summary retains its native levels. Never invent a histogram."""
    start, end = bounds
    scope = str(start.astimezone(ET).date())
    result = None
    for row in journal.records(symbol, ARCHIVE, scope=scope, limit=16):
        data = row.get("payload")
        origin = time_or_none(row.get("origin"))
        if (not isinstance(data, dict) or display_only(data) or display_only(row)
                or not origin or not end <= origin <= asof or row.get("scope") != scope
                or data.get("instrument") != instrument or data.get("source") != source):
            continue
        p = data.get("profile")
        if (not isinstance(p, dict) or display_only(p) or p.get("method") not in (EXACT, ESTIMATE)
                or time_or_none(p.get("through")) != end or p.get("minutes") != (end-start)//MINUTE
                or not positive(p.get("volume"))):
            continue
        keys = ("val", "poc", "vah")
        nodes = ("nodes", "low_volume_nodes")
        levels = [positive(p.get(k)) for k in keys]
        if (None in levels or levels != sorted(levels) or levels[0] <= basis
                or any(not isinstance(p.get(k), list) or
                       any(not positive(x) or float(x) <= basis for x in p[k]) for k in nodes)):
            continue
        result = dict(method=p["method"], through=end.isoformat(), minutes=p["minutes"],
                      volume=float(p["volume"]), archive=True, bins=[], bin_width=None,
                      **{k: round(float(p[k])-basis, 6) for k in keys},
                      **{k: [round(float(x)-basis, 6) for x in p[k]] for k in nodes})
        if p["method"] == EXACT:
            break
    return result


def _build(cash, session, asof, symbol, *, futures_bars=None, contract=None,
           prints=None, journal=None, source="Replay", preview=False, sampled_start=None):
    if symbol not in ("SPY", "QQQ", "SPX"):
        return _empty(symbol, "Unsupported instrument")
    bounds = rth_bounds(session)
    if not bounds or not asof or asof < bounds[0]+MINUTE:
        return _empty(symbol, "No completed regular minutes")
    opened, closed = bounds
    end = min(closed, asof.replace(second=0, microsecond=0))
    freeze = end - 2*MINUTE
    count = (end-opened)//MINUTE
    recent = max(opened, freeze-MINUTE)
    if not _full(cash, recent, end):
        return _empty(symbol, "Missing synchronized cash minutes")
    bars, instrument, basis, basis_at, tick = cash, symbol, 0., end, .01
    if symbol == "SPX":
        if not listed_contract(contract) or futures_bars is None:
            return _empty(symbol, "No synchronized ES/MES volume")
        if source != "Replay" and sampled_start is None:
            source = "Webull"
        instrument, tick = contract, .25
        bars = _minutes(_validated(futures_bars, contract, asof, source=source, named=True), contract, asof)
        if not _full(bars, recent, end):
            return _empty(symbol, "Futures and cash minute closes do not match")
        # A change in the basis during a reaction must not move the tested
        # levels. The first two minutes can support only a display profile.
        basis_at = freeze if count > 2 else end
        at = basis_at - MINUTE
        basis = round(bars[at]["close"] - cash[at]["close"], 6)
    if sampled_start is not None:
        opened = sampled_start
        count = (end-opened)//MINUTE
    prior_bounds = rth_bounds(calendar().previous_session(str(session)).date())
    prints = prints or {}
    current = _profile(bars, prints, opened, end, tick, basis)
    developing = _profile(bars, prints, opened, freeze, tick, basis)
    migration = None
    if developing and count > 7:
        # Compare on the same pre-setup grid, basis and measurement method.
        earlier = _profile(bars, prints, opened, freeze-5*MINUTE, tick, basis, compare=developing)
        if earlier:
            migration = round(developing["poc"]-earlier["poc"], 6)
    prior = None
    if sampled_start is None and (symbol != "SPX" or count > 2):
        prior = _profile(bars, prints, *prior_bounds, tick, basis)
        if not prior and journal is not None:
            prior = _previous(journal, symbol, instrument, source, prior_bounds, asof, basis)
    for profile in (prior, developing, current):
        if profile:
            # Footprints are an independent Webull cache even when cash
            # candles came from another provider.
            profile["volume_source"] = "Webull" if profile["method"] == EXACT else source
    coverage = f"{count}/{count} regular minutes" if current else "Incomplete regular-session volume"
    if sampled_start is not None:
        if not current or not developing:
            return _empty(symbol, "Incomplete Schwab sample")
        from schwab_profile import BARS
        kind = "streamed" if source == BARS else "sampled"
        coverage = f"{count} consecutive {kind} minutes from {opened.astimezone(ET):%H:%M} ET"
        for profile in (current, developing):
            profile.update(method=ESTIMATE if source == BARS else "Sampled quote estimate", start=opened.isoformat())
    from rotation import volume_context
    volume = volume_context(_full(bars, opened, end), basis, opened == bounds[0])
    return dict(available=bool(current or developing or prior), instrument=instrument, basis=basis, rotation_volume=volume,
                basis_at=basis_at.isoformat(), through=end.isoformat(), current=current,
                prior=prior, developing=developing, migration=migration, coverage=coverage,
                source=source, preview=preview, session=str(session))


def build_from_bars(bars, session, asof, symbol, *, futures_bars=None, contract=None):
    """Offline minute estimates. time_utc is the minute start, received_at its availability."""
    asof = time_or_none(asof)
    if not asof:
        return _empty(symbol, "Missing evaluation time")
    cash = _minutes(_validated(bars, symbol, asof), symbol, asof)
    return _build(cash, session, asof, symbol, futures_bars=futures_bars, contract=contract)


def _prints(feed, symbol, asof):
    if (not verified(feed, symbol, asof) or not _usable(feed.obj, symbol, "Webull")
            or not _usable(feed.snapshot.meta, symbol, "Webull")):
        return {}
    points = feed.obj.get("points", [])
    if not isinstance(points, list) or not all(isinstance(p, dict) for p in points):
        return {}
    result = print_bins(feed, symbol, asof)
    for row in points:
        end = time_or_none(row.get("time"))
        if end and (not _usable(row, symbol, "Webull") or not _timely(row, end, feed.snapshot.received_at)):
            result.pop(end-MINUTE, None)
    return result


def _futures_bars(feed, contract):
    for row in feed.obj.get("points", []):
        if not _usable(row, contract, "Webull"):
            continue
        end = time_or_none(row.get("time"))
        if end and end <= feed.snapshot.received_at and _timely(row, end, feed.snapshot.received_at):
            yield {**row, "time_utc": end-MINUTE, "symbol": contract}


def cash_minutes(ctx, read):
    """Return validated RTH cash candles in order, including the previous session.

    Keep original bar fields and clocks for the structure study. A preview
    may be drawn from its own fixture but must not read a live footprint.
    """
    symbol, asof, session = ctx.ticker, time_or_none(ctx.now), ctx.session
    preview = getattr(ctx, "preview", False)
    source = "Demo" if preview else ctx.price_provider
    feed = read.get("bars")
    bounds = rth_bounds(session)
    latest = time_or_none(read.get("minute_close"))
    if (ctx.paused or not asof or (not preview and simulated_context(ctx, read)) or not bounds
            or not read.get("bars_usable") or not feed or feed.error
            or latest != min(bounds[1], asof.replace(second=0, microsecond=0))
            or feed_issue(feed, symbol, asof, source, latest)
            or not preview and (not _usable(feed.snapshot.meta, symbol, source)
                                or not _usable(feed.obj, symbol, source))):
        return []
    prior_start, prior_end = rth_bounds(calendar().previous_session(str(session)).date())
    receipt = time_or_none(feed.snapshot.received_at)
    rows, duplicates = {}, set()
    for row in _validated(read.get("candles", []), symbol, receipt, source=source, preview=preview):
        at = time_or_none(row.get("time_utc"))
        if (not at or at + MINUTE > receipt or
                not (prior_start <= at < prior_end or bounds[0] <= at < latest)):
            continue
        if at in rows:
            duplicates.add(at)
        rows[at] = row
    valid = _minutes(rows.values(), symbol, receipt)
    return [rows[at] for at in sorted(valid.keys() - duplicates)]


def build(ctx, read, *, chart=False, validated_rows=None):
    """Read only already available workspace, footprint cache and prior journal observations."""
    symbol, asof, session = ctx.ticker, time_or_none(ctx.now), ctx.session
    preview = bool(chart and getattr(ctx, "preview", False))
    source = "Demo" if preview else ctx.price_provider
    if ctx.paused or (not preview and simulated_context(ctx, read)):
        return _empty(symbol, "Research unavailable for paused or simulated input")
    cash = _minutes(cash_minutes(ctx, read) if validated_rows is None else validated_rows, symbol, asof)
    if not cash:
        return _empty(symbol, "Synchronized cash minutes unavailable")
    if preview:
        return _build(cash, session, asof, symbol, source=source, preview=True)
    store, journal = getattr(ctx, "webull_store", None), getattr(ctx, "journal", None)
    if symbol != "SPX":
        prints = {}
        if symbol in ("SPY", "QQQ") and callable(getattr(store, "stock_footprint", None)):
            prints = _prints(store.stock_footprint(symbol, paused=True), symbol, asof)
        return _build(cash, session, asof, symbol, prints=prints, journal=journal, source=source)

    result = _empty(symbol, "No synchronized ES/MES volume")
    for root in ("ES", "MES"):
        futures = read.get("paper_futures_bars", {}).get(root)
        if futures is None and callable(getattr(store, "futures_activity", None)):
            futures = store.futures_activity(root, asof, session, paused=True)
        contract = futures.obj.get("contract") if futures else None
        if (not listed_contract(contract) or not contract.startswith(root)
                or not verified(futures, contract, asof) or not _usable(futures.obj, contract, "Webull")
                or not _usable(futures.snapshot.meta, contract, "Webull")):
            continue
        prints = {}
        if callable(getattr(store, "cached_futures_footprint", None)):
            code, footprint = store.cached_futures_footprint(root, session)
            if code == contract:
                prints = _prints(footprint, contract, asof)
        candidate = _build(cash, session, asof, symbol, futures_bars=_futures_bars(futures, contract),
                           contract=contract, prints=prints, journal=journal, source=source)
        if candidate["current"]:
            return candidate
        if not result["available"]:
            result = candidate
    if getattr(ctx, "schwab_store", None) is not None:
        from schwab_profile import sample_window, MIN_BARS
        contract, rows, provider, status = sample_window(ctx)
        if len(rows) >= MIN_BARS:
            sampled = _build(cash, session, asof, symbol, futures_bars=rows, contract=contract,
                             source=provider, sampled_start=rows[0]["time_utc"])
            if sampled["current"]:
                return sampled
        result["fallback"] = status
    return result

"""Optional Market Warnings tab context. Values are descriptive and never scored."""
from datetime import timedelta

from market_session import ET, rth_bounds
from terminal_data import completed_boundary, numeric, positive, time_or_none
from v3_provenance import display_only

FIVE = timedelta(minutes=5)
LABELS = ("VIX", "Index participation", "Market breadth", "Dark-pool blocks")
INDICES = ("SPX", "NDX", "RUT", "DJI")


def _row(name, detail, value=None):
    return dict(name=name, detail=detail, value=value, family="internals")


def _clean(record, ctx, symbol=None):
    return (isinstance(record, dict) and not display_only(record) and not record.get("simulated")
            and not record.get("stale") and not record.get("delayed") and not record.get("incomplete_sample")
            and record.get("realtime") is not False
            and (record.get("delay_minutes") is None or numeric(record["delay_minutes"]) == 0)
            and all(record.get(k) in (None, symbol) for k in ("symbol", "ticker"))
            and all(record.get(k) in (None, str(ctx.session)) for k in ("date", "session")))


def _timestamp(ctx, stamp, receipt, start, age=120):
    return bool(stamp and max(start, ctx.now-timedelta(seconds=age)) <= stamp <= receipt <= ctx.now)


def _read(ctx, key, start):
    try:
        feed = ctx.dark_flow() if key == "dark_flow" else ctx.get(key)
        if not feed or feed.error or not feed.snapshot:
            return None
        snap = feed.snapshot
        receipt = time_or_none(snap.received_at)
        age = 300 if key == "dark_flow" else 120
        if not _timestamp(ctx, receipt, ctx.now, start, age):
            return None
        for layer in (snap.meta, feed.obj):
            if not _clean(layer, ctx, ctx.ticker if key == "dark_flow" else None):
                return None
            for k in ("as_of", "time", "updated_at"):
                if layer.get(k) is not None and not _timestamp(ctx, time_or_none(layer[k]), receipt, start, age):
                    return None
        return feed
    except Exception:
        # Optional context must not prevent price warnings or leak provider errors.
        return None


def _indices(ctx, feed, start):
    quotes = {}
    if feed:
        for symbol in (*INDICES, "VIX"):
            matches = [r for r in feed.rows if r.get("symbol") == symbol]
            if len(matches) != 1 or not _clean(matches[0], ctx, symbol):
                continue
            r = matches[0]
            price, previous, change = positive(r.get("price")), positive(r.get("previous_close")), numeric(r.get("change_pct"))
            stamp = time_or_none(r.get("time"))
            if not price or change is None or not _timestamp(ctx, stamp, time_or_none(feed.snapshot.received_at), start):
                continue
            if previous and abs(100*(price/previous-1)-change) > .05:
                continue
            quotes[symbol] = (price, change, stamp)
    vix = _row(LABELS[0], "Waiting for a fresh VIX quote")
    if "VIX" in quotes:
        level, delta, at = quotes["VIX"]
        vix = _row(LABELS[0], f"{level:.2f} · {delta:+.2f}% · {at.astimezone(ET):%H:%M:%S} ET · volatility only", 0.)
    returns = [f"{s} {quotes[s][1]:+.2f}%" if s in quotes else f"{s} unavailable" for s in INDICES]
    balance = None
    if all(s in quotes for s in INDICES):
        balance = sum((quotes[s][1] > 0)-(quotes[s][1] < 0) for s in INDICES)/len(INDICES)
    return [vix, _row(LABELS[1], " · ".join(returns), balance)]


def _breadth(ctx, feed, start):
    if feed:
        obj = feed.obj
        at = time_or_none(obj.get("time") or obj.get("updated_at") or obj.get("as_of") or feed.snapshot.meta.get("as_of"))
        up, down = numeric(obj.get("up")), numeric(obj.get("down"))
        if (all(v is not None and v.is_integer() and v >= 0 for v in (up, down))
                and up+down > 0 and _timestamp(ctx, at, time_or_none(feed.snapshot.received_at), start)
                and ("total" not in obj or (numeric(obj["total"]) or 0) >= up+down)):
            return _row(LABELS[2], f"{up:,.0f} advancing · {down:,.0f} declining · {at.astimezone(ET):%H:%M:%S} ET",
                        (up-down)/(up+down))
    return _row(LABELS[2], "Waiting for timestamped advancing and declining counts")


def _blocks(ctx, start):
    if ctx.ticker not in ("SPY", "QQQ"):
        return _row(LABELS[3], "Available for SPY and QQQ only")
    end = completed_boundary(ctx.now, ctx.session, FIVE)
    if not end or end-FIVE < start:
        return _row(LABELS[3], "First eligible 5m interval closes at 10:05 ET")
    feed = _read(ctx, "dark_flow", start)
    if feed and end <= time_or_none(feed.snapshot.received_at):
        rows = [r for r in feed.rows if time_or_none(r.get("time")) == end-FIVE]
        if len(rows) == 1 and _clean(rows[0], ctx, ctx.ticker):
            row = rows[0]
            total, net = positive(row.get("dark_notional_usd")), numeric(row.get("net_notional_usd"))
            if (total and net is not None and abs(net) <= total and positive(row.get("dark_prints"))
                    and not row.get("forming") and row.get("closed") is not False
                    and all(r.get("interval") in (None, "5m") and r.get("venue") in (None, "dark_pool")
                            for r in (row, feed.snapshot.meta))):
                return _row(LABELS[3], f"{ctx.ticker} · 5m through {end.astimezone(ET):%H:%M} ET · "
                            f"inferred net ${net:+,.0f} of ${total:,.0f} · $1M+ blocks", net/total)
    return _row(LABELS[3], "Waiting for the latest completed 5m dark-pool aggregate")


def internals(ctx):
    bounds = rth_bounds(ctx.session)
    reason = None
    if ctx.preview or ctx.paused:
        reason = "Preview or paused · no live market internals"
    elif not bounds or not bounds[0] <= ctx.now < bounds[1]:
        reason = "Outside regular trading hours"
    elif ctx.now < bounds[0]+timedelta(minutes=30):
        reason = "Opening 30 minutes excluded"
    if reason:
        return [_row(name, reason) for name in LABELS]
    start = bounds[0]+timedelta(minutes=30)
    return [*_indices(ctx, _read(ctx, "indices", start), start),
            _breadth(ctx, _read(ctx, "breadth", start), start), _blocks(ctx, start)]

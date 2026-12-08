"""Read-only key-level context outside the regular session; never an entry plan."""
from datetime import datetime, timedelta
from statistics import mean

from desk_analytics import realized_regime
from footprint_policy import DISABLED, footprint_enabled
from kli_levels import _minutes, price_zones
from market_session import ET, calendar, rth_bounds, session_state
from terminal_data import chart_buckets, feed_has_delay, numeric, positive, source_stamp, time_or_none
from v3_provenance import simulated_context, simulated_feed

MINUTE = timedelta(minutes=1)


def next_open(now):
    cal = calendar()
    day = cal.date_to_session(now.astimezone(ET).date().isoformat(), direction="next")
    if cal.session_open(day).to_pydatetime() <= now:
        day = cal.next_session(day)
    return cal.session_open(day).to_pydatetime()


def _usable(feed, ctx):
    snap = getattr(feed, "snapshot", None)
    return bool(snap and not feed.error and not feed_has_delay(feed) and not simulated_feed(feed)
                and not snap.meta.get("delayed") and snap.received_at <= ctx.now
                and snap.meta.get("symbol") in (None, ctx.ticker))


def _flow(ctx, read, close):
    feed = read.get("flow")
    if not _usable(feed, ctx) or feed.snapshot.meta.get("interval") != "5m":
        return None
    ends = {close-i*5*MINUTE for i in (2,1,0)}
    values = {}
    for row in feed.rows:
        at = time_or_none(row.get("time"))
        end = at+5*MINUTE if at else None
        if (end in ends and row.get("symbol") in (None,ctx.ticker)
                and not row.get("forming") and row.get("closed") is not False
                and not row.get("delayed") and not row.get("stale")
                and not (numeric(row.get("delay_minutes")) or 0)):
            values[end] = None if end in values else numeric(row.get("net_premium_usd"))
    if set(values)==ends and None not in values.values():
        return sum(values.values())
    return None


def closed_context(ctx, read):
    """Use completed cash history without relaxing any live-price or entry gate."""
    bounds = rth_bounds(ctx.session)
    if (session_state(ctx.now)["status"] == "OPEN" or not bounds or ctx.now < bounds[1]
            or getattr(ctx,"preview",False) or simulated_context(ctx,read)):
        return None
    bars = read.get("bars")
    if not _usable(bars, ctx) or bars.snapshot.meta.get("symbol") != ctx.ticker:
        return None
    source = bars.snapshot.meta.get("source")
    if source in ("Schwab","Webull","Tradytics") and source != ctx.price_provider:
        return None
    opened, closed = bounds
    history = _minutes(read.get("candles",[]),ctx.ticker,ctx.now)
    today = {at:row for at,row in history.items() if opened <= at < closed}
    if not today:
        return None
    last = max(today)
    reference_at = last+MINUTE
    if reference_at > bars.snapshot.received_at:
        return None
    clean = [dict(row,time_utc=at.isoformat(),symbol=ctx.ticker,closed=True)
             for at,row in sorted(history.items()) if at < closed]
    buckets = chart_buckets(clean,5)
    regime = realized_regime(buckets)
    spot = today[last]["close"]
    atr = positive(regime.get("atr"))
    # Level widths need ATR, not the full 120-bar volatility-regime sample.
    # One complete cash session already contains enough observed 5m ranges.
    if atr is None and len(buckets)>=15:
        atr = mean(max(bar["high"]-bar["low"],abs(bar["high"]-prior["close"]),abs(bar["low"]-prior["close"]))
                   for prior,bar in zip(buckets[-15:-1],buckets[-14:]))
    zones = price_zones(clean,ctx.ticker,ctx.session,ctx.now,spot,atr,source=ctx.price_provider)
    net = _flow(ctx,read,reference_at)
    gamma_at = None
    gamma = None
    feed = read.get("gamma_feed")
    if _usable(feed,ctx):
        at = source_stamp("exposure",feed,ctx.ticker)
        if isinstance(at,datetime) and at <= ctx.now and at.astimezone(ET).date() == ctx.session:
            from terminal_data import exposure_obj
            gamma = numeric(exposure_obj(feed,ctx.ticker,"gamma").get("total"))
            gamma_at = at.isoformat() if gamma is not None else None
    return dict(status="SESSION CLOSED",strategy_family="KLI",context_only=True,confirmed=False,rank_contracts=False,
                symbol=ctx.ticker,source=ctx.price_provider,session=str(ctx.session),expiry=getattr(ctx,"expiry",None),
                spot=spot,atr=atr,zones=zones,zone=None,score=None,entry_minimum=60,direction=0,
                reference_at=reference_at.isoformat(),next_open=next_open(ctx.now).isoformat(),
                reference_minutes=len(today),expected_minutes=int((closed-opened)/MINUTE),
                reaction="Await a new completed reaction during the regular session.",
                gamma_environment="Unavailable" if gamma is None else "Positive" if gamma>0 else "Negative" if gamma<0 else "Flat",
                gamma_at=gamma_at,flow_at=reference_at.isoformat() if net is not None else None,
                flow_label=f"{net:+,.0f} signed premium" if net is not None else "Closing window not recorded",
                footprint_enabled=footprint_enabled(),cvd=DISABLED if not footprint_enabled() else "No current entry confirmation",
                trigger=None,entry=None,stop=None,invalidation=None,tp1=None,tp2=None,hold=None,
                contract_recommendation={},reasons=[],missing=[],data_reasons=["Regular session is closed."],
                regime=regime.get("label"))

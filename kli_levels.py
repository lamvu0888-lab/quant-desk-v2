"""Point-in-time price references for Key Level Intelligence.

Candidate strength is an experimental ranking, not a forecast. Candle features
use closed minutes only. Provider snapshots need both observation and receipt
clocks. A futures reference cannot become a cash-index price level.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from statistics import median

from instrument_universe import INDEX_SYMBOLS
from market_session import ET, calendar, rth_bounds
from terminal_data import numeric, positive, time_or_none

MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Level:
    label: str
    price: float
    family: str
    at: datetime
    importance: int
    source: str


@lru_cache(maxsize=32)
def _periods(session):
    cal = calendar()
    previous = cal.previous_session(str(session)).date()
    monday = session - timedelta(days=session.weekday())
    previous_week = cal.sessions_in_range(str(monday-timedelta(days=7)), str(monday-timedelta(days=1)))
    return rth_bounds(session), rth_bounds(previous), [rth_bounds(d.date()) for d in previous_week]


def _minutes(candles, symbol, asof):
    out = {}
    duplicates = set()
    for row in candles:
        if not isinstance(row, dict) or row.get("forming") or row.get("closed") is False or row.get("symbol", symbol) != symbol:
            continue
        at = time_or_none(row.get("time_utc"))
        received = time_or_none(row.get("received_at"))
        if not at or at.second or at.microsecond or at+MINUTE > asof or (received and received > asof):
            continue
        if at in out:
            duplicates.add(at)
        prices = [positive(row.get(k)) for k in ("open", "high", "low", "close")]
        if None in prices:
            continue
        o, h, l, c = prices
        if l <= min(o,c) <= max(o,c) <= h:
            out[at] = dict(open=o, high=h, low=l, close=c, volume=numeric(row.get("volume")), vwap=positive(row.get("vwap")))
    for at in duplicates:
        out.pop(at, None)
    return out


def _full(bars, start, end):
    count = (end-start)//MINUTE
    if count <= 0 or count > len(bars):
        return []
    values = [bars.get(start+i*MINUTE) for i in range(count)]
    return values if all(values) else []


def _price_levels(bars, symbol, session, asof, atr, source):
    (opened, closed), prior, week = _periods(session)
    result = []
    def add(label, price, at, importance, family="price structure"):
        result.append(Level(label, price, family, at, importance, source))
    def extremes(label, rows, at, importance):
        add(label+" high", max(b["high"] for b in rows), at, importance)
        add(label+" low", min(b["low"] for b in rows), at, importance)

    previous = _full(bars, *prior)
    if previous:
        extremes("Previous day", previous, prior[1], 65)
        add("Previous close", previous[-1]["close"], prior[1], 57)
    weeks = [_full(bars, *bounds) for bounds in week]
    if weeks and all(weeks):
        extremes("Previous week", [b for day in weeks for b in day], week[-1][1], 70)
    opening = _full(bars, opened, opened+15*MINUTE)
    if opening:
        extremes("Opening range (15m)", opening, opened+15*MINUTE, 62)

    times = sorted(t for t in bars if opened <= t < closed)
    if not times:
        return result, {}
    today = {t: bars[t] for t in times}
    end = times[-1]+MINUTE
    contiguous = _full(today, opened, end)
    if symbol not in INDEX_SYMBOLS and contiguous and all(b["volume"] is not None and b["volume"] >= 0 for b in contiguous):
        anchor = max(range(len(contiguous)), key=lambda i: contiguous[i]["volume"])
        for label, rows in (("Session VWAP", contiguous), ("Highest-volume anchored VWAP", contiguous[anchor:])):
            weight = sum(b["volume"] for b in rows)
            if weight and all(b["vwap"] for b in rows if b["volume"]):
                add(label, sum((b["vwap"] or 0)*b["volume"] for b in rows)/weight, end, 58, "traded volume")
    recent = _full(today, end-60*MINUTE, end)
    if recent:
        extremes("Trailing 60m range", recent, end, 54)
    pivots = []
    gaps = []
    for i, t in enumerate(times):
        b = bars[t]
        if i >= 4 and times[i-4] == t-4*MINUTE:
            before = [bars[u] for u in times[i-4:i+1]]
            center, others = before[2], before[:2]+before[3:]
            if center["high"] > max(x["high"] for x in others):
                pivots.append(Level("Confirmed swing high",center["high"],"price structure",t+MINUTE,54,source))
            if center["low"] < min(x["low"] for x in others):
                pivots.append(Level("Confirmed swing low",center["low"],"price structure",t+MINUTE,54,source))
        if i >= 2 and times[i-2] == t-2*MINUTE:
            old = bars[t-2*MINUTE]
            if b["low"]-old["high"] >= .15*atr:
                gaps.append((1, old["high"], b["low"], t))
            if old["low"]-b["high"] >= .15*atr:
                gaps.append((-1, b["high"], old["low"], t))
    for side, lo, hi, t in gaps[-5:]:
        # Remove mitigated or unobservable gaps rather than assuming they survived missing bars.
        later = [today[u] for u in times if u>t]
        if len(later) != (times[-1]-t)//MINUTE:
            continue
        if all(b["low"]>lo if side>0 else b["high"]<hi for b in later):
            add("Unfilled three-bar gap midpoint", (lo+hi)/2, t+MINUTE, 46)
    result.extend(pivots[-8:])
    for p in pivots[-8:]:
        # Name the observed geometry; candles alone cannot confirm a liquidity sweep.
        for t in times:
            if t < p.at:
                continue
            b = bars[t]
            high = p.label.endswith("high")
            if (b["high"]>p.price if high else b["low"]<p.price):
                if (b["close"]<p.price if high else b["close"]>p.price):
                    add("Failed swing break high" if high else "Failed swing break low",
                        b["high"] if high else b["low"], t+MINUTE, 53)
                break
    return result, today


def _history(today, price, radius, at, atr):
    """Nonoverlapping three-minute reactions *after* the entire zone was published."""
    rows = []
    last = None
    for t in sorted(today):
        if t < at or last and t < last:
            continue
        before = today.get(t-MINUTE)
        if not before or abs(before["close"]-price) <= radius:
            continue
        bar = today[t]
        if bar["low"] > price+radius or bar["high"] < price-radius:
            continue
        path = _full(today, t, t+3*MINUTE)
        if not path:
            continue
        side = 1 if before["close"] > price else -1
        move = side*(path[-1]["close"]-price)/atr
        rows.append({"at":t.isoformat(), "outcome":"held" if move>.2 else "broke" if move<-.2 else "unresolved",
                     "excursion_atr":round(move,3)})
        last = t+3*MINUTE
    return rows


def price_zones(candles, symbol, session, asof, spot, atr, *, extras=(), source="Completed OHLCV"):
    """Rank independently sourced zones. ATR is a price distance for this asset."""
    spot, atr = positive(spot), positive(atr)
    asof = time_or_none(asof)
    if not spot or not atr or not asof or not rth_bounds(session):
        return []
    bars = _minutes(candles, symbol, asof)
    levels, today = _price_levels(bars, symbol, session, asof, atr, source)
    levels.extend(item for item in extras if positive(item.price) and item.at <= asof)
    radius = max(.12*atr, spot*.00008)
    # Complete-link price bound prevents a chain of nearby strikes joining remote levels.
    groups = []
    for item in sorted(set(levels), key=lambda l:(l.price,l.label,l.at)):
        if not groups or item.price-groups[-1][0].price > 2*radius:
            groups.append([])
        groups[-1].append(item)
    volumes = [b["volume"] for b in today.values() if b["volume"] is not None and b["volume"]>0]
    volume_reference = median(volumes) if symbol not in INDEX_SYMBOLS and len(volumes)>=15 else None
    zones = []
    for group in groups:
        strongest = max(group, key=lambda l:(l.importance,l.at,l.label))
        price = strongest.price
        at = max(item.at for item in group)
        families = sorted({l.family for l in group})
        sources = list(dict.fromkeys(f"{l.label} · {l.source}" for l in group))
        history = _history(today,price,radius,at,atr)
        held = sum(e["outcome"]=="held" for e in history)
        broke = sum(e["outcome"]=="broke" for e in history)
        recency = max(0., 6-(asof-strongest.at).total_seconds()/86400)
        distance = price-spot
        # Distance reflects the ticker's current volatility. Participation is a
        # supporting OHLCV proxy, never evidence of executable depth or absorption.
        score_parts = {"significance":strongest.importance, "recency":recency,
                       "confluence":min(18,8*(len(families)-1)),
                       "observed_reactions":6*(held-broke)/(3+held+broke),
                       "volatility_adjusted_distance":max(0.,3-abs(distance)/atr)}
        if volume_reference and history:
            touched = [today[time_or_none(e["at"])]["volume"] for e in history]
            if all(v is not None for v in touched):
                score_parts["relative_touch_volume"] = min(3., median(touched)/volume_reference)
        strength = round(min(100, sum(score_parts.values())))
        zones.append(dict(id=f"{symbol}:{session}:{strongest.label.split(' (')[0]}:{price:.8g}",price=price,
                          low=min(x.price for x in group)-radius, high=max(x.price for x in group)+radius,
                          strength=strength, strength_components=score_parts, as_of=at.isoformat(),sources=sources,families=families,
                          constituents=[dict(label=l.label,price=l.price,source=l.source,at=l.at.isoformat(),family=l.family)
                                        for l in group], history=history[-12:],
                          distance_points=distance,distance_pct=100*distance/spot,distance_atr=distance/atr,
                          explanation=f"{strongest.label}. {len(families)} evidence families; {held} held, {broke} crossed on completed retests."))
    return sorted(zones,key=lambda z:(-z["strength"],abs(z["distance_atr"]),z["id"]))


def _receipt(feed, cutoff):
    from terminal_data import feed_has_delay
    from v3_provenance import simulated_feed
    if not feed or not feed.snapshot or feed.error or feed_has_delay(feed) or simulated_feed(feed):
        return None
    received = time_or_none(feed.snapshot.received_at)
    return received if received and received <= cutoff else None


def _dealer(ctx, read, cutoff, extra_greeks):
    from decision_flow import usable_exposure
    from tradingview_levels import dealer_levels
    levels = []
    for greek in (("gamma","vanna","charm") if extra_greeks else ("gamma",)):
        feed = read.get("gamma_feed") if greek=="gamma" else ctx.exposure(greek)
        received = _receipt(feed,cutoff)
        if not received:
            continue
        obj = usable_exposure(ctx,greek,feed)
        stamp = time_or_none(obj.get("time"))
        if not stamp or stamp>cutoff or obj.get("by", "strike")!="strike":
            continue
        at = max(stamp,received)
        source = f"Tradytics modeled {greek} at {stamp.isoformat()}"
        if greek=="gamma":
            for item in dealer_levels(obj,obj.get("spot"),0):
                levels.append(Level(item.label,item.price,"modeled dealer",at,65,source))
        rows = [(positive(r.get("strike")),numeric(r.get("net"))) for r in obj.get("rows",[]) if isinstance(r,dict)]
        for direction in (1,-1):
            eligible = sorted(((price,net) for price,net in rows if price and net and net*direction>0),
                              key=lambda x:-abs(x[1]))
            for rank,(price,net) in enumerate(eligible[:(3 if greek=="gamma" else 1)]):
                name = "GEX" if greek=="gamma" else greek.capitalize()
                levels.append(Level(f"{name} {'+' if net>0 else '−'} concentration ({net:,.3g})",
                                    price,"modeled dealer",at,65-rank*4,source))
    return levels


def _profile(points, received, cutoff, opened):
    by_time = {time_or_none(p.get("time")):p for p in points}
    end = cutoff.replace(second=0,microsecond=0)
    # A rolling sample of five contiguous completed minutes; never imply full-session coverage.
    times = [end-i*MINUTE for i in range(4,-1,-1)]
    if times[0]<=opened or len(by_time)!=len(points):
        return []
    bins = {}
    for at in times:
        row = by_time.get(at)
        if not row or not row.get("volume_at_price"):
            return []
        for key,value in row["volume_at_price"].items():
            price, volume = positive(key),positive(value)
            if not price or not volume:
                return []
            bins[price] = bins.get(price,0)+volume
    prices = sorted(bins)
    center = max(range(len(prices)),key=lambda i:bins[prices[i]])
    left = right = center
    included = bins[prices[center]]
    goal = .7*sum(bins.values())
    while included < goal:
        if right+1 < len(prices) and (left==0 or bins[prices[right+1]] > bins[prices[left-1]]):
            right+=1
            included+=bins[prices[right]]
        else:
            left-=1
            included+=bins[prices[left]]
    rows = [("POC",prices[center]),("VAL",prices[left]),("VAH",prices[right])]
    nodes = [(p,bins[p]) for i,p in enumerate(prices[1:-1],1)
             if p!=prices[center] and bins[p]>max(bins[prices[i-1]],bins[prices[i+1]]) and bins[p]>=.5*bins[prices[center]]]
    rows.extend(("High-volume node",p) for p,_ in sorted(nodes,key=lambda x:-x[1])[:2])
    return [Level("5m footprint "+name,price,"traded volume",max(received,end),58,"Webull volume at price")
            for name,price in rows]


def _sessions(ctx, cutoff):
    journal = getattr(ctx,"journal",None)
    if journal is None:
        return []
    # Read stored deterministic provider inputs, never levels written by the LLM.
    import json
    import sqlite3
    try:
        with journal.connection() as db:
            stmt = ("SELECT input,created FROM qd_gemini_job WHERE kind='plan' AND symbol=? AND session=? "
                    "AND created<=? ORDER BY created DESC LIMIT 1")
            row = db.execute(journal.sql(stmt),(ctx.ticker,str(ctx.session),cutoff.timestamp())).fetchone()
    except sqlite3.OperationalError:
        return []
    except Exception as exc:
        if exc.__class__.__module__.startswith("psycopg"):
            return []
        raise
    if not row:
        return []
    data = json.loads(row[0])
    received = datetime.fromtimestamp(row[1],cutoff.tzinfo)
    if data.get("symbol")!=ctx.ticker or str(data.get("session"))!=str(ctx.session):
        return []
    levels = []
    for key,label in (("PRE","Premarket"),("OVN","Overnight"),("RTH","Previous day")):
        window = data.get("sessions",{}).get(key,{})
        end = time_or_none(window.get("end"))
        if not end or end>cutoff or window.get("coverage")!="complete" or window.get("ticker")!=ctx.ticker:
            continue
        source = window.get("source")
        verified = window.get("attempts",{}).get("Webull M5" if source=="Webull" else "Schwab M1",{}).get("status")=="verified"
        if not verified or source not in ("Webull","Schwab"):
            continue
        if key=="PRE" and end != rth_bounds(ctx.session)[0]:
            label = "Premarket to "+end.astimezone(ET).strftime("%H:%M ET")
        for k in (("high","low","close") if key=="RTH" else ("high","low")):
            if value := positive(window.get(k)):
                levels.append(Level(label+" "+k,value,"price structure",max(received,end),62,source))
    return levels


def discover_levels(ctx, read, *, spot, asof=None, include_external=True, session_reader=None):
    from v3_provenance import simulated_context
    from terminal_data import chart_buckets, same_ticker, source_stamp
    from desk_analytics import realized_regime
    from tradingview_levels import dark_levels
    if simulated_context(ctx,read) or ctx.paused or not read.get("bars_ready") or not positive(spot):
        return []
    cutoff = time_or_none(asof or ctx.now)
    if not cutoff or cutoff>ctx.now:
        return []
    candles = read["candles"]
    atr = read.get("regime",{}).get("atr")
    if cutoff < ctx.now:
        prior = [r for r in candles if (t:=time_or_none(r.get("time_utc"))) and t+MINUTE<=cutoff
                 and r.get("closed",True) and not r.get("forming")]
        if not prior:
            return []
        atr = realized_regime(chart_buckets(prior,5)).get("atr")
    extras = _dealer(ctx,read,cutoff,include_external)
    extras.extend(Level(l.label,l.price,"price structure",at,54,ctx.price_provider)
                  for l in read.get("levels",[]) if (at:=time_or_none(l.as_of)) and at<=cutoff)
    if include_external:
        extras.extend((session_reader or _sessions)(ctx, cutoff))
    if include_external and ctx.ticker not in INDEX_SYMBOLS:
        dark = ctx.get("dark_levels",symbol=ctx.ticker,window=5,limit=30)
        receipt = _receipt(dark,cutoff)
        if receipt and dark.snapshot.meta.get("symbol") in (None,ctx.ticker) and source_stamp("dark_levels",dark,ctx.ticker)==ctx.session:
            for level in dark_levels(same_ticker(dark.rows,ctx.ticker),receipt.isoformat()):
                extras.append(Level(level.label,level.price,"off-exchange prints",receipt,62,"Tradytics historical notional"))
        store = getattr(ctx,"webull_store",None)
        from footprint_policy import footprint_enabled
        if footprint_enabled() and callable(getattr(store,"stock_footprint",None)):
            feed = store.stock_footprint(ctx.ticker)
            receipt = _receipt(feed,cutoff)
            if receipt and feed.snapshot.meta.get("symbol")==ctx.ticker and feed.snapshot.meta.get("delay_minutes")==0:
                extras.extend(_profile(feed.obj.get("points",[]),receipt,cutoff,rth_bounds(ctx.session)[0]))
    return price_zones(candles,ctx.ticker,ctx.session,cutoff,spot,atr,extras=extras,source=ctx.price_provider)

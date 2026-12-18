"""Point-in-time session context for the experimental paper planner."""
from datetime import datetime, time, timedelta

import re

from data_utils import BudgetPause, field, records, reported_delay, utc
from futures_proxy import choose_contract
from v3_provenance import simulated_feed
from market_session import ET, calendar, rth_bounds
from my_webull_adapter import category_for
from terminal_data import positive, time_or_none
from webull_feed import _symbol_in_payload

MINUTE = timedelta(minutes=1)
FIVE = 5 * MINUTE
ETF_SYMBOLS = ("SPY", "QQQ")


def _window_bars(rows, start, end, step):
    bars, conflicting = {}, set()
    for row in rows:
        at = time_or_none(field(row, "time", "timestamp", "time_utc"))
        if not at or not start <= at <= end - step or (at-start) % step:
            continue
        values = [positive(row.get(k)) for k in ("open", "high", "low", "close")]
        if None in values or row.get("closed") is False or row.get("forming"):
            continue
        o, h, l, c = values
        if l <= min(o, c) <= max(o, c) <= h:
            if at in bars and bars[at] != values:
                conflicting.add(at)
            bars[at] = values
    for at in conflicting:
        del bars[at]
    return bars


def summarize(rows, start, end, step):
    bars = _window_bars(rows, start, end, step)
    times = sorted(bars)
    result = {"bars": len(times), "expected": (end-start)//step}
    if times:
        result.update(open=bars[times[0]][0], high=max(b[1] for b in bars.values()),
                      low=min(b[2] for b in bars.values()), close=bars[times[-1]][3],
                      last_close=(times[-1]+step).isoformat())
    return result


def timeframe_context(rows, start, end, step):
    """No fill-forward or split M5; each timeframe resets at the session boundary.

    Publish only coverage/time and the direction of the latest complete candle.
    A missing minute can leave earlier buckets usable, but never labels a stale
    candle as the current one or exposes new per-bar broker OHLC on the dashboard.
    """
    bars = _window_bars(rows, start, end, step)
    source_minutes = step // MINUTE
    frames = {}
    for width in (3, 5, 60):
        label = "1h" if width == 60 else f"{width}m"
        span = width * MINUTE
        n = (end-start)//span
        if span % step:
            frames[label] = {"coverage":"unsupported","bars":0,"expected":n}
            continue
        complete, latest = 0, None
        for i in range(n):
            begin = start + i*span
            chunk = [bars.get(begin+j*step) for j in range(span//step)]
            if all(x is not None for x in chunk):
                complete += 1
                if i == n-1:
                    opened, closed = chunk[0][0], chunk[-1][3]
                    latest = {"last_close":(begin+span).isoformat(),
                              "last_direction":"Up" if closed > opened else "Down" if closed < opened else "Flat"}
        frames[label] = {"coverage":"complete" if n and complete == n else "partial" if complete else "unavailable",
                         "bars":complete,"expected":n,**(latest or {})}
    return {"input_granularity":f"{source_minutes}m","source_bars":len(bars),
            "source_expected":(end-start)//step,"frames":frames}


def _production_webull(store):
    return bool(store and store.settings.endpoint == "api.webull.com")


def etf_context(now, webull, symbols=ETF_SYMBOLS, *, carried=None):
    """Two batched Webull calls on first pass; only refresh the moving PRE window.

    OVN (20:00–04:00 ET) and PRE (04:00–NYSE open ET) are never concatenated.
    Extended-hours M1 may be genuinely sparse; coarse fallback lives in the
    normal plan session context, not in invented minute candles.
    """
    day = now.astimezone(ET).date()
    overnight_open = datetime.combine(day-timedelta(days=1),time(20),ET)
    pre_open = datetime.combine(day,time(4),ET)
    stop = min(now,rth_bounds(day)[0]).replace(second=0,microsecond=0)
    symbols = [s for s in ETF_SYMBOLS if s in symbols]
    carried = carried or {}
    out = {s:{"ticker":s,"source":"Webull","reference_only":True,"windows":{}} for s in symbols}
    for window, start, end in (("OVN",overnight_open,pre_open),("PRE",pre_open,stop)):
        if end <= start:
            continue
        if window == "OVN" and symbols and all(carried.get(s) for s in symbols):
            for s in symbols:
                out[s]["windows"][window] = carried[s]
            continue
        rows = None
        reason = "Broker unavailable"
        try:
            if _production_webull(webull) and symbols:
                request = webull._client().data.market_data.get_batch_history_bar
                rows = webull._option_request("ABC ETF minute context", request,
                    symbols=symbols, category="US_ETF", timespan="M1", count=str((end-start)//MINUTE+1),
                    trading_sessions=window, real_time_required=True, start_time=int(start.timestamp()*1000),
                    end_time=int(end.timestamp()*1000))
        except BudgetPause:
            reason = "Provider request budget cooling down"
        except Exception:
            pass
        for s in symbols:
            data = dict(start=start.isoformat(), end=end.isoformat(), reason=reason)
            if rows is not None:
                try:
                    if not _symbol_in_payload(rows,s) or reported_delay(rows,s) != 0:
                        data["reason"] = "Symbol or zero-delay entitlement unverified"
                    else:
                        series = [r for r in records(rows,s) if field(r,"trading_session","trading_sessions") in (None,window)]
                        data.update(timeframe_context(series,start,end,MINUTE))
                        data.pop("reason")
                except Exception:
                    data["reason"] = "Invalid provider response"
            out[s]["windows"][window] = data
        if reason == "Provider request budget cooling down":
            break
    return out


def _verified_schwab(feed, symbol, session=None):
    if not feed or feed.error or not feed.snapshot or simulated_feed(feed):
        return False
    meta = feed.snapshot.meta
    return (meta.get("source") == "Schwab" and meta.get("symbol") == symbol
            and (session is None or meta.get("session") == str(session))
            and not meta.get("delay_minutes"))


def prior_cash_reference(schwab, symbol, prior, now):
    """A finalized *separate daily series*. Never manufacture missing cash minute bars."""
    if not schwab:
        return None
    try:
        feed = schwab.get("daily", symbol=symbol)
    except Exception:
        return None
    if not _verified_schwab(feed, symbol) or rth_bounds(prior)[1] > now:
        return None
    matches = []
    for row in feed.obj.get("candles", []):
        at = time_or_none(row.get("time_utc"))
        if (not at or at.date() != prior or at > now or row.get("closed") is not True
                or row.get("forming") or row.get("symbol", symbol) != symbol):
            continue
        values = {k: positive(row.get(k)) for k in ("open","high","low","close")}
        if all(values.values()) and values["low"] <= min(values["open"], values["close"]) <= max(values["open"], values["close"]) <= values["high"]:
            matches.append(values)
    return (dict(**matches[0], session=str(prior), ticker=symbol, source="Schwab daily",
                 reference_only=True) if len(matches) == 1 else None)


def overnight_context(now, webull, *, contracts=None):
    """One exact CME contract and zero-delay entitlement; never SPX trigger/stop/target inputs."""
    day = now.astimezone(ET).date()
    start = datetime.combine(day-timedelta(days=1), time(18), ET)
    end = min(now,rth_bounds(day)[0]).replace(second=0,microsecond=0)
    end5 = start + ((end-start)//FIVE)*FIVE
    result = dict(start=start.isoformat(), end=end5.isoformat(), source="Webull futures",
                  expected=(end5-start)//FIVE, coverage="unavailable", reference_only=True, attempts=[])
    if not _production_webull(webull) or end5 <= start:
        return result
    contracts = {} if contracts is None else contracts
    for root in ("ES","MES"):
        attempt = {"root":root}
        result["attempts"].append(attempt)
        try:
            client = webull._client()
            contract = contracts.get(root)
            if contract is None:
                instruments = webull._option_request("ABC futures contracts",client.data.instrument.get_futures_instrument,
                                                      category="US_FUTURES",code=root,status="OC")
                contract = choose_contract(records(instruments),root,day)
                if not re.fullmatch(root+r"[HMUZ][0-9]{1,2}",contract):
                    attempt["reason"] = "Unverified quarterly contract"
                    continue
                contracts[root] = contract
            minute_context = None
            for step, stop in ((MINUTE,end),(FIVE,end5)):
                granularity = f"M{step//MINUTE}"
                try:
                    bars = webull._option_request("ABC overnight futures",client.data.futures_market_data.get_futures_history_bars,
                        symbols=contract,category="US_FUTURES",timespan=granularity,count=str((stop-start)//step+1),
                        start_time=int(start.timestamp()*1000),end_time=int(stop.timestamp()*1000),real_time_required=True)
                    if not _symbol_in_payload(bars,contract) or reported_delay(bars,contract) != 0:
                        attempt[granularity] = "Contract or zero-delay entitlement unverified"
                        continue
                    series = records(bars,contract)
                    frames = timeframe_context(series,start,stop,step)
                    if step == MINUTE:
                        minute_context = frames
                    stats = summarize(series,start,end5,step)
                    attempt[granularity] = {"bars":stats["bars"],"expected":stats["expected"]}
                    if stats["expected"] > 0 and stats["bars"] == stats["expected"]:
                        # Keep the existing 5m overnight range/coverage contract in saved rows.
                        stats["bars"] = stats["expected"] = (end5-start)//FIVE
                        if step == FIVE and minute_context:
                            three = minute_context["frames"]["3m"]
                            if three.get("bars"):
                                frames["frames"]["3m"] = {**three,"input_granularity":"1m"}
                        result.update(**stats,root=root,ticker=contract,coverage="complete",timeframes=frames,
                                      as_of=(end if step==MINUTE or minute_context else end5).isoformat())
                        return result
                except BudgetPause:
                    raise
                except Exception:
                    attempt[granularity] = "Contract or history unavailable"
            attempt["reason"] = "Incomplete overnight bars"
        except BudgetPause:
            attempt["reason"] = "Provider request budget cooling down"
            break
        except Exception:
            attempt["reason"] = "Contract or history unavailable"
    return result


def prior_opening_levels(rows, start, step, levels):
    """Additional observed cash prices, only after verifying the entire prior session."""
    prices = set(levels.values())
    added = {}
    for minutes in (15, 60):
        if len(prices) >= 3:
            break
        window = summarize(rows, start, start + minutes * MINUTE, step)
        if window["bars"] != window["expected"]:
            return {}
        for field_name in ("high", "low", "close"):
            price = window[field_name]
            if price not in prices:
                added[f"Prior {minutes}m {field_name}"] = price
                prices.add(price)
    return added


def session_context(symbol, now, webull, schwab):
    day = now.astimezone(ET).date()
    prior = calendar().previous_session(str(day)).date()
    opened, closed = rth_bounds(prior)
    def local(d, hour):
        return datetime.combine(d, time(hour), ET)
    windows = {"RTH": (opened, closed)}
    if symbol != "SPX":
        windows.update({"ATH": (closed, local(prior, 20)),
                        "OVN": (local(day-timedelta(days=1),20), local(day,4)),
                        "PRE": (local(day,4), min(now, rth_bounds(day)[0]))})
    context, levels = {}, {}
    webull_cooldown = False
    for name, (start, end) in windows.items():
        stats = {}
        cash_rows, cash_step = (), MINUTE
        attempts = {}
        source = "Webull"
        if name == "RTH" and schwab:
            attempts["Schwab M1"] = {"bars":0, "expected":(end-start)//MINUTE, "status":"unavailable"}
            try:
                feed = schwab.get("history",session=str(prior),symbol=symbol)
                checked = _verified_schwab(feed,symbol,prior)
                obs = summarize(feed.obj.get("candles",[]) if checked else [],start,end,MINUTE)
                attempts["Schwab M1"].update(bars=obs["bars"],status="verified" if checked else
                                             "loading" if feed.loading else "unavailable")
                if obs["bars"] > 0 and obs["bars"] == obs["expected"]:
                    stats, source = obs, "Schwab"
                    cash_rows = feed.obj["candles"]
            except Exception:
                pass  # An unavailable primary must not suppress exact Webull data.
        if not stats and _production_webull(webull) and not webull_cooldown:
            attempt = {"bars":0, "expected":(end-start)//FIVE, "status":"unavailable"}
            attempts["Webull M5"] = attempt
            try:
                raw = webull._option_request("Session history", webull._client().data.market_data.get_batch_history_bar,
                    symbols=[symbol], category=category_for(symbol), timespan="M5", count="200",
                    trading_sessions=name, real_time_required=True, start_time=int(start.timestamp()*1000),
                    end_time=int(end.timestamp()*1000))
                delay = reported_delay(raw, symbol)
                if _symbol_in_payload(raw, symbol) and (delay == 0 or (delay is None and symbol != "SPX")):
                    rows = [r for r in records(raw,symbol) if field(r,"trading_session","trading_sessions") in (None,name)]
                    stats = summarize(rows,start,end,FIVE)
                    cash_rows, cash_step = rows, FIVE
                    attempt.update(bars=stats["bars"],status="verified" if delay == 0 else "delay unverified")
                    if name in ("OVN","PRE") and delay == 0:
                        stats["timeframes"] = timeframe_context(rows,start,end,FIVE)
                else:
                    attempt["status"] = "symbol/delay unverified"
            except BudgetPause:
                attempt["status"] = "budget cooling down"
                webull_cooldown = True
            except Exception:
                pass
        elif not stats and webull_cooldown:
            attempts["Webull M5"] = {"bars":0,"expected":(end-start)//FIVE,"status":"budget cooling down"}
        context[name] = dict(stats, ticker=symbol, source=source, start=start.isoformat(), end=end.isoformat(),
                             attempts=attempts, coverage="complete" if stats.get("bars") and stats["bars"] == stats["expected"]
                             else "partial" if stats.get("bars") else "unavailable")
        if context[name]["coverage"] == "complete":
            levels.update({f"{name} {k}": stats[k] for k in ("open","high","low","close")})
            if symbol == "SPX" and name == "RTH" and now < rth_bounds(day)[0] and len(set(levels.values())) < 3:
                levels.update(prior_opening_levels(cash_rows, start, cash_step, levels))
    if symbol == "SPX" and now < rth_bounds(day)[0]:
        if not levels:
            reference = prior_cash_reference(schwab, symbol, prior, now)
            if reference:
                context["Cash daily reference"] = reference
    return context, levels


def revision_reason(daily, bars, market, now, previous_market):
    if daily["state"] != "ready":
        return
    recent = sorted((utc(b["time_utc"]), b["close"]) for b in bars
                    if daily["at"] <= utc(b["time_utc"]) <= now-FIVE)
    if len(recent)<2 or recent[-1][0]-recent[-2][0] != FIVE or now-recent[-1][0] >= 2*FIVE:
        return
    original = daily["input"].get("market")
    if market in ("SIDEWAYS","TREND UP","TREND DOWN") and original and original != market and previous_market == market:
        return f"Market changed from {original} to {market} on two completed bars."
    for name, leg in daily["legs"].items():
        if leg["setup"] == "Wait":
            continue
        side = 1 if name in ("A","C support") else -1
        earlier = [daily["input"]["spot"], *(v for _,v in recent[:-2])]
        if any(side*(v-leg["trigger"])>0 for v in earlier) and all(
                side*(v-leg["invalidation"])<0 for _,v in recent[-2:]):
            return f"{name} crossed its trigger and then closed beyond invalidation twice."


def review_window(now, opened, closed):
    """Use local session proportions so scheduled checkpoints also fit half days."""
    width = closed - opened
    if now >= closed or now < opened:
        return None
    if now >= opened + width * .75:
        return "Afternoon"
    if now >= opened + width * .5:
        return "Midday"
    return None

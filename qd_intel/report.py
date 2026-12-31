"""Research snapshots at completed cash boundaries. No action, routing or promotion API."""
from datetime import datetime,timezone
from math import log
import numpy as np
from . import SCHEMA, SYMBOLS
from .archive import epoch
from .tail import anomaly, drawdowns
from .evaluate import observations, forecast, trade_review
from .models import depth_events, diagnostic, context, regime, pressure, volatility, garch, option_tails, daily, number


def extras(row,cut):
    result = {}
    for group in row.get("inputs",[]):
        at,received = epoch(group["at"]),epoch(group["received"])
        ttl = {"macro":86400*100,"daily":86400*4,"intraday":120,"chain":60,"events":5}[group["kind"]]
        if not (at<=received<=cut and cut-at<=ttl and group["source"]):
            continue
        if "tradytics" in group["source"].lower() and at<row["start"]+1800:
            continue
        data = group["data"]
        if group["kind"]=="chain":
            if epoch(data["expiry"])>cut and data.get("style")=="European":
                result["Option CDF"] = dict(expiry=data["expiry"],probabilities=option_tails(data))
        elif group["kind"]=="events":
            if data.get("sequenced") is True and data["quotes"][-1][0]<=received:
                result["Event book"] = pressure(data["quotes"],cut,True)
                if not data.get("depth") or data["depth"][-1][0]<=received:
                    result["Event book"].update(depth_events(data,cut))
        else:
            result.update(context(data))
            if group["kind"]=="daily" and "prices" in data:
                result.update(daily(data["prices"]))
                result["Drawdown history"] = drawdowns(data["prices"])
    return result


def summary(row):
    bars = row["bars"]
    out = dict(day=row["day"],source=row.get("source","Archive"),count=len(bars),
               expected=int((row["end"]-row["start"])/60),rejected=row.get("rejected",0))
    if not bars:
        return dict(out,status="No eligible bars")
    ts = np.array([b["t"] for b in bars])
    if (ts[0]<=row["start"] or ts[-1]>row["end"] or np.any(ts%60) or np.any(np.diff(ts)<=0)
            or any(not number(b.get("close")) or not 0<b["low"]<=b["close"]<=b["high"] for b in bars)):
        raise ValueError("bar integrity")
    gaps = np.flatnonzero(np.diff(ts)!=60)
    segment = bars[gaps[-1]+1:] if len(gaps) else bars
    p = np.array([b["close"] for b in segment])
    r = np.diff(np.log(p))
    cut = ts[-1]
    out.update(status="Complete" if len(bars)==out["expected"] else "Partial history",
               asof=datetime.fromtimestamp(cut,timezone.utc).isoformat(),contiguous=len(p),
               regime=regime(r),volatility={**volatility(r),**garch(r)},context=extras(row,cut))
    if row.get("quotes"):
        quotes = [q for q in row["quotes"] if q[0]<=cut]
        if quotes:
            out["book"] = pressure(quotes,cut)
    if len(p)>=16:
        low = min(p[-16:-1])
        f = segment[-1]
        out["recovery"] = dict(reclaimed_prior_low=bool(p[-2]<min(p[-16:-2]) and p[-1]>min(p[-16:-2])),
                               bounce_bp=float((p[-1]/low-1)*10000),
                               recent_low=bool(p[-1]<=low),positive_last_3=bool(p[-1]>p[-4]))
        if all(number(b.get("footprint_pressure")) for b in segment[-4:]):
            out["recovery"]["flow_improving"] = f["footprint_pressure"]>segment[-4]["footprint_pressure"]
        for name in ("net_pressure","footprint_pressure","gex"):
            if number(f.get(name)):
                out["context"][name]=f[name]
        if all(number(b.get("gex")) and b.get("scope")==f.get("scope") for b in segment[-3:]):
            out["context"]["GEX change/min"] = f["gex"]-segment[-2]["gex"]
            out["context"]["GEX second difference"] = f["gex"]-2*segment[-2]["gex"]+segment[-3]["gex"]
    out["notes"] = diagnostic(out["context"],out.get("book") or out["context"].get("Event book",{}),
                              out.get("recovery",{}))
    return out


def opening(history):
    pairs = []
    for prev,s in zip(history,history[1:]):
        by = {b["t"]:b["close"] for b in s["bars"]}
        if not prev["bars"] or prev["bars"][-1]["t"]!=prev["end"] or prev.get("contract")!=s.get("contract"):
            continue
        from market_session import calendar
        if str(calendar().previous_session(s["day"]).date())!=prev["day"]:
            continue
        start,end = s["start"],s["end"]
        if all(t in by for t in (start+1800,end-1800,end)):
            pairs.append([log(by[start+1800]/prev["bars"][-1]["close"]),log(by[end]/by[end-1800])])
    return dict(pairs=len(pairs),correlation=(float(np.corrcoef(np.array(pairs).T)[0,1])
                if len(pairs)>=10 and min(np.std(pairs,axis=0))>0 else None))


def report(archive, trades=(), optional=(), source="Offline replay"):
    from .forward import freeze
    result = dict(schema=SCHEMA,mode="SHADOW",source=source,
                  generated=datetime.now(timezone.utc).isoformat(),symbols={})
    books = list(trades)
    for symbol in SYMBOLS:
        hist = sorted([r for r in archive if r["symbol"]==symbol],key=lambda r:r["day"])
        if not hist:
            continue
        if len({s["day"] for s in hist})!=len(hist):
            raise ValueError("duplicate session")
        sets = []
        for s in hist:
            books.extend(s.get("trades",[]))
            bars = s["bars"]
            if bars and (any(not number(b.get("close")) or not 0<b["low"]<=b["close"]<=b["high"]
                             or b["t"]%60 or not s["start"]<b["t"]<=s["end"] for b in bars)
                         or any(a["t"]>=b["t"] for a,b in zip(bars,bars[1:]))):
                raise ValueError("invalid bar sequence")
            sets.append(observations(bars,s["end"]))
        latest = summary(hist[-1])
        if "isolation" in optional and "context" in latest:
            latest["context"]["Isolation Forest anomaly"] = anomaly(sets)
        result["symbols"][symbol]=dict(latest=latest,opening=opening(hist),
                                        frozen=freeze(sets,hist[-1]["day"]),
                                        forecasts=forecast(sets,[k for k in optional if k!="isolation"]))
    result["books"]=trade_review(books)
    return result

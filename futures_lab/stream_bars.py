"""Only exact quarterly CHART_FUTURES candles. No sampled or continuous-root substitutes."""
from datetime import timedelta
from .engine import normalize_bars, contiguous, time_of


def ingest(cache, requested, message, received, bounds):
    if message.get("service")!="CHART_FUTURES":
        return
    opened,closed=bounds
    for row in message.get("content",[]):
        if not isinstance(row,dict): continue
        code=row.get("key") or row.get("0")
        if not isinstance(code,str) or code not in requested or row.get("0",code)!=code:
            continue
        try:
            stamp=time_of(row["1"])
            end=stamp+timedelta(minutes=1)
            if not opened<=stamp<closed or not end<=received<end+timedelta(seconds=60): continue
            if any(item.get("delayed") is not None and item.get("delayed") is not False for item in (message,row)): continue
            bar=dict(time=end.isoformat(),**{k:row[str(i)] for i,k in enumerate(("open","high","low","close","volume"),2)})
            valid=normalize_bars([bar],opened,closed,received)
            if len(valid)!=1 or valid[0]["volume"]<=0 or not valid[0]["volume"].is_integer(): continue
            table=cache.setdefault(code,{})
            if end in table and table[end]!=valid[0]: table[end]=None
            else: table[end]=valid[0]
        except (TypeError,ValueError,KeyError,OverflowError,OSError):
            continue


def history(previous, streamed, opened,closed,now):
    by_time={b["time"]:b for b in previous}
    for bar in streamed:
        if bar is None: raise ValueError("bar history revised or truncated")
        if bar["time"] in by_time and by_time[bar["time"]]!=bar: raise ValueError("bar history revised or truncated")
        by_time[bar["time"]]=bar
    bars=normalize_bars(list(by_time.values()),opened,closed,now)
    if not bars: raise ValueError("awaiting exact Schwab candles")
    if time_of(bars[0]["time"])!=opened+timedelta(minutes=1) or not contiguous(bars):
        raise ValueError("incomplete Schwab history")
    if now-time_of(bars[-1]["time"])>timedelta(seconds=85): raise ValueError("stale Schwab history")
    return bars

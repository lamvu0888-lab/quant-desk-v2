"""Read-only extraction. No Journal constructor, schema operations or market requests."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3

from futures_lab.engine import STRATEGIES, normalize_bars, same_contract, pnl
from hedge_context import book_point, exact_contract
from market_session import rth_bounds
from v3_provenance import live_record, display_only
from .models import number

UTC = timezone.utc


def epoch(s):
    t = datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise ValueError("missing timezone")
    return t.timestamp()


@contextmanager
def reader(path=None):
    if path is not None:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as db:
            db.execute("PRAGMA query_only=ON")
            yield db, "?"
    else:
        import psycopg
        with psycopg.connect(os.environ["MONITOR_JOURNAL_DSN"],connect_timeout=3,
                options="-c default_transaction_read_only=on -c statement_timeout=1800 -c lock_timeout=200 -c idle_in_transaction_session_timeout=5000",
                autocommit=True) as db:
            yield db,"%s"


def records(conn, symbol, kind, day, cap, maximum):
    db, mark = conn
    sql = """SELECT origin, CASE WHEN length(payload)<=? THEN payload END
             FROM qd25_observation WHERE symbol=? AND kind=? AND scope=?
             ORDER BY origin DESC LIMIT ?"""
    rows = db.execute(sql.replace("?",mark),(maximum,symbol,kind,day,cap+1))
    size = 0
    for i,(origin,body) in enumerate(rows):
        if i>=cap or not body:
            raise ValueError("archive bound exceeded")
        size += len(body)
        if size>32_000_000:
            raise ValueError("archive byte budget")
        yield epoch(origin),json.loads(body)


def load_day(conn, symbol, day, cutoff):
    opened,closed = rth_bounds(day)
    lo,hi = opened.timestamp(),closed.timestamp()
    if hi>cutoff:
        raise ValueError("unfinished cash session")
    pack = dict(symbol=symbol,day=day,start=lo,end=hi,bars=[],quotes=[],trades=[],rejected=0)
    if symbol in ("MES","MNQ"):
        for origin,d in records(conn,symbol,"futures_lab_session_v1",day,1,8_000_000):
            code = d.get("contract")
            if not (origin<=cutoff and not display_only(d) and d.get("session")==day
                    and d.get("mode")=="PAPER_ONLY" and d.get("real_trading") is False
                    and d.get("version") in ("futures-paper.1","futures-paper.1-globex.1")
                    and exact_contract(symbol,code)):
                raise ValueError("unsupported paper session")
            pack.update(source="Archived futures bars · receipt times unavailable",contract=code)
            at = datetime.fromtimestamp(origin,UTC)
            for b in normalize_bars(d["bars"],opened,closed,at):
                pack["bars"].append(dict(b,t=epoch(b["time"])))
            for name,book in d["trades"].items():
                for b in book:
                    start,finish = epoch(b["filled_at"]),epoch(b["exit_at"])
                    if not lo<=start<finish<=hi:
                        continue
                    if not (name in STRATEGIES and b["qty"]==1 and b["side"] in (1,-1)
                            and same_contract(symbol,code,b["contract"]) and finish<=origin
                            and b["fill_source"]=="Schwab" and b["pnl"]==pnl(symbol,b,b["exit"])
                            and b["side"]*(b["fill"]-b["stop"])>0):
                        pack["rejected"]+=1
                        continue
                    pack["trades"].append(dict(day=day,symbol=symbol,variant=name,unit="net paper USD",
                        minute=int((start-lo)/60),side=b["side"],entry=b["fill"],stop=b["stop"],
                        target=b["target"],reason=b["exit_reason"],R=b["pnl"]))
        if "contract" in pack:
            for ts,q in records(conn,symbol,"futures_book_v1",day,16000,4096):
                if not lo<=ts<=hi:
                    continue
                point = book_point(symbol,datetime.fromtimestamp(ts,UTC).isoformat(),q)
                if point and not display_only(q) and same_contract(symbol,point["contract"],pack["contract"]):
                    pack["quotes"].append([ts,q["bid"],q["ask"],q["bid_size"],q["ask_size"]])
            pack["quotes"].reverse()
        return pack
    bars = {}
    sources = set()
    for origin,d in records(conn,symbol,"v3_scan",day,1800,250000):
        s = d.get("signal") or {}
        b = d.get("ohlcv") or {}
        if not (live_record({"payload":d}) and s.get("symbol")==symbol and s.get("session")==day
                and s.get("version")=="3.0-shadow.3" and s.get("source") in ("Webull","Schwab")
                and s.get("at") and d.get("received") and s.get("processed")
                and s.get("quality",{}).get("price")=="observed completed 1m"):
            pack["rejected"]+=1
            continue
        t = epoch(s["at"])
        if not (lo<t<=hi and t%60==0 and t<=epoch(d["received"])<=origin
                and t<=epoch(s["processed"])<=origin<=min(cutoff,t+60)
                and all(number(b.get(k)) for k in ("open","high","low","close"))
                and 0<b["low"]<=min(b["open"],b["close"])<=max(b["open"],b["close"])<=b["high"]
                and b["close"]==s["price"]):
            pack["rejected"]+=1
            continue
        if t in bars and bars[t]["close"]!=b["close"]:
            raise ValueError("conflicting close")
        sources.add(s["source"])
        item = dict(b,t=t,seen=origin)
        if t>lo+1800:
            f = s.get("features") or {}
            gamma = (s.get("freshness") or {}).get("gamma")
            if (gamma and 0<=origin-epoch(gamma)<=120 and epoch(gamma)>=lo+1800
                    and s["quality"].get("gamma")=="modeled" and number(f.get("gex"))
                    and f["gex"]==(d.get("context") or {}).get("gex")):
                item.update(gex=f["gex"],scope=d.get("scope"))
            for k in ("net_pressure","footprint_pressure"):
                if number(f.get(k)):
                    item[k] = f[k]
        bars[t] = item  # first receipt wins (query is newest first)
    if len(sources)>1:
        raise ValueError("mixed cash providers")
    pack.update(bars=[bars[t] for t in sorted(bars)],source=next(iter(sources),"Unavailable"))
    return pack

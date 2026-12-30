"""Dashboard-only. Existing journal, no producer hooks or provider calls."""
from datetime import datetime, timedelta
from functools import lru_cache
from math import isfinite
from hashlib import sha256
import json
import secrets
import streamlit as st
from market_session import ET, calendar, rth_bounds
from hedge_context import ROOTS, align, native_legs, read_book_returns

SYMBOLS = ("SPX", "SPY", "QQQ")
# Provenance: decision_flow.build_decision -> validate_exposure (Tradytics, by strike,
# usd_per_1pct_move) -> movement_signal -> v3_movement.record. Not the flow timeline.
VERSIONS = {"3.0-shadow.3"}
RULES = {"2.8.6", "2.8.8"}


def stamp(x):
    try:
        t = datetime.fromisoformat(x)
        return int(t.timestamp()*1000) if t.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def number(x):
    return x if type(x) in (int, float) and isfinite(x) else None


@lru_cache(maxsize=48)
def days(last):
    cal = calendar()
    return [str(cal.session_offset(last, -i).date()) for i in range(20)]


def project(symbol, day, scans, decisions, cutoff):
    opened, closed = rth_bounds(day)
    lo, hi = (int(x.timestamp()*1000) for x in (opened, closed))
    events, scopes = [], set()
    receipts = dict(decisions)
    for origin, item in scans:
        s = item.get("signal") or {}
        f = s.get("features") or {}
        scope = item.get("scope","")
        if not isinstance(scope,str):
            continue
        if scope == "All DTE":
            expiry = None
        else:
            try:
                dte, expiry = scope.split(" DTE · ")
                if int(dte)<0 or (opened.date()+timedelta(days=int(dte))).isoformat()!=expiry:
                    continue
            except (ValueError,TypeError,OverflowError):
                continue
        seen, processed = stamp(origin), stamp(s.get("processed"))
        if not (s.get("preview") is False and s.get("symbol")==symbol and s.get("session")==day
                and seen and processed and lo <= processed <= seen <= min(hi,cutoff)
                and s.get("version") in VERSIONS and item.get("model") in RULES):
            continue
        t = stamp((s.get("freshness") or {}).get("gamma"))
        g = number(f.get("gex"))
        if not (t and lo<=t<hi and t<=processed and g is not None and
                (s.get("quality") or {}).get("gamma")=="modeled" and
                (item.get("context") or {}).get("gex")==g):
            t = g = None
        dealer = receipts.get(origin) or {}
        receipt = stamp(dealer.get("received_at"))
        if not (t and receipt and t <= receipt <= seen and dealer.get("state")=="Verified"
                and stamp(dealer.get("model_at"))==t):
            receipt = t = g = None
        seen_at = seen
        scopes.add(scope)
        leg = ((s.get("futures_cvd") or {}).get("legs") or {}).get("NQ" if symbol=="QQQ" else "ES") or {}
        events.append([seen,scope,t,g,receipt,seen_at,s.get("regime"),s.get("type"),s.get("side"),
                       s.get("state"),item.get("decision"),item.get("setup"),item.get("score"),
                       (item.get("blockers") or [s.get("reason")])[0],number(f.get("net_value")),
                       number(leg.get("cvd")),f.get("compressed"),f.get("breakout"),f.get("sweep"),
                       number(s.get("price")),s.get("source"),number(f.get("proxy_composite")),
                       [(label, number((item.get("gamma_levels") or {}).get(k))) for label,k in
                        (("call wall","call_wall"),("put wall","put_wall"),("flip","flip"))] if t else [], item.get("model"), stamp(s.get("at")), native_legs(symbol,s,seen)])
    return dict(start=lo,end=hi,unidentified=len(scans)-len(events),missing=sum(e[2] is None for e in events),events=sorted(events,key=lambda x:x[0]),scopes=sorted(scopes))


ARCHIVE_SQL = """SELECT v.origin,v.payload,
    CAST((CAST(p.payload AS JSON)->'dealer') AS TEXT)
    FROM qd25_observation v LEFT JOIN qd25_observation p
    ON p.symbol=v.symbol AND p.kind='paper_scan_event' AND p.scope=v.scope AND p.origin=v.origin
    WHERE v.symbol=? AND v.kind='v3_scan' AND v.scope=? AND v.origin>=? AND v.origin<?
    ORDER BY v.origin LIMIT 101"""


@st.cache_data(ttl=1800, max_entries=100, show_spinner=False)
def _slice(_db, _journal, identity, symbol, day, start, end):
    sql=ARCHIVE_SQL if _journal.dsn else ARCHIVE_SQL.replace(
        "CAST((CAST(p.payload AS JSON)->'dealer') AS TEXT)", "json_extract(p.payload,'$.dealer')")
    rows=_db.execute(_journal.sql(sql),(symbol,day,start,end)).fetchall()
    if len(rows)>100 or len(set(r[0] for r in rows))!=len(rows):
        raise ValueError("ambiguous scan")
    scans=[(t,json.loads(v)) for t,v,_ in rows]
    dealers=[(t,json.loads(r)) for t,_,r in rows if r]
    return project(symbol,day,scans,dealers,stamp(end))


@st.cache_data(ttl=60, max_entries=36, show_spinner=False)
def archive(_journal, identity, symbol, day, hedge=False):
    try:
        if symbol not in SYMBOLS or not _journal:
            return {}
        op,cl = rth_bounds(day)
        now=datetime.now(op.tzinfo)
        end=min(now,cl)
        snap=project(symbol,day,[],[],stamp(end.isoformat()))
        with _journal.connection() as db:
            if _journal.dsn:
                db.execute("SET TRANSACTION READ ONLY")
                db.execute("SET LOCAL statement_timeout = '1200ms'")
                db.execute("SET LOCAL lock_timeout = '150ms'")
            else:
                db.execute("PRAGMA query_only=ON")
            args=(symbol,day,op.isoformat(),end.isoformat())
            start=op
            while start<end:
                boundary=min(start+timedelta(minutes=60),end)
                page=_slice(db,_journal,identity,symbol,day,start.isoformat(),boundary.isoformat())
                for key in ("unidentified","missing"):
                    snap[key]+=page[key]
                snap["events"].extend(page["events"])
                snap["scopes"]=sorted(set(snap["scopes"]+page["scopes"]))
                start=boundary
            peers={}
            for peer in SYMBOLS:
                if peer==symbol:
                    continue
                row=db.execute(_journal.sql(
                    "SELECT origin,payload FROM qd25_observation WHERE symbol=? AND kind='v3_scan' "
                    "AND scope=? AND origin>=? AND origin<? ORDER BY origin DESC LIMIT 1"),
                    (peer,*args[1:])).fetchone()
                if row:
                    sig=json.loads(row[1]).get("signal",{})
                    price=number(sig.get("price"))
                    if (sig.get("preview") is False and sig.get("symbol")==peer and sig.get("session")==day
                            and price and price>0 and stamp(sig.get("at")) and
                            stamp(sig["at"])<=stamp(row[0])<=int(datetime.now(ET).timestamp()*1000)):
                        peers[peer]=dict(price=price,stamp="Saved · "+datetime.fromisoformat(sig["at"]).astimezone(ET).strftime("%H:%M ET"))
        result=dict(snap,peers=peers)
        if hedge:
            try:
                book=read_book_returns(_journal,day,op,end,ROOTS[symbol][1])
                result["hedge"]=align(symbol,snap["events"],book)
            except Exception:
                result["hedge"]=align(symbol,snap["events"],{})
                result["hedgeIssue"]="Micro futures book archive unavailable; native evidence only."
        return result
    except Exception:
        return {"issue":"Archive unavailable or coverage limit reached"}


def attach(ctx, data, decision, read):
    if ctx.ticker not in SYMBOLS or ctx.preview:
        return
    try:
        data["archiveChannel"]=channel(ctx.ticker)
        timing=decision.get("feed_timing") or {}
        if data.get("gex") is not None and timing.get("dealer_state")=="Verified":
            data["modelTime"]=stamp(timing.get("dealer_model_at"))
            data["modelReceipt"]=stamp(timing.get("dealer_received_at"))
        plan=read.get("plan") or {}
        data["outlook"]={key:plan.get(key) for key in ("bias","state","agreement","direction","trigger","invalidation")}
        watch=decision.get("movement_v3") or {}
        data["evidence"]=dict(structure=watch.get("type"),side=watch.get("side"),
            compressed=(watch.get("features") or {}).get("compressed"),
            regime=(read.get("regime") or {}).get("label"),
            ema=decision.get("ema"),vwap=number(decision.get("vwap")),
            cross=number((watch.get("features") or {}).get("proxy_composite")),
            flow=number((watch.get("features") or {}).get("net_value")),
            acceleration=number((watch.get("features") or {}).get("footprint_acceleration")),
            persistence=number((watch.get("features") or {}).get("persistence")))
    except Exception:
        data["archive"]={"issue":"Session archive unavailable"}


def channel(symbol):
    if "_overview_bus" not in st.session_state:
        st.session_state["_overview_bus"]=secrets.token_hex(20)
    return st.session_state["_overview_bus"]+"-"+symbol


def history_component(journal,ticker,last):
    from market_board import _board, _asset_revision
    if not journal or ticker not in SYMBOLS:
        return
    offset=st.session_state.get("overview_offset",0)
    try:
        dates=days(str(last))
        args = (sha256(str(journal.dsn or journal.path).encode()).hexdigest(),
                ticker, dates[offset], bool(st.session_state.get("price_hedge_context",False)))
        if journal.dsn and not st.session_state.get("desk_paused", False):
            from overview_reads import history
            snap, pending = history.poll(args, lambda: archive(journal, *args), 60)
        else:
            snap, pending = archive(journal, *args), False
        if pending:
            output = {"loading": True, "request": secrets.token_hex(8)}
        else:
            output = dict(snap or {"issue": "Archive unavailable"}, dates=dates,
                          offset=offset, asof=int(datetime.now(ET).timestamp()*1000))
    except Exception:
        output={"issue":"Calendar or journal unavailable"}
    def change():
        value=st.session_state.get("overview_dates")
        if isinstance(value,dict) and value.get("ticker")==ticker and type(value.get("offset")) is int and 0<=value["offset"]<20:
            st.session_state["overview_offset"]=value["offset"]
    component,_=_board(_asset_revision())
    component(data={"archiveOnly":True,"ticker":ticker,"channel":channel(ticker),"history":output},
              height=1,tab_index=-1,key="overview_dates",default=None,on_change=change)


"""Elected paper-worker side task; verified Webull closed bars and Schwab quote paper fills."""
from datetime import datetime, timedelta, timezone
from .engine import (VERSION,SPEC,TICK,FEE,DAILY,STRATEGIES,normalize_bars,
                     contiguous,evaluate,replay,entry,pnl,summarize,time_of,num,aligned,same_contract,contract_key)
import hashlib
import json
import re

KIND="futures_lab_session_v1"
def quote(root,body,now,contract):
    """Only exact active quarterly contract, fresh two-sided sized tick-aligned book."""
    try:
        keys=[k for k in body if k=="/"+root or re.fullmatch("/"+root+r"[HMUZ]\d{2}",k)]
        if len(keys)!=1: return None
        obj=body[keys[0]];ref=obj["reference"];q=obj["quote"]
        if obj.get("assetMainType")!="FUTURE" or obj.get("realtime") is not True or ref.get("futureIsActive") is not True: return None
        active=ref.get("futureActiveSymbol") or obj.get("symbol")
        if not active: return None
        active="/"+active.lstrip("/")
        month,year=contract_key(root,active)
        if len(year)!=2 or (int(year)+2000-now.year)*12+dict(H=3,M=6,U=9,Z=12)[month]-now.month not in range(0,13): return None
        if keys[0] not in ("/"+root,active) or obj.get("symbol") not in ("/"+root,active) or not same_contract(root,contract,active): return None
        if ref.get("futureMultiplier") is not None and num(ref["futureMultiplier"])!=SPEC[root]: return None
        if ref.get("futureExpirationDate") is not None and time_of(ref["futureExpirationDate"])<=now: return None
        if any(x.get("delayed") or x.get("stale") or x.get("sandbox") or x.get("source") in ("sandbox","demo","preview") for x in (obj,ref,q)): return None
        bt=time_of(q.get("bidTime") or q["quoteTime"]);at=time_of(q.get("askTime") or q["quoteTime"])
        if not all(timedelta(0)<=now-t<=timedelta(seconds=5) for t in (bt,at)): return None
        bid,ask,bs,az=(num(q[k]) for k in ("bidPrice","askPrice","bidSize","askSize"))
        if not (0<bid<=ask and ask-bid<=4*TICK and bs>=1 and az>=1 and aligned(bid) and aligned(ask)): return None
        return dict(contract=active,bid=bid,ask=ask,bid_size=bs,ask_size=az,at=min(bt,at).isoformat(),observed=now.isoformat(),source="Schwab")
    except (KeyError,TypeError,ValueError,OverflowError,AttributeError,OSError): return None

def independent_book(root,raw,received):
    if not isinstance(raw,dict): return None
    for obj in raw.values():
        if isinstance(obj,dict):
            ref=obj.get("reference") or {}
            if not isinstance(ref,dict): continue
            code=ref.get("futureActiveSymbol") or obj.get("symbol")
            if isinstance(code,str) and re.fullmatch("/?"+root+r"[HMUZ]\d{2}",code):
                return quote(root,raw,received,code)
    return None

def blank(day):
    return dict(version=VERSION,session=day,mode="PAPER_ONLY",real_trading=False,
                contract=None,bars=[],positions={},pending={},trades={s:[] for s in STRATEGIES},
                evaluations={s:0 for s in STRATEGIES},rejections={},last_bar=None,status="waiting",replay=None)
def reject(s,name):
    s["rejections"][name]=s["rejections"].get(name,0)+1
def record_decision(root,s,name,sig,now,state,reason):
    key="|".join((root,s["session"],s["version"],name,sig["time"]))
    ident=hashlib.sha256(key.encode()).hexdigest()
    s.setdefault("decisions",[]).append(dict(signal_id=ident,name=name,at=now.isoformat(),
        state=state,reason=reason,score=sig["score"],side=sig["side"],entry=sig["entry"],
        stop=sig["stop"],target=sig["target"],contract=s["contract"],bar=sig["time"]))
    return ident

def cancel_pending(root,s,now,reason):
    for name,sig in s["pending"].items():
        record_decision(root,s,name,sig,now,"rejected",reason)
        reject(s,reason)
    s["pending"]={}

def advance(root,s,bars,book,now,opened,closed):
    """Never recreate missed entries; only a quote after observation may fill a pending signal."""
    if s["mode"]!="PAPER_ONLY" or s.get("real_trading") is not False: raise ValueError("paper-only invariant")
    for name,p in list(s["positions"].items()):
        if not book or not same_contract(root,p["contract"],book["contract"]) or time_of(book["at"])<=time_of(p["filled_at"]): continue
        px=book["bid"] if p["side"]==1 else book["ask"]
        reason=("stop" if p["side"]*(px-p["stop"])<=0 else "target" if p["side"]*(px-p["target"])>=0 else
                "time" if now>=closed-timedelta(minutes=5) or now-time_of(p["filled_at"])>=timedelta(minutes=30) else None)
        if reason:
            s["trades"][name].append(dict(**p,exit=px,exit_at=book["at"],exit_reason=reason,pnl=pnl(root,p,px)))
            del s["positions"][name]
    for name,sig in list(s["pending"].items()):
        if now-time_of(sig["seen_at"])>timedelta(seconds=65) or now>=closed-timedelta(minutes=5):
            record_decision(root,s,name,sig,now,"rejected","expired signal")
            reject(s,"expired signal");del s["pending"][name];continue
        if not book or time_of(book["at"])<=time_of(sig["seen_at"]): continue
        px=book["ask"] if sig["side"]==1 else book["bid"]
        p=entry(root,sig,px)
        remaining=DAILY+sum(t["pnl"] for t in s["trades"][name])
        if p and p["risk"]<=remaining and name not in s["positions"]:
            record_decision(root,s,name,sig,now,"filled","verified paper quote")
            s["positions"][name]=dict(**p,contract=book["contract"],filled_at=book["at"],fill_source=book["source"])
        else:
            record_decision(root,s,name,sig,now,"rejected","risk/price gate")
            reject(s,"risk/price gate")
        del s["pending"][name]
    if not bars or bars[-1]["time"]==s["last_bar"]: return
    s["last_bar"]=bars[-1]["time"]
    if (time_of(bars[0]["time"])!=opened+timedelta(minutes=1) or not contiguous(bars) or
        not timedelta(0)<=now-time_of(bars[-1]["time"])<=timedelta(seconds=85) or now>=closed-timedelta(minutes=6)):
        reject(s,"stale/incomplete closed bars or cutoff");return
    for name,sig in evaluate(bars).items():
        s["evaluations"][name]+=1
        if name not in s["positions"] and name not in s["pending"] and sum(t["pnl"] for t in s["trades"][name])>-DAILY:
            ident=record_decision(root,s,name,sig,now,"pending",sig["reason"])
            s["pending"][name]=dict(**sig,seen_at=now.isoformat(),signal_id=ident)
        else:
            reason="existing position" if name in s["positions"] else "pending signal" if name in s["pending"] else "daily loss"
            record_decision(root,s,name,sig,now,"rejected",reason)
            reject(s,reason)
def save(j,root,day,now,s):
    ident=f"{KIND}:{root}:{day}"
    with j.connection() as db:
        q=s.get("quote")
        if q and q.get("observed")==now.isoformat():
            key=f'futures_book_v1:{root}:{q["contract"]}:{q["at"]}'
            if j._insert(db,key,root,"futures_book_v1",day,now,q):
                s["quote_count"]=s.get("quote_count",0)+1
        db.execute(j.sql("INSERT INTO qd25_observation(id,symbol,kind,scope,origin,payload) VALUES(?,?,?,?,?,?) "
                         "ON CONFLICT(id) DO UPDATE SET origin=excluded.origin,payload=excluded.payload"),
                   (ident,root,KIND,day,now.isoformat(timespec="microseconds"),json.dumps(s,allow_nan=False,separators=(",",":"))))
def cycle(j,webull,schwab,now,assert_lock=lambda:None,stopping=None):
    from market_session import active_session,rth_bounds
    day=str(active_session(now));opened,closed=rth_bounds(day)
    # Cash RTH only; no overnight entries or stale after-close simulated fills.
    regular=opened<=now<closed
    if not regular and now>closed+timedelta(minutes=30): return
    raw={}
    if regular and schwab:
        try: raw=schwab.client._get("/quotes",{"symbols":"/MES,/MNQ","fields":"quote,reference"})
        except Exception: pass
    received=datetime.now(timezone.utc)
    for root in SPEC:
        if stopping and stopping.is_set(): return
        prior=j.records(root,KIND,scope=day,limit=1)
        s=prior[0]["payload"] if prior else blank(day)
        if not prior:
            previous=j.records(root,KIND,limit=1)
            if previous and (previous[0]["payload"].get("positions") or previous[0]["payload"].get("status")=="prior session unresolved; entries blocked"):
                s["status"]="prior session unresolved; entries blocked"
                assert_lock();save(j,root,day,received,s);continue
        if s["status"]=="prior session unresolved; entries blocked": continue
        if not regular:
            # Attempt to complete the archive only; never fill from after-close history.
            if s.get("bar_source")=="Schwab":
                stream=getattr(schwab,"paper_stream",None)
                if stream and s["contract"]:
                    from .stream_bars import history
                    try:
                        s["bars"]=history(s["bars"],stream.lab_bars(day,root,s["contract"]),opened,closed,closed)
                    except ValueError: pass
            elif webull:
                try:
                    feed=webull.futures_activity(root,received,day)
                    snap=feed.snapshot;code=feed.obj.get("contract")
                    if (not feed.error and snap and not snap.meta.get("sandbox") and snap.meta.get("delay_minutes")==0
                        and snap.meta.get("symbol")==code and code and (not s["contract"] or s["contract"]==code)):
                        contract_key(root,code)
                        bars=normalize_bars(feed.obj["points"],opened,closed,received)
                        if bars and bars[:len(s["bars"])]==s["bars"]:
                            s["contract"]=code;s["bars"]=bars
                except Exception: pass
            if s["bars"] and (not s.get("replay") or s["replay"].get("bars")!=len(s["bars"])):
                s["replay"]=replay(root,s["bars"],opened,closed)
            cancel_pending(root,s,received,"session closed")
            s["quote"]=None
            s["status"]="closed; unresolved simulated positions" if s["positions"] else "closed"
            assert_lock();save(j,root,day,received,s);continue
        sample=independent_book(root,raw,received)
        s["quote"]=sample
        stream=getattr(schwab,"paper_stream",None)
        try:
            streamed=[]
            if sample and stream and hasattr(stream,"lab_bars"):
                streamed=stream.lab_bars(day,root,sample["contract"])
            feed=webull.futures_activity(root,received,day) if webull and s.get("bar_source")!="Schwab" else None
            snap=feed.snapshot if feed and not feed.error else None
            if s.get("bar_source")=="Schwab" or (not s["bars"] and not snap and sample and stream):
                from .stream_bars import history
                if not sample: raise ValueError("Schwab book unavailable")
                code=sample["contract"]
                if s["contract"] and code!=s["contract"]: raise ValueError("rollover: no mixed histories")
                bars=history(s["bars"],streamed,opened,closed,received)
                s["bar_source"]="Schwab"
            else:
                if not snap or snap.meta.get("sandbox") or snap.meta.get("delay_minutes")!=0:
                    raise ValueError("unverified feed")
                code=feed.obj["contract"]
                if snap.meta.get("symbol")!=code: raise ValueError("contract mismatch")
                contract_key(root,code)
                if s["contract"] and s["contract"]!=code: raise ValueError("rollover: no mixed histories")
                bars=normalize_bars(feed.obj["points"],opened,closed,received)
                s["bar_source"]="Webull"
            if not bars: raise ValueError("no completed bars")
            if s["bars"] and bars[:len(s["bars"])]!=s["bars"]:
                # Never rewrite historical paper evidence on a provider revision.
                raise ValueError("bar history revised or truncated")
            s["contract"]=code;s["bars"]=bars
            book=quote(root,raw,received,code)
            s["status"]=s["bar_source"]+(" · verified bars and quote" if book else " · verified bars; quote unavailable, fills blocked")
            s["quote"]=book
            advance(root,s,bars,book,received,opened,closed)
        except Exception as exc:
            detail=str(exc) if str(exc) in ("Schwab book unavailable","incomplete Schwab history","stale Schwab history","awaiting exact Schwab candles","bar history revised or truncated","rollover: no mixed histories","contract mismatch","no completed bars","unverified feed","invalid futures bar","contract identity") else type(exc).__name__
            s["status"]="data blocked: "+detail
            # Existing stop/target management still uses a valid same-contract quote.
            if s["contract"]:
                book=quote(root,raw,received,s["contract"]);s["quote"]=book
                cancel_pending(root,s,received,"feed blocked")
                advance(root,s,[],book,received,opened,closed)
        assert_lock();save(j,root,day,received,s)

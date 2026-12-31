"""Prospective research. Bounded reads from the existing journal, never an order path."""
from datetime import datetime, timezone
import json
from math import log, sqrt, erf, isfinite
import os
import threading
import time

from hedge_context import book_point
from market_session import rth_bounds, ET
from v3_provenance import live_record, display_only
from . import SYMBOLS

UTC = timezone.utc
FUT = ("MES", "MNQ")
KIND = "qd_prediction_shadow_1"
KEEP = 35
# Index prefix and both time bounds are mandatory. Never read the mutable session blob.
READ = """SELECT origin, CASE WHEN octet_length(payload)<=16384 THEN payload END
          FROM qd25_observation WHERE symbol=%s AND kind=%s AND scope=%s
          AND origin>=%s AND origin<%s ORDER BY origin DESC LIMIT %s"""
SAVE = """INSERT INTO qd25_observation AS o (id,symbol,kind,scope,origin,payload)
          VALUES (%s,%s,%s,%s,%s,%s)
          ON CONFLICT (id) DO UPDATE SET scope=excluded.scope,
              origin=excluded.origin,payload=excluded.payload
          WHERE o.kind=excluded.kind AND o.symbol=excluded.symbol AND o.scope<excluded.scope"""
# No corrections within a day. Ring replaces only our own old slots after 35 days.
def iso(t):
    return datetime.fromtimestamp(t, UTC).isoformat()


def stamp(x):
    dt = datetime.fromisoformat(x)
    if not dt.tzinfo:
        raise ValueError("naive time")
    return dt.timestamp()


def numeric(x):
    return type(x) in (float,int) and isfinite(x)


def point(sym, day, start, origin, d):
    seen = stamp(origin)
    if sym in FUT:
        p = book_point(sym,origin,d)
        if not p or display_only(d):
            return
        end = int(seen//60+1)*60
        if end-stamp(d["at"])>30:
            return
        bid, ask = d["bid_size"],d["ask_size"]
        return end, p["mid"], p["contract"], {"imbalance":round((bid-ask)/(bid+ask),4)}
    s = d["signal"]
    q = s["quality"]
    t = stamp(s["at"])
    b = d["ohlcv"]
    if not (live_record({"payload":d}) and s["symbol"]==sym and s["session"]==day
            and s["source"] in ("Webull","Schwab") and s["version"]=="3.0-shadow.3"
            and q["price"]=="observed completed 1m" and start<t and t%60==0
            and t<=stamp(d["received"])<=seen<=t+60 and t<=stamp(s["processed"])<=seen
            and all(numeric(b[k]) for k in ("open","close","high","low"))
            and 0<b["low"]<=min(b["open"],b["close"])<=max(b["open"],b["close"])<=b["high"]
            and b["close"]==s["price"]):
        return
    extra = {}
    for name,key,quality in (("gamma","gex","modeled"),("netflow","net_value","observed"),
                             ("iv","atm_iv","observed"),("cvd","cvd_value","observed")):
        try:
            at = stamp(s["freshness"][name])
            val = s["features"][key]
            if (q[name]==quality and numeric(val) and start+1800<=at<=seen
                    and seen-at<=120 and (key!="gex" or d["context"]["gex"]==val)):
                extra[key]=val
                extra[key+"_at"]=int(at)
        except (TypeError,KeyError,ValueError,OverflowError):
            continue
    return int(t),b["close"],s["source"],extra


def extract(sym,day,start,cutoff,rows):
    points, bad = {},set()
    for origin,body in rows:  # newest first
        try:
            if not body or stamp(origin)>cutoff:
                continue
            p = point(sym,day,start,origin,json.loads(body))
            if not p:
                continue
            t,price,source,details=p
            if t>cutoff or t<=start and sym not in FUT:
                continue
            if t in points:
                if source!=points[t][1] or (sym not in FUT and price!=points[t][0]):
                    bad.add(t)
                continue
            points[t]=price,source,details,origin
        except (TypeError,KeyError,ValueError,OverflowError,AttributeError):
            continue
    return {k:v for k,v in points.items() if k not in bad}


def forecast(sym,pts,t,end):
    """Fixed-prior HMM. Forecast conditional first and second moments, never fit here."""
    import numpy as np
    from .models import regime, MEAN, SD, TRANSITION
    if t not in pts or end-t<300:
        return
    price,src,ctx,receipt=pts[t]
    grid=[pts.get(k) for k in range(t-1800,t+1,60)]
    # Never splice futures contracts. Cash provider switches and gaps have no emission.
    if sym in FUT and any(v and v[1]!=src for v in grid):
        return
    returns=[log(b[0]/a[0]) if a and b and a[1]==b[1] else None
             for a,b in zip(grid,grid[1:])]
    good=[v for v in returns if v is not None]
    row=dict(mode="SHADOW",asof=t,price=price,source=src,receipt=receipt,
             n=len(good),context=ctx,forecasts={})
    if sum(v is not None for v in grid[:4])==0 or len(good)<12 or all(x is None for x in returns[-4:]):
        return row
    sigma=max(1e-5,float(np.std(good)))
    if len(good)==30:
        result=regime(good)
        p=np.array(list(result["filtered"].values()))
        row["change"]=round(result["change_mass"],5)
    else:
        from .models import STATES
        p=np.array([.05,.2,.5,.1,.1,.03,.02])
        for i in range(15,30):
            p=p@TRANSITION
            past=[v for v in returns[:i] if v is not None]
            if returns[i] is not None and len(past)>=6:
                z=np.clip(returns[i]/max(1e-6,np.std(past)),-10,10)
                p*=np.exp(-.5*((z-MEAN)/SD)**2)/SD
                p/=p.sum()
        result={"state":STATES[p.argmax()]}
    row.update(state=result["state"],bull=round(float(p[0]+p[1]),5),
               panic=round(float(p[5]),5),volatility_bp=round(sigma*1e4,4))
    # Center the prior at its long-run mean to avoid extrapolating a fixed drift.
    equilibrium=np.linalg.matrix_power(TRANSITION,512)[0]
    mu=MEAN-equilibrium@MEAN
    # Block transition for [mass, first moment, second moment].
    z=np.zeros_like(TRANSITION)
    m1=TRANSITION*mu
    step=np.block([[TRANSITION,m1,TRANSITION*(SD**2+mu**2)],
                   [z,TRANSITION,2*m1],[z,z,TRANSITION]])
    initial=np.r_[p,np.zeros(14)]
    horizons={h:str(h) for h in (5,15,30,60) if t+h*60<=end}
    last=int((end-t)//60)
    horizons.setdefault(last,"close")
    for i in horizons:
        _,first,second=np.split(initial@np.linalg.matrix_power(step,i),3)
        m=float(first.sum())
        sd=sqrt(max(1e-9,float(second.sum())-m*m))
        def cdf(z):
            return .5*(1+erf((z-m)/(sd*sqrt(2))))
        band=.35*sqrt(i)
        down,up=cdf(-band),1-cdf(band)
        row["forecasts"][horizons[i]]=dict(end=t+60*i,band_bp=round(band*sigma*1e4,4),
            down=round(down,6),flat=round(1-up-down,6),up=round(up,6),
            loss_1pct=round(cdf(log(.99)/sigma),8))
    return row


def slot(sym,day,t):
    return f"{KIND}:{sym}:{datetime.fromisoformat(day).toordinal()%KEEP}:{int(t//60)%1440 if t%300==0 else 1440}"


def collect(db,now,cache,clock=time.time):
    local=datetime.fromtimestamp(now,ET)
    day=local.date().isoformat()
    bounds=rth_bounds(day)
    if not bounds:
        return {}
    start,end=[int(b.timestamp()) for b in bounds]
    t=int(now//60)*60
    if not start-3*3600<=t<=end or now-t>58:
        return {}
    saved={}
    for sym in SYMBOLS:
        if sym not in FUT and t<=start:
            continue
        if clock()-now>6 or clock()>=t+59:
            break
        future=sym in FUT
        # Futures premarket and RTH use separate windows. Never cross the opening boundary.
        floor=start-4*3600 if future and t<start else start
        pts={k:v for k,v in cache.get(sym,{}).items() if max(floor+60,t-1800)<=k<=t}
        lower=max(floor,t-1860,max(pts,default=0))
        cap=200 if future else 42
        rows=db.execute(READ,(sym,"futures_book_v1" if future else "v3_scan",
                         day,iso(lower),iso(t if future else now),cap)).fetchall()
        if len(rows)>=cap:
            continue
        pts.update(extract(sym,day,start,now,rows))
        cache[sym]=pts
        row=forecast(sym,pts,t,end if t>=start else start)
        if not row and t in pts and (0<=end-t<300 or t==start):
            price,src,_,receipt=pts[t]
            row=dict(mode="SHADOW",asof=t,price=price,source=src,receipt=receipt,
                     n=0,context={},forecasts={})
        if not row or clock()>=t+59:
            continue
        row["session"]="premarket" if t<start else "cash"
        if t<start and "close" in row["forecasts"]:
            row["forecasts"]["open"]=row["forecasts"].pop("close")
        issued=iso(clock())
        row["issued"]=issued
        raw=json.dumps(row,allow_nan=False,separators=(",",":"))
        if len(raw)<=2048:
            # One additional slot for the first off-grid startup forecast each day.
            if t%300==0 or row["forecasts"]:
                db.execute(SAVE,(slot(sym,day,t),sym,KIND,day,issued,raw))
            saved[sym]=row
    return saved


def tick(dsn,cache):
    import psycopg
    # One short-lived connection, nonblocking election during a restart.
    with psycopg.connect(dsn,connect_timeout=3,autocommit=True,
            application_name="qd_shadow_v1",options="-c statement_timeout=350 -c lock_timeout=35 "
            "-c idle_session_timeout=10000") as db:
        owner,busy,cap=db.execute("""SELECT pg_try_advisory_lock(173802, 9125),
             (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()),
             current_setting('max_connections')::int""").fetchone()
        if not owner or busy>cap*.70:
            return {}
        return collect(db,time.time(),cache)


def background(dsn,status,stop):
    cache={}
    while not stop.is_set():
        now=time.time()
        local=datetime.fromtimestamp(now,ET)
        if local.weekday()<5 and 630<=local.hour*100+local.minute<=1600:
            try:
                rows=tick(dsn,cache)
                status.update(checked=iso(time.time()),error=False)
                if rows:
                    status["rows"]=rows
            except Exception:
                status.update(checked=iso(time.time()),error=True)
                cache.clear()
        # No retry loops. Timeouts skip a cycle. Fixed ET five-minute boundaries.
        now=time.time()
        wait=(47-now)%300
        if wait<10:
            wait+=300
        stop.wait(wait)


def launch(dsn):
    if not dsn or os.getenv("QD_SHADOW_DISABLED")=="1":
        return {}
    status={}
    stop=threading.Event()
    thread=threading.Thread(target=background,args=(dsn,status,stop),
                            daemon=True,name="qd-live-shadow-v1")
    thread.start()
    return dict(thread=thread,stop=stop,status=status)

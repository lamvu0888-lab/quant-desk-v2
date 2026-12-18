"""Closed-bar futures research variants; no option-contract logic or broker orders."""
from datetime import datetime, timedelta, timezone
from statistics import mean
from math import isfinite, floor, ceil
import re

VERSION = "futures-paper.1"
SPEC = {"MES": 5., "MNQ": 2.}
TICK = .25
FEE = 1.25  # provisional per-side simulation cost, not a broker quote
RISK = 150.  # modeled risk per independent one-contract research book
DAILY = 300. # simulated daily loss guard, per independent book
STRATEGIES = (
    "EMA 9/21 pullback", "EMA 8/10 continuation", "VWAP reclaim/rejection",
    "VWAP mean reversion", "Breakout retest", "Opening range breakout",
    "Failed breakout reversal", "Range reversal", "Market structure breakout",
    "Liquidity sweep reversal", "Volume expansion breakout",
    "Compression expansion", "Support/resistance bounce", "Multi-timeframe continuation",
    "CVD divergence reversal",
)
BLOCKED = {
    "POC/VAH/VAL/LVN/HVN": "Exact volume-at-price feed required; bar volume is not profile.",
    "Gamma wall / flip / ladder / vanna / charm": "As-of options context and verified futures/cash basis required.",
    "Netflow / dark pool / options flow": "Timestamp-aligned cross-asset data needed; context, not direct futures signal.",
    "Overnight gap / overnight levels / power hour": "Verified prior and overnight futures data not yet archived.",
    "Chart analogues / relative strength / regime selection": "Multi-session and cross-contract archives required.",
    "Original / Early 3m / KLI / AI A-B-C options books": "Futures variants are research hypotheses, not exact rule parity.",
}
def time_of(x):
    if isinstance(x, datetime): t=x
    elif isinstance(x,(int,float)) and not isinstance(x,bool): t=datetime.fromtimestamp(x/1000,timezone.utc)
    elif isinstance(x,str): t=datetime.fromisoformat(x.replace("Z","+00:00"))
    else: raise ValueError("missing timestamp")
    if t.tzinfo is None: raise ValueError("naive timestamp")
    return t.astimezone(timezone.utc)
def num(x):
    if isinstance(x,bool): raise ValueError("boolean")
    n=float(x)
    if not isfinite(n): raise ValueError("nonfinite")
    return n
def aligned(price): return abs(price/TICK-round(price/TICK))<1e-7
def contract_key(root,code):
    m=re.fullmatch(root+r"([HMUZ])(\d{1,2})",str(code).upper().lstrip("/"))
    if not m: raise ValueError("contract identity")
    return m.groups()
def same_contract(root,a,b):
    try:
        x,y=contract_key(root,a),contract_key(root,b)
        return x[0]==y[0] and (x[1]==y[1] if len(x[1])==len(y[1]) else x[1][-1]==y[1][-1])
    except ValueError: return False
def normalize_bars(points,opened,closed,now):
    """Webull timestamps denote completed minute END; require an unambiguous ordered prefix."""
    by={}
    for p in points:
        t=time_of(p["time"])
        if not opened<t<=min(closed,now) or t.second or t.microsecond: continue
        o,h,l,c,v=(num(p[k]) for k in ("open","high","low","close","volume"))
        if l<=0 or not l<=min(o,c)<=max(o,c)<=h or v<0 or not all(aligned(x) for x in (o,h,l,c)):
            raise ValueError("invalid futures bar")
        delta=p.get("delta")
        if delta is not None:
            delta=num(delta)
            if abs(delta)>v: raise ValueError("unreconciled signed volume")
        b=dict(time=t.isoformat(),open=o,high=h,low=l,close=c,volume=v,delta=delta)
        if t in by and b!=by[t]: raise ValueError("conflicting duplicate minute")
        by[t]=b
    return [by[t] for t in sorted(by)]
def contiguous(bars):
    return all(time_of(y["time"])-time_of(x["time"])==timedelta(minutes=1) for x,y in zip(bars,bars[1:]))
def ema(values,n):
    if len(values)<n: return None
    e=mean(values[:n])
    for x in values[n:]: e+=(x-e)*2/(n+1)
    return e
def complete_closes(bars,width):
    # Session anchored, discard incomplete ending buckets.
    return [bars[i-1]["close"] for i in range(width,len(bars)+1,width)]
def evaluate(bars):
    """Only data available at the decision boundary; every named rule independent."""
    if len(bars)<22 or not contiguous(bars): return {}
    last,test,prior=bars[-1],bars[-2],bars[-3]
    hist=bars[-12:-2]; c=last["close"]; vals=[b["close"] for b in bars]
    atr=mean(b["high"]-b["low"] for b in hist)
    if atr<=0: return {}
    f,s=ema(vals,9),ema(vals,21); e8,e10=ema(vals,8),ema(vals,10)
    f5=complete_closes(bars,5); f3=complete_closes(bars,3)
    trend5=(f5[-1]-f5[-3]) if len(f5)>=3 else 0
    trend3=(f3[-1]-f3[-2]) if len(f3)>=2 else 0
    total=sum(b["volume"] for b in bars)
    vwap=(sum((b["high"]+b["low"]+b["close"])/3*b["volume"] for b in bars)/total) if total>0 else None
    volbase=mean(b["volume"] for b in hist)
    surge=last["volume"]>=1.5*volbase if volbase>0 else False
    low,high=min(b["low"] for b in hist),max(b["high"] for b in hist)
    out={}
    for side in (1,-1):
        lo,hi=("low","high") if side==1 else ("high","low")
        ex=min if side==1 else max
        opposite=max if side==1 else min
        edge=low if side==1 else high; far=high if side==1 else low
        local=opposite(b[hi] for b in bars[-6:-1])
        aligned_trend=side*(f-s)>0 and side*trend5>0
        momentum=side*(c-last["open"])>0
        shift=side*(c-test[hi])>0 and side*(last[lo]-test[lo])>=0
        brk=side*(c-local)>0 and momentum
        sweep=side*(test[lo]-edge)<0 and side*(test["close"]-edge)>0 and shift
        def add(name,ref,reason):
            raw=ref-side*max(TICK,atr*.2)
            stop=(floor(raw/TICK) if side==1 else ceil(raw/TICK))*TICK
            risk=side*(c-stop)
            if risk<TICK or stop<=0: return
            target=c+side*ceil(1.8*risk/TICK)*TICK
            score=60+10*bool(aligned_trend)+10*bool(surge)+10*bool(side*trend3>0)+10*bool(momentum)
            out[name]=dict(side=side,entry=c,stop=stop,target=target,score=score,reason=reason,time=last["time"])
        if aligned_trend and side*(test[lo]-f)<=TICK and side*(c-f)>0 and shift:
            add(STRATEGIES[0],test[lo],"5m direction and 1m EMA pullback/shift")
        if side*(e8-e10)>0 and side*trend5>0 and brk:
            add(STRATEGIES[1],ex(test[lo],last[lo]),"Fast EMAs with local continuation")
        if vwap is not None:
            if side*(test["close"]-vwap)<=0<side*(c-vwap) and momentum:
                add(STRATEGIES[2],ex(test[lo],last[lo]),"Session bar-weighted VWAP cross")
            if side*(vwap-c)>atr and side*(test[lo]-edge)<=TICK and shift:
                add(STRATEGIES[3],test[lo],"Range edge reversal toward estimated VWAP")
        if side*(prior["close"]-far)<=0<side*(test["close"]-far) and side*(last[lo]-far)<=TICK and side*(c-far)>0:
            add(STRATEGIES[4],last[lo],"Outside close and held retest")
        opening=opposite(b[hi] for b in bars[:15])
        if len(bars)<=75 and side*(test["close"]-opening)<=0<side*(c-opening) and momentum:
            add(STRATEGIES[5],ex(test[lo],last[lo]),"15-minute opening range break")
        if sweep: add(STRATEGIES[6],test[lo],"Sweep followed by reversal confirmation");add(STRATEGIES[9],test[lo],"Failed local extreme then shift")
        if high-low<=8*atr and side*(test[lo]-edge)<=TICK and shift:
            add(STRATEGIES[7],test[lo],"Bounded range edge reversal")
        if side*(c-far)>0 and side*(test["close"]-far)<=0 and momentum:
            add(STRATEGIES[8],test[lo],"Ten-minute structural break")
        if brk and surge: add(STRATEGIES[10],ex(last[lo],test[lo]),"Breakout with volume expansion")
        width=max(b["high"] for b in bars[-6:-1])-min(b["low"] for b in bars[-6:-1])
        if brk and surge and width<=2.5*atr and last["high"]-last["low"]>=1.5*atr:
            add(STRATEGIES[11],ex(test[lo],last[lo]),"Compressed range and expanding impulse")
        if abs(test[lo]-edge)<=TICK and shift:
            add(STRATEGIES[12],test[lo],"Local support/resistance bounce")
        if aligned_trend and side*trend3>0 and brk:
            add(STRATEGIES[13],ex(test[lo],last[lo]),"Aligned completed 5m/3m/1m")
        if sweep and all(b.get("delta") is not None for b in bars[-12:]):
            pivot=max(i for i,b in enumerate(hist) if b[lo]==edge)
            if side*sum(b["delta"] for b in bars[-12:][pivot+1:-1])>0:
                add(STRATEGIES[14],test[lo],"Reconciled signed-volume divergence")
    return out
def entry(root,sig,price):
    if sig["score"]<60 or not aligned(price): return None
    side=sig["side"]; risk=side*(price-sig["stop"])*SPEC[root]+2*FEE+TICK*SPEC[root]
    if not 0<risk<=RISK or side*(price-sig["entry"])>TICK*4 or side*(sig["target"]-price)<=0: return None
    rr=side*(sig["target"]-price)/(side*(price-sig["stop"])) if side*(price-sig["stop"])>0 else 0
    if rr<1.25: return None
    return dict(**sig,fill=price,qty=1,risk=risk)
def pnl(root,pos,price):
    return round(pos["side"]*(price-pos["fill"])*SPEC[root]-2*FEE,2)
def summarize(trades):
    xs=[x["pnl"] for x in trades];equity=peak=dd=0.
    for x in xs: equity+=x;peak=max(peak,equity);dd=max(dd,peak-equity)
    win=sum(x for x in xs if x>0);loss=-sum(x for x in xs if x<0)
    return dict(trades=len(xs),net=round(sum(xs),2),win_rate=round(100*sum(x>0 for x in xs)/len(xs),1) if xs else None,
                max_drawdown=round(dd,2),profit_factor=round(win/loss,2) if loss else None)
def research_signals(bars,opened,cash_open=None):
    """Reset indicators at the cash open. Never bridge holes or invent a session start."""
    anchor = cash_open if cash_open and time_of(bars[-1]["time"]) > cash_open else opened
    start = len(bars)-1
    while start and time_of(bars[start-1]["time"]) > anchor:
        if time_of(bars[start]["time"])-time_of(bars[start-1]["time"]) != timedelta(minutes=1):
            break
        start -= 1
    window = bars[start:]
    complete = time_of(window[0]["time"]) == anchor+timedelta(minutes=1)
    signals = evaluate(window)
    if not complete:
        # After startup/gaps only local patterns with a complete lookback can qualify.
        local = {"Breakout retest", "Failed breakout reversal", "Range reversal",
                 "Market structure breakout", "Liquidity sweep reversal", "Volume expansion breakout",
                 "Compression expansion", "Support/resistance bounce"}
        signals = {k:v for k,v in signals.items() if k in local}
    return signals, len(window), complete


def replay(root,bars,opened,closed,cash_open=None):
    """Conservative next-bar open + 1 adverse tick; stop-first ambiguous bars. No fills on gaps."""
    trades={s:[] for s in STRATEGIES};positions={};pending={}
    if not bars or time_of(bars[0]["time"])!=opened+timedelta(minutes=1) or not contiguous(bars):
        return {"status":"blocked: incomplete/gapped prefix","metrics":{}}
    cutoff=closed-timedelta(minutes=5)
    day_start=0
    for i,b in enumerate(bars):
        at=time_of(b["time"])
        if cash_open and at==cash_open+timedelta(minutes=1): day_start=i
        for name,sig in pending.items():
            if name not in positions and at<=cutoff and sum(t["pnl"] for t in trades[name])>-DAILY:
                p=entry(root,sig,b["open"]+sig["side"]*TICK)
                if p and p["risk"]<=DAILY+sum(t["pnl"] for t in trades[name]): positions[name]=p
        pending={}
        for name,p in list(positions.items()):
            side=p["side"];hit_stop=b["low"]<=p["stop"] if side==1 else b["high"]>=p["stop"]
            hit_target=b["high"]>=p["target"] if side==1 else b["low"]<=p["target"]
            if hit_stop: price=(min(b["open"],p["stop"]) if side==1 else max(b["open"],p["stop"]))-side*TICK; reason="stop"
            elif hit_target: price=p["target"]-side*TICK;reason="target"
            elif at>=cutoff or at-time_of(p["time"])>=timedelta(minutes=30): price=b["close"]-side*TICK;reason="time"
            else: continue
            trades[name].append(dict(pnl=pnl(root,p,price),reason=reason));del positions[name]
        if at<cutoff-timedelta(minutes=1):
            pending={n:s for n,s in evaluate(bars[day_start:i+1]).items() if n not in positions}
    return dict(status="complete" if time_of(bars[-1]["time"])>=closed else "partial",
                bars=len(bars),open_unresolved=len(positions),metrics={n:summarize(t) for n,t in trades.items()},
                model="Next-bar open + one adverse tick; stop-first ambiguous OHLC; simulated commissions; not measured executions")

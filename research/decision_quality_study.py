"""Offline, read-only study of saved paper trades. No worker imports or routes.

Retrospective estimates are not new fills. Frozen discovery cutoff is 2026-12-23;
future sessions are observational holdouts, not authorization to promote.
"""
from datetime import datetime, timedelta
from math import isfinite
from collections import defaultdict
from zoneinfo import ZoneInfo
from typing import Mapping

ET = ZoneInfo("America/New_York")
DISCOVERY_END = "2026-12-23"
CASH = {"SPX", "SPY", "QQQ"}

def _time(x):
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None

def _num(x):
    try:
        v = float(x)
        return v if isfinite(v) and not isinstance(x, bool) else None
    except (ValueError, TypeError):
        return None

def _positive(x):
    v = _num(x)
    return v is not None and v > 0

def _fresh(quote_at, observed, max_age=30):
    q, o = _time(quote_at), _time(observed)
    return q is not None and o is not None and 0 <= (o-q).total_seconds() <= max_age

def entry_features(plan, cutoff):
    """Decision-time study labels; 0.5R extension is a frozen hypothesis, not a gate."""
    side, entry, stop, target, spot = map(_num, [plan.get(k) for k in ("direction","entry","stop","tp1","price")])
    out = {"label":"unverified","score":_num(plan.get("score"))}
    if not _fresh(plan.get("quote_at"), cutoff):
        return out
    if side not in (-1,1) or not all(_positive(x) for x in (entry,stop,target,spot)):
        return dict(out,label="invalid")
    risk=side*(entry-stop)
    if risk<=0 or side*(spot-stop)<=0 or side*(target-entry)<=0:
        return dict(out,label="invalid")
    ext=side*(spot-entry)/risk
    room=side*(target-spot)/(side*(spot-stop))
    return dict(out,extension_r=ext,room_r=room,
                label="extended" if ext>=.5 or room<=0 else "not_extended")

def prior_move_features(bars,cutoff,side):
    """Five completed minutes vs median prior 10 minute ranges, as-of scan receipts.

    A 3-range impulse is a fixed exploratory label, not a production threshold.
    Older scans may lack receipt/contiguity evidence; do not fill gaps.
    """
    from statistics import median
    at=_time(cutoff)
    if at is None or side not in (-1,1):return {"label":"unverified"}
    by_bar={}
    for b in bars:
        t,o=map(_time,(b.get("bar_at"),b.get("observed_at")))
        if not t or not o or not t<=o<=at:continue
        c,h,l=map(_num,(b.get("close"),b.get("high"),b.get("low")))
        if not all(_positive(x) for x in (c,h,l)) or not l<=c<=h:continue
        if t not in by_bar or o>by_bar[t][0]:by_bar[t]=(o,c,h,l)
    times=sorted(by_bar)[-16:]
    if len(times)!=16 or at-times[-1]>timedelta(seconds=85) or any(b-a!=timedelta(minutes=1) for a,b in zip(times,times[1:])):
        return {"label":"unverified"}
    window=[by_bar[t] for t in times]
    scale=median(h-l for _,_,h,l in window[:10])
    if scale<=0:return {"label":"unverified"}
    move=side*(window[-1][1]-window[-6][1])/scale
    return {"label":"extended_impulse" if move>=3 else "not_extended_impulse",
            "move_to_prior_range":move,"last_completed_bar":times[-1].isoformat()}

def cash_alignment(context,side):
    """Compare recorded labels, never turn missing or neutral into opposition."""
    if not isinstance(context, Mapping) or side not in (-1,1):
        return "missing"
    vals=[_num(v) for k,v in context.items() if k in CASH]
    vals=[v for v in vals if v in (-1,0,1)]
    if not vals:return "missing"
    if side in vals and -side in vals:return "mixed"
    if side in vals:return "aligned"
    if -side in vals:return "opposed"
    return "neutral"

def futures_trial(row):
    """Frozen MNQ research cohort; MES has no established positive cohort yet.

    This uses recorded direction labels, not independent proof of freshness.
    Missing cash labels during RTH are explicitly not a rejected/opposed signal.
    """
    dt=_time(row.get("signal_at"))
    fill=_time(row.get("filled_at"))
    if row.get("symbol")!="MNQ" or dt is None or fill is None or dt>fill:return "unverified"
    # Require actual exchange-calendar bounds for the supplied CME trade date.
    if row.get("cash_session_closed") is True:
        if row.get("cash_session_open") or row.get("cash_session_close"):return "unverified"
        rth=False
    else:
        start,end=map(_time,(row.get("cash_session_open"),row.get("cash_session_close")))
        if not start or not end or not start<end:return "unverified"
        if any(t.astimezone(ET).date().isoformat()!=row.get("session") for t in (start,end)):return "unverified"
        rth=start<=dt<end
    regime, strategy=row.get("regime"),row.get("strategy")
    if regime not in ("Range","Trend","Expansion","Compression"):return "unverified"
    if strategy=="Range reversal":
        native=regime=="Range"
    elif strategy in ("Compression expansion","Market structure breakout","Volume expansion breakout"):
        native=regime=="Expansion" if not rth else regime in ("Trend","Expansion")
    else:
        return "unverified"
    if not native:return "exclude"
    if not rth:return "retain"
    ctx=cash_alignment(row.get("cash_context"),_num(row.get("side")))
    return "retain" if ctx=="aligned" else "exclude" if ctx in ("opposed","mixed") else "unverified"

def _book_valid(q, *, contract, venue, qty, observed, max_age=30, allow_illustrative=False, trade_id=None):
    if not contract or not venue or q.get("contract")!=contract:return False
    if q.get("trade_id") is not None and q["trade_id"]!=trade_id:return False
    if q.get("venue")!=venue:
        if not (allow_illustrative and q.get("venue") is None and trade_id and q.get("trade_id")==trade_id):return False
    if not _positive(qty) or not _positive(q.get("bid")) or not _positive(q.get("ask")):return False
    if _num(q["bid"])>_num(q["ask"]):return False
    if not _positive(q.get("bid_size")) or _num(q["bid_size"])<qty:return False
    if not _fresh(q.get("quote_at"),observed,max_age):return False
    receipt=q.get("received_at")
    if receipt is None:return allow_illustrative
    r,o,t=map(_time,(receipt,observed,q.get("quote_at")))
    return r is not None and t<=r<=o

def exit_trial(row,tape,*,policy="range_trail",allow_illustrative=False):
    """Keep baseline safety exits; only simulate earlier profit protection.

    The decision uses the first qualifying observed retreat after a +20% peak.
    The estimate uses a *later* eligible bid, not the triggering bid or peak.
    Historical tape gaps prevent proving a fill or claiming a stop was missed.
    """
    base={"status":"baseline","pnl":_num(row.get("pnl"))}
    if policy!="range_trail" or row.get("regime")!="Range":return base
    start,end=_time(row.get("filled_at")),_time(row.get("exit_at"))
    entry,qty,mult,fee=map(_num,[row.get(k) for k in ("entry_ask","qty","multiplier","fee_per_side")])
    if not (start and end and start<end and all(_positive(x) for x in (entry,qty,mult)) and fee is not None and fee>=0):
        return {"status":"unverified","pnl":None}
    points=sorted((q for q in tape if _time(q.get("observed"))),key=lambda q:_time(q["observed"]))
    peak=entry
    trigger=None
    illustrative=False
    prev=None
    eligible=0
    for q in points:
        observed=_time(q["observed"])
        if not start<=observed<end or (prev is not None and observed<=prev):continue
        if not _book_valid(q,contract=row.get("contract"),venue=row.get("venue"),qty=qty,observed=observed,allow_illustrative=allow_illustrative,trade_id=row.get("signal_id")):continue
        prev=observed
        eligible+=1
        bid=_num(q["bid"])
        illustrative |= q.get("received_at") is None or q.get("venue") is None
        # Never model holding through a recorded 30% premium safety stop.
        if not trigger and bid<=entry*.7:return base
        if trigger:
            return {"status":"illustrative_only" if illustrative else "observed_quote_estimate",
                    "trigger_at":trigger,"exit_at":q["observed"],
                    "pnl":round(qty*((bid-entry)*mult-2*fee),2)}
        peak=max(peak,bid)
        if peak>=1.2*entry and bid<=max(entry+2*fee/mult,entry+(peak-entry)*.5):
            trigger=q["observed"]
    return {"status":"unverified","pnl":None,"trigger_at":trigger} if trigger or not eligible else base

def rank_timing(rank,q,decision_at):
    """Audit expired reservation books. Never returns a fill or new reservation."""
    out={"status":"invalid_book","executable_fill":False}
    at,queued,expiry=map(_time,(decision_at,rank.get("queued_at"),rank.get("expires_at")))
    qty,limit,spread,age=map(_num,(rank.get("qty"),rank.get("limit_ask"),rank.get("max_spread"),rank.get("max_age_seconds")))
    if not (at and queued and expiry and queued<=at and queued<expiry and _positive(qty) and _positive(limit) and _positive(spread) and _positive(age)):return out
    obs=_time(q.get("observed"))
    if obs is None or not queued<=obs<=at:return out
    if not _book_valid(q,contract=rank.get("contract"),venue=rank.get("venue"),qty=qty,observed=obs,max_age=min(age,30)):return out
    receipt,quote=map(_time,(q.get("received_at"),q.get("quote_at")))
    bid,ask=_num(q.get("bid")),_num(q.get("ask"))
    if receipt is None or not queued<=receipt<=at or quote<queued or not _fresh(q["quote_at"],at,min(age,30)):return out
    if _num(q.get("ask_size")) is None or _num(q.get("ask_size"))<qty or ask>limit or (ask-bid)/((ask+bid)/2)>spread:return out
    late=(at-expiry).total_seconds()*1000
    return dict(out,status="expired_qualified_book" if at>expiry else "within_window_book",
                late_ms=max(0,round(late)),requires_fresh_rank_setup_and_risk=True)

def normalize_option(body):
    """Adapt actual qd_paper_trade CLOSED body; callers must select recorded paper rows."""
    fills=body.get("fills") or []
    pnl=[_num(f.get("pnl")) for f in fills]
    plan=body.get("plan") or {}
    return dict(symbol=body.get("symbol"),session=body.get("session"),book=body.get("track") or "Original",
                strategy=plan.get("setup"),signal_id=body.get("id"),signal_at=plan.get("entry_bar") or body.get("origin"),
                filled_at=body.get("opened"),exit_at=body.get("closed"),
                pnl=round(sum(pnl),2) if pnl and all(p is not None for p in pnl) else None,
                contract=body.get("contract"),venue=body.get("entry_quote_source"),entry_ask=_num(body.get("entry_ask")),
                qty=_num(body.get("qty")),multiplier=_num(body.get("multiplier")),
                fee_per_side=.65,regime=plan.get("regime"),side=_num(plan.get("direction")),
                source="recorded_worker",plan=plan,decision_at=body.get("origin"))

def normalize_futures(symbol,session,payload,*,cash_bounds=None,cash_session_closed=False):
    """Only actual saved trade arrays, never replay. Parity remains a separate book."""
    out=[]
    for book,group in (("baseline",payload.get("trades")),("enhanced",(payload.get("parity") or {}).get("trades"))):
        if not isinstance(group,Mapping):continue
        for strategy,rows in group.items():
            for t in rows:
                out.append(dict(t,symbol=symbol,session=session,book=book,strategy=strategy,
                                signal_at=t.get("time"),cash_context=t.get("cross_market"),source="recorded_worker",
                                cash_session_open=cash_bounds[0] if cash_bounds else None,
                                cash_session_close=cash_bounds[1] if cash_bounds else None,
                                cash_session_closed=cash_session_closed))
    return out

def _key(r):
    return (r.get("symbol"),r.get("session"),r.get("book"),r.get("strategy"),r.get("signal_id"),r.get("filled_at"))

def _closed(rows):
    good={}
    conflicts=set()
    for r in rows:
        if r.get("source")!="recorded_worker" or not all(r.get(k) for k in ("symbol","session","book","signal_id")):continue
        start,end=map(_time,(r.get("filled_at"),r.get("exit_at")))
        if not start or not end or end<start or _num(r.get("pnl")) is None:continue
        key=_key(r)
        if key in good and good[key]!=r: conflicts.add(key)
        else:good.setdefault(key,r)
    return [r for k,r in good.items() if k not in conflicts]

def summarize(rows):
    """Overlapping simulations: preserve booked P/L, also count distinct opportunities."""
    rows=list(rows)
    valid=_closed(rows)
    keys={_key(r) for r in valid}
    ndup=sum(1 for r in rows if _key(r) in keys and r.get("source")=="recorded_worker")-len(valid)
    p=[_num(r["pnl"]) for r in valid]
    opportunities={(r["symbol"],r["session"],r.get("signal_at"),r.get("side")) for r in valid if _time(r.get("signal_at")) and _num(r.get("side")) in (-1,1)}
    days=defaultdict(float)
    for r in valid:days[r["session"]]+=_num(r["pnl"])
    gw,gl=sum(x for x in p if x>0),-sum(x for x in p if x<0)
    return dict(closed_records=len(valid),unique_opportunities=len(opportunities),
                duplicates=max(0,ndup),excluded_records=len(rows)-len(valid)-max(0,ndup),
                sessions=len(days),net_pnl=round(sum(p),2),wins=sum(x>0 for x in p),
                losses=sum(x<0 for x in p),profit_factor=round(gw/gl,4) if gl else None,
                by_session=dict(sorted(days.items())))

def evaluate_trial(rows,*,cutoff=DISCOVERY_END,selector=futures_trial):
    """Compare retained records with the full baseline; no counterfactual fills.

    Frozen discovery/holdout split, no automatic promotion even if thresholds pass.
    Distinct opportunities are still correlated. Require complete forward evidence,
    independent review, chronological verification, and costs beyond this diagnostic.
    """
    rows=_closed(rows)
    if len({(r["symbol"],r["book"]) for r in rows})>1:
        raise ValueError("evaluate one symbol and one book at a time")
    # Do not permit a caller to move the declared discovery boundary backward.
    cutoff=max(cutoff,DISCOVERY_END)
    hold=[r for r in rows if r["session"]>cutoff]
    labels=[(r,selector(r)) for r in hold]
    retained=[r for r,label in labels if label=="retain"]
    full,trial=summarize(hold),summarize(retained)
    unknown=sum(label=="unverified" for _,label in labels)
    days=set(full["by_session"])|set(trial["by_session"])
    deltas={d:trial["by_session"].get(d,0)-full["by_session"].get(d,0) for d in days}
    total_delta=sum(deltas.values())
    robust=bool(deltas) and all(total_delta-v>0 for v in deltas.values())
    sufficient=trial["sessions"]>=10 and trial["unique_opportunities"]>=30
    status="insufficient_prospective_evidence" if not sufficient else "research_review_only"
    return dict(status=status,promotion_authorized=False,cutoff=cutoff,holdout=full,retained=trial,
                unknown=unknown,excluded=sum(label=="exclude" for _,label in labels),
                net_improvement=round(total_delta,2),leave_one_session_out_positive=robust,
                preliminary_positive=bool(sufficient and not unknown and robust and trial["net_pnl"]>0 and total_delta>0))

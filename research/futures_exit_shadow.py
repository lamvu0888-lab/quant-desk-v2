"""Frozen offline MES/MNQ exit hypotheses. No production imports, I/O or hooks.

Inputs are saved independently filled trades and receipt-timestamped evidence.
Outputs are research estimates, not paper orders, fills or executable backtests.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict, Counter
from datetime import datetime, timedelta
from math import isfinite, floor, ceil
import re
from statistics import mean

VERSION = "futures-exit-shadow.1"
DISCOVERY_END = "2026-12-29"
TICK, FEE = .25, 1.25
MULT = {"MES": 5., "MNQ": 2.}
POLICIES = ("trend_structure", "volatility_structure", "range_protect",
            "stagnation", "trend_extension", "regime_reversal")
TREND = ("Trend", "Expansion")
MIN = timedelta(minutes=1)
AGE = timedelta(seconds=5)

def timestamp(x):
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None

def number(x):
    try:
        n = float(x)
        return n if not isinstance(x, bool) and isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None

def tick(n):
    return n is not None and abs(n / TICK - round(n / TICK)) < 1e-7

def net(root, row, price):
    return round((price-row["fill"])*row["side"]*MULT[root]*row["qty"] - 2*FEE*row["qty"], 2)

def valid_trade(root, row, opened, closed):
    if root not in MULT or not isinstance(row, dict): return None
    t, seen, receipt, decided, end, end_dec = map(timestamp, (row.get(k) for k in
        ("filled_at","seen_at","execution_quote_observed_at","paper_decided_at","exit_at","exit_decided_at")))
    # An independently recorded paper fill, not a replay or synthetic prediction.
    if not all((t, seen, receipt, decided, end, end_dec)): return None
    if not opened <= seen < t <= receipt <= decided < end <= end_dec < closed: return None
    if receipt-t > AGE or decided-t > AGE or end_dec-end > AGE: return None
    if row.get("fill_source") != "Schwab" or not re.fullmatch(r"/"+root+r"[HMUZ]\d{2}", str(row.get("contract"))): return None
    if not isinstance(row.get("signal_id"), str) or not row["signal_id"]: return None
    if row.get("exit_reason") not in ("stop","target","time"): return None
    keys = ("side","qty","fill","exit","stop","target","pnl","risk")
    nums = {k:number(row.get(k)) for k in keys}
    if any(v is None for v in nums.values()): return None
    r = dict(row, **nums)
    if r["side"] not in (-1,1) or r["qty"] != 1: return None
    if not all(tick(r[k]) and r[k]>0 for k in ("fill","exit","stop","target")): return None
    side = r["side"]; distance=side*(r["fill"]-r["stop"])
    if distance<=0 or side*(r["target"]-r["fill"])<=0: return None
    risk=distance*MULT[root]+2*FEE+TICK*MULT[root]
    if risk>150 or abs(risk-r["risk"])>0.011 or abs(net(root,r,r["exit"])-r["pnl"])>0.011: return None
    why = ("stop" if side*(r["exit"]-r["stop"])<=0 else "target" if side*(r["exit"]-r["target"])>=0
           else "time" if end_dec>=min(t+30*MIN,closed-5*MIN) else None)
    if why!=r["exit_reason"]: return None
    return dict(r, start=t, decision=decided, end=end, end_decision=end_dec, unit=distance, opened=opened)

def book(q, contract, opened, closed):
    a,o=timestamp(q.get("at")),timestamp(q.get("observed"))
    if q.get("contract")!=contract or q.get("source")!="Schwab" or not a or not o: return None
    if not opened<=a<=o<closed or o-a>AGE: return None
    b,s,bs,ss=(number(q.get(k)) for k in ("bid","ask","bid_size","ask_size"))
    if not all(v is not None for v in (b,s,bs,ss)): return None
    if not (0<b<=s and s-b<=4*TICK and bs>=1 and ss>=1 and tick(b) and tick(s)):return None
    return (o,a,b,s)

def tape(books, contract, opened, closed):
    """Reject ambiguous duplicated exchange timestamps rather than pick a price."""
    by_at={}; conflicts=set()
    for q in books:
        v=book(q,contract,opened,closed)
        if not v:continue
        o,a,b,s=v
        if a in by_at and by_at[a][2:]!=(b,s):conflicts.add(a)
        elif a not in by_at or o<by_at[a][0]:by_at[a]=v
    return sorted(v for a,v in by_at.items() if a not in conflicts)

class EvidenceWindow:
    """Bounded per-contract time index; never enlarge the live worker workload."""
    def __init__(self, values, field):
        self.by_contract=defaultdict(list)
        for v in values:
            t=timestamp(v.get(field))
            if t and v.get("contract"):self.by_contract[v["contract"]].append((t,v))
        self.times={}
        for key,items in self.by_contract.items():
            items.sort(key=lambda item:item[0])
            self.times[key]=[t for t,_ in items]
    def recent(self,contract,now,age):
        ts=self.times.get(contract,[])
        rows=self.by_contract.get(contract,[])
        return [v for _,v in rows[bisect_left(ts,now-age):bisect_right(ts,now)]]

def fresh_context(contexts, row, now):
    """Only individually timestamped, provenance-checked observations, not final snapshots."""
    eligible=[]
    for c in contexts.recent(row["contract"],now,timedelta(seconds=85)):
        if c.get("contract")!=row["contract"] or c.get("source")!="verified_worker_context":continue
        a,o,b=map(timestamp,(c.get("at"),c.get("observed_at"),c.get("bar_at")))
        if not a or not o or not b or not row["opened"]<=b<=a<=o<=now or now-b>timedelta(seconds=85):continue
        if b.second or b.microsecond or c.get("regime") not in (*TREND,"Range","Compression"):continue
        direction=number(c.get("direction"))
        if direction not in (-1,0,1):continue
        eligible.append((o,a,c))
    if not eligible:return None
    latest=max((o,a) for o,a,_ in eligible)
    winners=[c for o,a,c in eligible if (o,a)==latest]
    return winners[0] if all(c==winners[0] for c in winners) else None

def completed_bars(bars,row,now,count):
    """Require each bar's *own* receipt, contiguous minute ends and exact contract."""
    pool={}; conflicting=set()
    for b in bars.recent(row["contract"],now,12*MIN):
        if b.get("contract")!=row["contract"] or b.get("source") not in ("Schwab","Webull"):continue
        t,o=timestamp(b.get("bar_at")),timestamp(b.get("observed_at"))
        h,l,c,p=(number(b.get(k)) for k in ("high","low","close","open"))
        if not t or not o or not row["opened"]<=t<=o<=now or t.second or t.microsecond:continue
        if not all(v is not None and v>0 for v in (h,l,c,p)) or not l<=min(c,p)<=max(c,p)<=h:continue
        values=(h,l,c,p)
        if t in pool and pool[t]!=values:conflicting.add(t)
        else:pool[t]=values
    times=sorted(pool)[-count:]
    if len(times)!=count or now-times[-1]>timedelta(seconds=85) or conflicting.intersection(times):return None
    if any(b-a!=MIN for a,b in zip(times,times[1:])):return None
    return [pool[t] for t in times]

def _out(status, reason, **kw):
    return dict(status=status,reason=reason,**kw)

def _sample(root,r,policy,ticks,point,reason,trigger):
    o,a,b,s=point; px=b if r["side"]==1 else s
    times=[r["decision"]]+[v[0] for v in ticks if r["decision"]<v[0]<=o]
    gap=max(((y-x).total_seconds() for x,y in zip(times,times[1:])),default=0)
    estimate=net(root,r,px)
    adverse=net(root,r,px-r["side"]*TICK)
    return _out("sampled_estimate",reason,exit_at=a.isoformat(),observed_at=o.isoformat(),
                trigger_at=trigger.isoformat(),exit_price=px,observed_books=len(times)-1,
                max_receipt_gap_s=round(gap,3),coverage="gapped" if gap>5 else "sampled_5s_or_faster",
                baseline_net=r["pnl"],estimated_net=estimate,delta_net=round(estimate-r["pnl"],2),
                adverse_tick_net=adverse,adverse_tick_delta=round(adverse-r["pnl"],2))

def evaluate(root,row,policy,ticks,bars,contexts,closed):
    """One fixed alternative per actual trade; never open a new trade."""
    if policy not in POLICIES:raise ValueError("unknown frozen policy")
    r=row; side=r["side"]; unit=r["unit"]; start=r["start"]; end=r["end_decision"]
    entry=fresh_context(contexts,r,timestamp(r["seen_at"]))
    if policy in ("trend_structure","volatility_structure","range_protect","trend_extension","regime_reversal"):
        if entry is None:return _out("missing_evidence","entry regime receipt unavailable")
        if policy in ("trend_structure","volatility_structure","trend_extension") and (entry["regime"] not in TREND or entry["direction"]!=side):
            return _out("not_applicable","not an aligned trend/expansion entry")
        if policy=="range_protect" and entry["regime"]!="Range":return _out("not_applicable","not a range entry")
    if policy=="trend_extension":
        if r["exit_reason"]!="time":return _out("not_applicable","incumbent stop/target takes precedence")
        normal=start+30*MIN; cutoff=closed-5*MIN
        if end<normal or end>=cutoff or cutoff<=normal:return _out("not_applicable","session cutoff")
        c=fresh_context(contexts,r,end)
        if c is None:return _out("missing_evidence","fresh regime at original time exit unavailable")
        if c["regime"] not in TREND or c["direction"]!=side or side*(r["exit"]-r["fill"])<.5*unit:
            return _out("not_applicable","trend not confirmed or profit below 0.5R")
        deadline=min(start+60*MIN,cutoff)
        for q in ticks:
            o,a,b,s=q
            if a<=end:continue
            px=b if side==1 else s
            reason=("original_stop" if side*(px-r["stop"])<=0 else "original_target" if side*(px-r["target"])>=0
                    else "extended_time" if o>=deadline else None)
            if reason:return _sample(root,r,policy,ticks,q,reason,end)
        return _out("unresolved","no observed qualifying extension exit")
    peak=0.; trail=r["stop"]; trigger=None; evidence_seen=False; saw=False
    for q in ticks:
        o,a,b,s=q
        if a<=r["decision"]:continue
        if o>=end:break # actual paper exit is authoritative
        saw=True
        px=b if side==1 else s
        if side*(px-r["stop"])<=0 or side*(px-r["target"])>=0:
            return _out("incumbent_precedence","sampled original stop/target before alternative execution")
        if trigger:
            decision,reason=trigger
            if a>decision:return _sample(root,r,policy,ticks,q,reason,decision)
            continue
        gain=side*(px-r["fill"]);peak=max(peak,gain)
        c=fresh_context(contexts,r,o)
        if policy in ("trend_structure","volatility_structure"):
            if side*(px-trail)<=0 and trail!=r["stop"]:
                trigger=(o,"trail_break");continue
            if peak<unit:continue
            n=10 if policy=="volatility_structure" else 2
            w=completed_bars(bars,r,o,n)
            if not w:continue
            evidence_seen=True
            if not c or c["regime"] not in TREND or c["direction"]!=side:continue
            buffer=max(TICK,.2*mean(h-l for h,l,_,_ in w)) if n==10 else TICK
            level=min(v[1] for v in w[-2:])-buffer if side==1 else max(v[0] for v in w[-2:])+buffer
            level=(floor(level/TICK) if side==1 else ceil(level/TICK))*TICK
            # A trail may tighten, never widen, and only becomes effective on a later book.
            if side*(level-px)<0 and side*(level-trail)>0:trail=level
        elif policy=="range_protect":
            if peak<.75*unit:continue
            evidence_seen=True
            if gain<=.5*peak:trigger=(o,"range_giveback")
        elif policy=="stagnation":
            evidence_seen=True
            if o>=start+15*MIN and peak<.5*unit and gain<=.1*unit:trigger=(o,"stagnation_15m")
        elif policy=="regime_reversal":
            if not c:continue
            f=timestamp(c.get("flow_at"))
            if (c.get("flow_quality")!="verified_footprint" or not f or not timedelta(0)<=o-f<=timedelta(seconds=85)
                    or f>timestamp(c["observed_at"]) or c.get("flow_direction") not in (-1,0,1)
                    or type(c.get("structure_break")) is not bool):continue
            evidence_seen=True
            # Direction alone isn't enough; both structure and independently classified flow.
            if (c["direction"]==-side and c.get("structure_break") is True
                    and c.get("flow_direction")==-side and c.get("flow_quality")=="verified_footprint"
                    and timestamp(c.get("flow_at")) and timedelta(0)<=o-timestamp(c["flow_at"])<=timedelta(seconds=85)
                    and timestamp(c["flow_at"])<=timestamp(c["observed_at"])):
                trigger=(o,"confirmed_regime_reversal")
    if trigger:return _out("unresolved","trigger observed; no later qualifying quote before incumbent exit")
    if not saw:return _out("missing_evidence","no post-entry pre-exit book")
    if policy in ("trend_structure","volatility_structure","regime_reversal") and not evidence_seen:
        return _out("missing_evidence","no qualifying individually received bars/context")
    return _out("no_observed_trigger","sampled path only; unobserved trigger not ruled out")

def saved_regime_contexts(payload, opened, closed):
    """Normalize the incumbent immutable selector decision labels only.
    No reconstruction from final bars; no implied footprint or structure evidence.
    """
    contexts=[]
    block=payload.get("parity") or {}
    if (block.get("mode")!="PAPER_ONLY" or block.get("real_trading") is not False
            or block.get("research_only") is not True or block.get("session")!=payload.get("session")):return contexts
    for d in block.get("decisions",[]):
        a=d.get("regime_selector") or {}
        t,b=timestamp(d.get("at")),timestamp(a.get("context_bar"))
        if (a.get("version")!="regime-selector.1" or a.get("native") not in ("prefer","deprioritize")
                or not t or not b or timestamp(a.get("at"))!=t or not opened<=b<=t<closed
                or t-b>timedelta(seconds=85) or b!=timestamp(d.get("bar"))
                or d.get("contract")!=block.get("contract") or not d.get("signal_id")
                or d.get("state") not in ("pending","rejected")
                or a.get("regime") not in (*TREND,"Range","Compression") or a.get("direction") not in (-1,0,1)):continue
        contexts.append(dict(contract=d["contract"],source="verified_worker_context",at=t.isoformat(),
                             observed_at=t.isoformat(),bar_at=b.isoformat(),
                             regime=a["regime"],direction=a["direction"]))
    return contexts

def metrics(values):
    wins=sum(v for v in values if v>0);losses=-sum(v for v in values if v<0)
    return dict(net=round(sum(values),2),expectancy=round(mean(values),2) if values else None,
                profit_factor=round(wins/losses,3) if losses else None,
                wins=sum(v>0 for v in values),losses=sum(v<0 for v in values),
                breakevens=sum(v==0 for v in values))

def report(root, session, opened, closed, payload, books, bars=(), contexts=(), *, as_of):
    """Caller supplies verified repository CMES bounds; session must already be complete.
    A separate saved row is required for each baseline/enhanced book. No replay import.
    """
    opened,closed=timestamp(opened),timestamp(closed)
    if not opened or not closed or not opened<closed or root not in MULT:raise ValueError("invalid market bounds")
    now=timestamp(as_of)
    if not now or now<closed:raise ValueError("session not completed")
    if payload.get("session")!=session or payload.get("mode")!="PAPER_ONLY" or payload.get("real_trading") is not False:
        raise ValueError("not an identified saved paper session")
    books=list(books); bars=EvidenceWindow(bars,"bar_at")
    contexts=EvidenceWindow(list(contexts)+saved_regime_contexts(payload,opened,closed),"observed_at")
    out=[]; invalid=Counter(); unresolved={}; caches={}
    for name, block in (("baseline",payload),("enhanced",payload.get("parity") or {})):
        if name=="enhanced" and (block.get("mode")!="PAPER_ONLY" or block.get("real_trading") is not False
                                  or block.get("research_only") is not True or block.get("session")!=session):
            invalid[name+":missing_or_invalid_book"]+=1;continue
        unresolved[name]={"open":len(block.get("positions",{})),"pending":len(block.get("pending",{}))}
        for strategy,rows in block.get("trades",{}).items():
            unique={};conflicts=set()
            for raw in rows:
                r=valid_trade(root,raw,opened,closed)
                if not r:invalid[name+":invalid_trade"]+=1;continue
                k=(r["signal_id"],r["start"])
                if k in unique:
                    if r!=unique[k]:conflicts.add(k)
                    else:invalid[name+":duplicate_trade"]+=1
                else:unique[k]=r
            for k,r in unique.items():
                if k in conflicts:invalid[name+":conflicting_trade"]+=1;continue
                if r["contract"] not in caches:
                    vals=tape(books,r["contract"],opened,closed)
                    caches[r["contract"]]=(vals,[q[0] for q in vals])
                ticks,stamps=caches[r["contract"]]
                # bounded by the maximum possible trial length, no repeated full-tape scans
                span=ticks[bisect_right(stamps,r["decision"]):bisect_right(stamps,min(closed,r["start"]+61*MIN))]
                entry_ctx=fresh_context(contexts,r,timestamp(r["seen_at"]))
                for p in POLICIES:
                    v=evaluate(root,r,p,span,bars,contexts,closed)
                    out.append(dict(symbol=root,session=session,book=name,strategy=strategy,policy=p,
                                    signal_id=r["signal_id"],signal_at=r.get("time"),filled_at=r["start"].isoformat(),
                                    actual_net=r["pnl"],actual_exit_reason=r["exit_reason"],
                                    entry_regime=entry_ctx["regime"] if entry_ctx else "unverified",**v))
    groups=defaultdict(list)
    for r in out:groups[(r["book"],r["policy"])].append(r)
    summary=[]
    for (book_name,p),rows in sorted(groups.items()):
        paired=[r for r in rows if r["status"]=="sampled_estimate"]
        summary.append(dict(book=book_name,policy=p,closed_rows=len(rows),
                            counts=dict(Counter(r["status"] for r in rows)),paired_rows=len(paired),
                            distinct_signal_times=len({r["signal_at"] for r in paired if r["signal_at"]}),
                            paired_actual_net=round(sum(r["actual_net"] for r in paired),2) if paired else None,
                            paired_estimated_net=round(sum(r["estimated_net"] for r in paired),2) if paired else None,
                            paired_adverse_tick_delta=round(sum(r["adverse_tick_delta"] for r in paired),2) if paired else None,
                            gapped_pairs=sum(r["coverage"]=="gapped" for r in paired),
                            matched_actual=metrics([r["actual_net"] for r in paired]),
                            matched_estimate=metrics([r["estimated_net"] for r in paired]),
                            matched_adverse_tick=metrics([r["adverse_tick_net"] for r in paired])))
    return dict(version=VERSION,session=session,symbol=root,
                cohort="discovery" if session<=DISCOVERY_END else "prospective",
                invalid=dict(invalid),unresolved=unresolved,summary=summary,rows=out,
                warning="Overlapping strategy simulations; all alternatives are sampled estimates, not recorded fills.")

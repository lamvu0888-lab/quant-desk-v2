"""Forward-only futures intelligence comparison; never used by options or baseline rules.

All candidate prices are native futures prices. Missing auxiliary evidence is
explicit, never synthesized. A separate nested ledger cannot enter baseline totals.
"""
from datetime import timedelta
from math import floor, ceil, tanh, isfinite
from statistics import mean, median
from .engine import STRATEGIES, TICK, DAILY, contiguous, time_of, research_signals, SPEC, same_contract
from .sessions import ET

VERSION = "futures-parity.1"
EARLY = "Provisional quote breakout"
NAMES = (*STRATEGIES, EARLY)
TREND = {STRATEGIES[i] for i in (0,1,2,4,5,8,10,11,13)}
REVERSAL = {STRATEGIES[i] for i in (3,6,7,9,12,14)}
CASH = {"MES": ("SPX","SPY"), "MNQ": ("QQQ",)}
MINUTE = timedelta(minutes=1)

def finite(x):
    return type(x) in (float,int) and isfinite(x)

def tail(bars, anchor):
    run=[]
    for b in reversed(bars):
        if time_of(b["time"])<=anchor or (run and time_of(run[-1]["time"])-time_of(b["time"])!=MINUTE): break
        run.append(b)
    return list(reversed(run))

def context(root,bars,opened,cash_open,now,external=None):
    """Frozen completed-bar context using the shared V3 scaling and profile builder."""
    from v3_movement import robust_scale, score
    from profile_context import _profile
    from .evidence import movement
    result=dict(version=VERSION,symbol=root,as_of=now.isoformat(),state="Collecting evidence",
                regime="Unavailable", direction=0, profile=None, cvd=None, order_flow=None,
                cash_session=(external or {}).get("_cash_session"),
                dom_imbalance=None, cross_market={k:v for k,v in (external or {}).items() if not k.startswith("_")}, gamma=None, netflow=None,
                quality={"DOM":"Optional · unavailable","Exact volume-at-price":"Unavailable",
                         "CVD":"Unavailable","Order flow":"Unavailable","Cross-market":"Unavailable"})
    if not bars or not timedelta(0)<=now-time_of(bars[-1]["time"])<=timedelta(seconds=85): return result
    anchor=cash_open if cash_open and time_of(bars[-1]["time"])>cash_open else opened
    run=tail(bars,anchor)
    if len(run)<22: return result
    b=run[-1]; prior=run[-21:-1]; ranges=[x["high"]-x["low"] for x in prior]
    if median(ranges)<=0: return result
    changes=[y["close"]-x["close"] for x,y in zip(run[-22:],run[-21:])]
    scale=robust_scale(changes[:-1],TICK)
    velocity=changes[-1]/scale; acceleration=(changes[-1]-changes[-2])/scale
    prior_high=max(x["high"] for x in run[-6:-1]); prior_low=min(x["low"] for x in run[-6:-1])
    trend=run[-1]["close"]-run[-11]["close"]
    direction=1 if trend>2*median(ranges) else -1 if trend< -2*median(ranges) else 0
    recent=median(ranges[-4:]); base=median(ranges[:-4])
    regime=("Expansion" if base>0 and b["high"]-b["low"]>=1.8*base else
            "Compression" if recent<.7*base else "Trend" if direction else "Range")
    stage=movement(run)
    # Freeze before the two setup bars; only a complete anchor earns a full-session profile.
    # The shared builder returns an explicit minute approximation without exact prints.
    freeze=time_of(run[-2]["time"])-MINUTE
    if time_of(run[0]["time"])==anchor+MINUTE:
        native={time_of(row["time"])-MINUTE:dict(row) for row in run[:-2]}
        profile=_profile(native,{},anchor,freeze,TICK,0.)
        if profile:
            result["profile"]={k:profile[k] for k in ("poc","vah","val","method","minutes","through","nodes","low_volume_nodes")}
            result["quality"]["Volume profile"]="Minute-bar approximation (not traded volume-at-price)"
    else: result["quality"]["Volume profile"]="Partial anchor · unavailable"
    signed=run[-6:]
    if all(finite(x.get("delta")) and abs(x["delta"])<=x["volume"] for x in signed):
        ds=[x["delta"] for x in signed]
        result["cvd"]={"recent_6m_delta":sum(ds),"last_3m_slope":sum(ds[-3:])/3,
                       "acceleration":(sum(ds[-3:])-sum(ds[:3]))/3,"units":"contracts"}
        result["order_flow"]={"signed_volume_pressure":sum(ds)/max(1,sum(map(abs,ds)))}
        result["quality"].update(CVD="Reconciled native bar delta", **{"Order flow":"Signed native volume, not DOM"})
    result.update(state="Observed",bar=b["time"],price=b["close"],regime=regime,direction=direction,
                  movement=stage,velocity=round(velocity,3),acceleration=round(acceleration,3),
                  pressure_score=score(100*abs(tanh(velocity/2))),high=prior_high,low=prior_low,
                  range_points=round(median(ranges),4),complete_anchor=time_of(run[0]["time"])==anchor+MINUTE,
                  hour_et=now.astimezone(ET).strftime("%H:00"))
    sampled=(external or {}).get("_sampled_native")
    if sampled and not result["cvd"]:
        result["sampled_flow"]={k:sampled.get(k) for k in ("contract","time","cvd","velocity","acceleration","imbalance","coverage","samples","classified","observed_volume")}
        result["quality"]["CVD"]="Estimated · sampled signed last trades; incomplete market coverage"
        result["quality"]["Order flow"]="Sampled price/quote classification (not DOM or exact aggressor volume)"
    if result["cross_market"]:
        result["quality"]["Cross-market"]="Timestamped context, not a price/fill source"
        for sym,row in result["cross_market"].items():
            if row.get("gex") is not None: result["gamma"]={ "symbol":sym,"value":row["gex"],"at":row["gamma_at"],"levels":row.get("gamma_levels")}
            if row.get("netflow") is not None: result["netflow"]={"symbol":sym,"value":row["netflow"],"at":row["netflow_at"]}
    return result

def external_context(j,root,day,at,cash,bar):
    """Read only previously committed v3 observations. No new API calls or alerts."""
    from v3_provenance import live_record
    result={"_cash_session": {"open":cash[0].isoformat(),"close":cash[1].isoformat()} if cash else {}}
    peer="MNQ" if root=="MES" else "MES"
    try:
        saved=j.records(peer,"futures_lab_session_v1",scope=day,limit=1)
        if saved:
            other=saved[0]["payload"]; rows=other.get("bars",[])
            if (time_of(saved[0]["origin"])<=at and other.get("mode")=="PAPER_ONLY" and other.get("real_trading") is False
                    and other.get("status","").startswith(("Webull · verified bars","Schwab · verified bars"))
                    and len(rows)>=4 and rows[-1]["time"]==bar and contiguous(rows[-4:])):
                d=rows[-1]["close"]-rows[-4]["close"]
                result[peer]=dict(bar=bar,received=saved[0]["origin"],side=1 if d>0 else -1 if d<0 else 0,source=other["bar_source"],
                                  contract=other.get("contract"),state="Aligned completed micro futures")
    except (KeyError,ValueError,TypeError,AttributeError):pass
    if not cash or not cash[0]<=at<cash[1]:return result
    for symbol in CASH[root]:
        try:
            rows=j.records(symbol,"v3_scan",scope=day,limit=5)
            for row in rows:
                p=row["payload"]; s=p["signal"]; stamp=time_of(s["at"]); received=time_of(row["origin"])
                if (not live_record(row) or s.get("symbol")!=symbol or s.get("session")!=day
                        or not cash[0]<stamp<=received<=at or at-stamp>timedelta(seconds=90)): continue
                f=s.get("features") or {}; fresh=s.get("freshness") or {}; out={"bar":s["at"],"received":row["origin"],
                    "side":s.get("side") if s.get("side") in (-1,0,1) else None,"source":s["source"],"state":s.get("state")}
                for key,val in (("gex","gamma"),("net_value","netflow")):
                    t=fresh.get(val)
                    if t and finite(f.get(key)) and timedelta(0)<=at-time_of(t)<=timedelta(seconds=90):
                        if val=="netflow" and at<cash[0]+timedelta(minutes=30): continue
                        out["gex" if key=="gex" else "netflow"]=f[key]
                        out["gamma_at" if key=="gex" else "netflow_at"]=t
                # Gamma is cash context, never translate levels into futures without verified basis.
                if "gex" in out:
                    levels=p.get("gamma_levels")
                    if isinstance(levels,dict):
                        out["gamma_levels"]={k:v for k,v in levels.items() if isinstance(k,str) and finite(v)}
                result[symbol]=out; break
        except (ValueError,TypeError,KeyError,AttributeError): continue
    return result

def plan(ctx):
    if ctx.get("state")!="Observed": return []
    hi,lo=ctx["high"],ctx["low"]
    return [{"Plan":"A · Continuation higher","Trigger":hi,"Invalidation":lo,"Condition":"Closed break/retest with momentum"},
            {"Plan":"B · Continuation lower","Trigger":lo,"Invalidation":hi,"Condition":"Closed break/retest with momentum"},
            {"Plan":"C · Range/reversal","Trigger":None,"Invalidation":None,"Condition":"Wait for verified rejection at a range edge"}]

def blank(day,contract,at):
    return dict(version=VERSION,session=day,mode="PAPER_ONLY",real_trading=False,
                research_only=True,contract=contract,started_at=at.isoformat(),last_bar=None,
                pending={},positions={},trades={n:[] for n in NAMES},evaluations={n:0 for n in NAMES},
                rejections={},decisions=[],context={},early_observations=[])

def variant(name,sig,ctx):
    """One frozen hypothesis: regime + existing momentum, bounded dynamic target.
    Optional flow/profile/cross-market observations never force a missing-data rejection.
    Stops/qty/score/risk budget are identical to baseline.
    """
    if ctx.get("state")!="Observed": return None,"insufficient verified context"
    side=sig["side"]; regime=ctx["regime"]
    if name in TREND and regime=="Trend" and ctx["direction"]==-side:
        return None,"opposing trend"
    if name in REVERSAL and regime=="Expansion" and ctx["velocity"]*side< -1:
        return None,"opposing expansion"
    r=2.2 if name in TREND and regime in ("Trend","Expansion") and ctx["direction"]==side else 1.5 if regime=="Range" else 1.8
    if ctx.get("minutes_left",999)<30:r=min(r,1.5)
    risk=side*(sig["entry"]-sig["stop"])
    if risk<=0:return None,"invalid structural stop"
    # Frozen native range boundaries can cap target distance, not move the stop.
    native=[side*(x-sig["entry"])/risk for x in (ctx["high"],ctx["low"]) if side*(x-sig["entry"])>0]
    if native:r=min(r,min(native))
    target=sig["entry"]+side*floor(r*risk/TICK)*TICK
    if side*(target-sig["entry"])<1.25*risk: return None,"insufficient target room"
    # Exact signed volume is optional. Sampled volume/profile/context are
    # annotations for stratified forward review, not invented confirmations.
    signed=ctx.get("order_flow") or {}
    if name in TREND and signed.get("signed_volume_pressure",0)*side<-.5:return None,"conflicting reconciled signed volume"
    cross=ctx["cross_market"]
    peer="MNQ" if ctx["symbol"]=="MES" else "MES"
    if (name in TREND and cross.get(peer,{}).get("side")==-side
            and any(cross.get(sym,{}).get("side")==-side for sym in CASH[ctx["symbol"]])):
        return None,"aligned opposing cross-market evidence"
    prof=ctx.get("profile") or {}
    obstacles=[x for x in (ctx["high"],ctx["low"],prof.get("poc"),prof.get("vah"),prof.get("val")) if finite(x) and side*(x-sig["entry"])>0]
    room=min((side*(x-sig["entry"])/risk for x in obstacles),default=None)
    return dict(sig,target=target,research_target_r=round(r,3),regime=regime,room_to_level_r=room,
                context_bar=ctx["bar"],context_direction=ctx["direction"],
                context_cvd=ctx.get("cvd") or ctx.get("sampled_flow"),
                cross_market={k:v.get("side") for k,v in ctx["cross_market"].items()},
                profile_method=prof.get("method")),None

def cash_context_audit(root, name, side, ctx, now):
    """Freeze read-only cash evidence for research attribution, never for entry gating."""
    cash = ctx.get("cash_session")
    session = "unknown"
    if isinstance(cash, dict):
        try:
            session = ("open" if time_of(cash["open"]) <= now < time_of(cash["close"])
                       else "closed") if cash.get("open") else "closed"
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            pass
    rows = {}
    cross = ctx.get("cross_market")
    if not isinstance(cross, dict):
        cross = {}
    for symbol in CASH[root]:
        row = cross.get(symbol)
        evidence = {"status": "outside regular session" if session == "closed" else "missing"}
        if session == "open" and isinstance(row, dict):
            try:
                bar, receipt = time_of(row["bar"]), time_of(row["received"])
                if not bar <= receipt <= now:
                    evidence = {"status": "invalid chronology"}
                elif now - bar > timedelta(seconds=90):
                    evidence = {"status": "stale"}
                elif not isinstance(row.get("source"), str) or not row["source"]:
                    evidence = {"status": "unverified source"}
                elif type(row.get("side")) is not int or row["side"] not in (-1, 0, 1):
                    evidence = {"status": "unknown direction"}
                else:
                    evidence = dict(status="verified", side=row["side"], bar=bar.isoformat(),
                                    received=receipt.isoformat(), source=row.get("source"))
                    for field, stamp in (("gex", "gamma_at"), ("netflow", "netflow_at")):
                        if finite(row.get(field)):
                            try:
                                at = time_of(row[stamp])
                                if (at <= receipt and timedelta(0) <= now-at <= timedelta(seconds=90)
                                        and (field != "netflow" or now >= time_of(cash["open"])+timedelta(minutes=30))):
                                    evidence[field] = row[field]
                                    evidence[stamp] = at.isoformat()
                            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                                pass
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                evidence = {"status": "invalid chronology"}
        rows[symbol] = evidence
    directions = [v["side"] for v in rows.values() if v["status"] == "verified"]
    agreement, opposition = side in directions, -side in directions
    cohort = ("mixed" if agreement and opposition else "aligned" if agreement else
              "opposing" if opposition else "neutral" if directions else
              "outside regular session" if session == "closed" else "unverified")
    # These books deliberately retain independent ledgers but currently share
    # the exact same engine sweep detector. Do not count them as independent ideas.
    family = "shared sweep reversal" if name in (STRATEGIES[6], STRATEGIES[9]) else name
    return dict(version="cash-context-audit.1", at=now.isoformat(), session=session,
                regime=ctx.get("regime", "Unavailable"), context_bar=ctx.get("bar"),
                hypothesis_family=family, cohort=cohort, symbols=rows)


SELECTOR_VERSION = "regime-selector.1"
# Frozen hypotheses, not an optimized strategy table. Only classify candidates
# already produced by the ordinary research detector; never authorize a trade.
SELECTOR_PREFERRED = {
    "Trend": {STRATEGIES[i] for i in (0,1,2,4,5,8,10,13)},
    "Range": REVERSAL | {STRATEGIES[2]},
    "Compression": {STRATEGIES[11]},
    "Expansion": {STRATEGIES[i] for i in (1,4,5,8,10,11,13)} | {EARLY},
}
SELECTOR_CLASSES = ("prefer", "deprioritize", "unverified")


def regime_selection(root, name, side, ctx, now, evidence):
    """Prospective labels for two frozen shadow hypotheses, never an entry gate."""
    regime = ctx.get("regime")
    direction = ctx.get("direction")
    cohort = evidence["cohort"]
    native, reason = "unverified", "regime evidence unavailable"
    try:
        valid = (ctx.get("state") == "Observed" and ctx.get("symbol") == root
                 and type(side) is int and side in (-1,1)
                 and type(direction) is int and direction in (-1,0,1)
                 and isinstance(regime,str) and regime in SELECTOR_PREFERRED
                 and name in NAMES
                 and timedelta(0) <= now-time_of(ctx["bar"]) <= timedelta(seconds=85))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        valid = False
    if valid:
        if name not in SELECTOR_PREFERRED[regime]:
            native, reason = "deprioritize", "strategy not preferred in regime"
        elif regime in ("Trend","Expansion") and direction != side:
            native, reason = "deprioritize", "native direction not aligned"
        else:
            native, reason = "prefer", "strategy and regime aligned"
    # Only an explicitly verified opposing cash cohort can change the overlay.
    # Missing, stale, mixed, neutral and out-of-session remain labeled separately.
    opposing = native == "prefer" and cohort == "opposing"
    return dict(version=SELECTOR_VERSION, native=native,
                with_cash="deprioritize" if opposing else native,
                native_reason=reason,
                cash_reason="verified opposing cash direction" if opposing else "native label unchanged",
                cash_cohort=cohort, regime=regime, direction=direction,
                context_bar=ctx.get("bar"), at=now.isoformat())


def regime_selector_report(p):
    """Attribute observed shadow exits, not a simulated filtered portfolio.

    A regime label is usable only from the unique initial pending event before
    the fill. Older rows and ambiguous histories remain unverified. Distinct
    signal times are counted within each bucket, not across strategy books.
    """
    if p.get("mode") != "PAPER_ONLY" or p.get("real_trading") is not False or p.get("research_only") is not True:
        raise ValueError("research-only invariant")
    from collections import defaultdict
    variants = ("native","with_cash")
    counts = {v:{k:dict(pending=0,rejected=0) for k in SELECTOR_CLASSES} for v in variants}
    observed = 0
    initial = defaultdict(list)
    for d in p.get("decisions", []):
        if d.get("state") == "pending" and isinstance(d.get("signal_id"),str):
            initial[(d.get("name"),d["signal_id"])].append(d)
        a = d.get("regime_selector") or {}
        state = d.get("state")
        if a.get("version") == SELECTOR_VERSION and state in ("pending","rejected"):
            observed += 1
            for v in variants:
                k = a.get(v)
                counts[v][k if k in SELECTOR_CLASSES else "unverified"][state] += 1
    out = {v:{k:dict(closed=0, wins=0, losses=0, breakevens=0, net_pnl=0.0,
                     distinct_signal_times=0) for k in SELECTOR_CLASSES} for v in variants}
    times = {(v,k):set() for v in variants for k in SELECTOR_CLASSES}
    seen = set()
    duplicates = invalid = 0
    for name, trades in p.get("trades", {}).items():
        for trade in trades:
            try:
                fill, exit_at = time_of(trade["filled_at"]), time_of(trade["exit_at"])
                bar = time_of(trade["time"])
                pnl_value = trade["pnl"]
                if not finite(pnl_value) or not bar <= fill < exit_at:
                    raise ValueError("invalid closed trade")
            except (KeyError,ValueError,TypeError,OverflowError,OSError):
                invalid += 1
                continue
            key = (name,trade.get("signal_id"),fill)
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            matches = initial.get((name,trade.get("signal_id")), [])
            tag = {}
            if len(matches) == 1:
                d = matches[0]
                a = d.get("regime_selector") or {}
                try:
                    if (a.get("version") == SELECTOR_VERSION
                            and time_of(a["at"]) == time_of(d["at"]) == time_of(trade["seen_at"])
                            and bar == time_of(d["bar"]) and time_of(d["at"]) < fill
                            and d.get("side") == trade.get("side")):
                        tag = a
                except (KeyError,ValueError,TypeError,OverflowError,OSError):
                    pass
            for v in variants:
                k = tag.get(v)
                if k not in SELECTOR_CLASSES: k = "unverified"
                bucket=out[v][k]
                bucket["closed"] += 1
                bucket["wins"] += int(pnl_value>0)
                bucket["losses"] += int(pnl_value<0)
                bucket["breakevens"] += int(pnl_value==0)
                bucket["net_pnl"] += pnl_value
                times[v,k].add(bar)
    for v in variants:
        for k,bucket in out[v].items():
            bucket["net_pnl"] = round(bucket["net_pnl"],2)
            bucket["distinct_signal_times"] = len(times[v,k])
            bucket["win_rate"] = round(100*bucket["wins"]/bucket["closed"],2) if bucket["closed"] else None
    out.update(version=SELECTOR_VERSION, overlapping_books=True,
               coverage_partial=bool(p.get("coverage_partial")) or not bool(p.get("first_valid_bar")),
               duplicate_closed_rows=duplicates, invalid_closed_rows=invalid,
               observed_candidates=observed, candidate_labels=counts,
               open=len(p.get("positions",{})), pending=len(p.get("pending",{})))
    return out


def record_research_decision(root, p, name, sig, now, state, reason, ctx):
    from .worker import record_decision
    ident = record_decision(root, p, name, sig, now, state, reason)
    evidence = cash_context_audit(root, name, sig["side"], ctx, now)
    p["decisions"][-1]["cash_context_audit"] = evidence
    p["decisions"][-1]["regime_selector"] = regime_selection(root, name, sig["side"], ctx, now, evidence)
    return ident


def advance(root,p,bars,book,now,opened,closed,cash_open,external):
    from .worker import execute_exits,execute_pending,cancel_pending,reject
    if p.get("research_only") is not True or p["mode"]!="PAPER_ONLY" or p.get("real_trading") is not False:
        raise ValueError("research-only invariant")
    if not opened<=now<closed:
        cancel_pending(root,p,now,"session closed");return
    execute_exits(root,p,book,now,opened,closed)
    execute_pending(root,p,book,now,opened,closed)
    if not bars or p.get("contract") is None: return
    if now>=closed-timedelta(minutes=6): return
    bar=bars[-1]["time"]
    if bar!=p["last_bar"]:
        if p.get("first_valid_bar") and p.get("last_bar") and time_of(bar)-time_of(p["last_bar"])!=MINUTE:
            p["coverage_partial"]=True
        p["last_bar"]=bar
        ctx=context(root,bars,opened,cash_open,now,external)
        if ctx["state"]=="Observed":
            p.setdefault("first_valid_bar",bar)
        elif p.get("first_valid_bar"):
            p["coverage_partial"]=True
        ctx["minutes_left"]=(closed-now).total_seconds()/60
        p["context"]=ctx; p["plan"]=plan(ctx)
        signals,_,_=research_signals(bars,opened,cash_open)
        for name,sig in signals.items():
            p["evaluations"][name]+=1
            proposed,reason=variant(name,sig,ctx)
            if name in p["positions"] or name in p["pending"]: reason="existing position or pending"
            if sum(t["pnl"] for t in p["trades"][name])<=-DAILY: reason="daily loss"
            if reason:
                record_research_decision(root,p,name,sig,now,"rejected",reason,ctx);reject(p,reason);continue
            ident=record_research_decision(root,p,name,proposed,now,"pending",sig["reason"],ctx)
            p["pending"][name]=dict(proposed,seen_at=now.isoformat(),signal_id=ident)
    # Provisional is a distinct quote-breakout experiment, not an invented forming candle.
    # Observe only a real post-close two-sided quote, then require a later quote to fill.
    ctx=p.get("context",{})
    if (ctx.get("state")!="Observed" or not book or not time_of(bar)<time_of(book["at"])<=now
            or now-time_of(book["at"])>timedelta(seconds=5) or not same_contract(root,book["contract"],p["contract"])
            or now-time_of(bar)>=MINUTE or EARLY in p["positions"] or EARLY in p["pending"]
            or any(x["bar"]==bar for x in p["early_observations"][-2:])
            or sum(x["pnl"] for x in p["trades"][EARLY])<=-DAILY):return
    side=1 if book["bid"]>ctx["high"] else -1 if book["ask"]<ctx["low"] else 0
    if not side: return
    px=book["ask"] if side==1 else book["bid"]
    stop=ctx["low"] if side==1 else ctx["high"]
    risk=side*(px-stop)
    if risk<TICK: return
    sig=dict(side=side,entry=px,stop=stop,target=px+side*ceil(1.8*risk/TICK)*TICK,score=60,
             time=bar,reason="Provisional executable quote beyond prior closed range",regime=ctx["regime"])
    p["evaluations"][EARLY]+=1
    ident=record_research_decision(root,p,EARLY,sig,now,"pending",sig["reason"],ctx)
    p["pending"][EARLY]=dict(sig,seen_at=now.isoformat(),signal_id=ident)
    p["early_observations"].append(dict(bar=bar,side=side,at=now.isoformat(),signal_id=ident))

def comparison(s):
    """No aggregation with baseline accounts; forward-paired strategy/session metrics."""
    from .engine import summarize
    p=s.get("parity")
    if not p: return []
    started=time_of(p["started_at"])
    def stats(trades):
        r=summarize(trades);return (r["net"],r["trades"],r["win_rate"],r["max_drawdown"])
    out=[]
    covered=bool(p.get("first_valid_bar")) and not p.get("coverage_partial")
    for n in NAMES:
        a=[x for x in s["trades"].get(n,[]) if x.get("seen_at") and time_of(x["seen_at"])>=started
           and (not p.get("initial_bar") or time_of(x["time"])>time_of(p["initial_bar"]))]
        b=p["trades"][n]; x,y=stats(a),stats(b)
        out.append(dict(Strategy=n,**{"Baseline P/L":x[0] if n!=EARLY and (x[1] or covered) else None,
                   "Enhanced P/L":y[0] if y[1] or covered else None,
                   "Baseline closed":x[1] if n!=EARLY and (x[1] or covered) else None,"Enhanced closed":y[1] if y[1] or covered else None,
                   "Baseline win %":x[2],"Enhanced win %":y[2],"Baseline drawdown":x[3] if n!=EARLY and (x[1] or covered) else None,
                   "Enhanced drawdown":y[3] if y[1] or covered else None,"Research pending":int(n in p["pending"]),"Research open":int(n in p["positions"])}))
    return out


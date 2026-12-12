"""Experimental paper-only key-level strategy. Every reaction uses completed cash bars."""
import sqlite3
from datetime import timedelta

import psycopg
from statistics import median

from decision_engine import MIN_REWARD_R
from early_flow import window
from entry_score import MIN_ENTRY_SCORE
from footprint_policy import DISABLED as FOOTPRINT_DISABLED, footprint_enabled
from instrument_universe import is_security
from market_session import rth_bounds
from structural_risk import buffered
from terminal_data import feed_has_delay, numeric, positive, time_or_none
from v3_provenance import display_plan, simulated_context, simulated_feed

TRACK = "Key Level Intelligence"
MINUTE = timedelta(minutes=1)
OPENING_FALLBACK = "Opening · broker confirmation"


def opening_fallback_window(now, bounds):
    return bool(bounds and bounds[0] <= now < min(bounds[1], bounds[0] + timedelta(minutes=30)))


def _flow_direction(value, side):
    if value is None:
        return "missing"
    if value == 0:
        return "flat"
    return "aligned" if value * side > 0 else "opposing"


WEIGHTS = {"level": 20, "structure": 20, "cvd": 15, "netflow": 15, "dealer": 10,
           "momentum": 10, "volume": 5, "location": 5}
MODES = ("1m", "2x1m", "3x1m", "3m", "5m")


def _bars(candles, closed, opened):
    """A gap, duplicate, ambiguous identity at the boundary or invalid candle ends the usable tail."""
    tail = []
    end = closed
    for raw in reversed(candles[-32:]):
        at = time_or_none(raw.get("time_utc"))
        if at and at >= closed:
            continue
        if at and at >= end:
            return []  # Duplicate or out-of-order completed minutes cannot support a reaction.
        if not at or at < opened or at+MINUTE != end or raw.get("forming") or raw.get("closed") is False:
            break
        prices = [positive(raw.get(k)) for k in ("open", "high", "low", "close")]
        if None in prices:
            break
        op, hi, lo, cl = prices
        if not lo <= min(op, cl) <= max(op, cl) <= hi:
            break
        tail.append(dict(time=at, open=op, high=hi, low=lo, close=cl, volume=numeric(raw.get("volume"))))
        end = at
    return tail[::-1]


def _pattern(tail, zone, side, i):
    """Orient the four cases in the trade direction. At i price must close on the accepted side."""
    bar, prev, older = tail[i], tail[i-1], tail[i-2]
    known = time_or_none(zone.get("as_of"))
    if not known or known > older["time"]:
        return None
    lo, hi = sorted((side * zone["low"], side * zone["high"]))
    close, opening = side * bar["close"], side * bar["open"]
    prior, before = side * prev["close"], side * older["close"]
    extreme = min(side * bar["high"], side * bar["low"])
    if close <= hi or close <= opening or any(side * b["close"] <= hi for b in tail[i+1:]):
        return None
    if before > hi and prior < lo:
        setup = "Failed breakout and liquidity trap"
        anchor = min(extreme, side * prev["low"], side * prev["high"])
    elif before <= hi and prior > hi and lo <= extreme <= hi:
        setup, anchor = "Breakout and retest", min(lo, extreme)
    elif prior <= hi and before <= hi and (prior < lo or before < lo):
        setup, anchor = "Early confirmed breakout", lo
    elif prior > hi and extreme < lo:
        setup, anchor = "Key level rejection", extreme
    elif prior > hi and lo <= extreme <= hi and close > prior:
        setup, anchor = "Key level bounce", min(lo, extreme)
    else:
        return None
    # A later trade through the observed reaction extreme expires the setup.
    if any(min(side*b["high"],side*b["low"]) < anchor for b in tail[i+1:]):
        return None
    return setup, side * anchor


def _flow_values(feed, ctx, close, width, n):
    snap = getattr(feed, "snapshot", None)
    if (not snap or feed.error or feed_has_delay(feed) or simulated_feed(feed)
            or snap.meta.get("interval") != f"{width}m" or snap.meta.get("delayed")
            or snap.meta.get("symbol") not in (None,ctx.ticker)
            or snap.meta.get("expiry") not in (None,ctx.expiry)
            or not 0 <= (ctx.now-snap.received_at).total_seconds() <= max(90,width*60)):
        return [None]*n
    rows = [r for r in feed.rows if r.get("symbol") in (None,ctx.ticker) and
            r.get("expiry") in (None,ctx.expiry) and r.get("interval") in (None,f"{width}m")
            and not r.get("delayed") and not (numeric(r.get("delay_minutes")) or 0)]
    # Source timestamps denote starts. Read the original intervals; never divide an aggregate.
    starts = [close-(n-j)*width*MINUTE for j in range(n)]
    return window([r for r in rows if (t:=time_or_none(r.get("time"))) and
                   t+width*MINUTE<=snap.received_at],"net_premium_usd",starts)


def _confirmations(tail, side, reaction_at, boundary, opened, flow1, flow5, floor):
    close = tail[-1]["time"]+MINUTE
    def evidence(width, n, values):
        if (close-opened) % (width*MINUTE) or close - n*width*MINUTE < reaction_at:
            return None
        bars = tail[-n*width:]
        if len(bars) != n*width or None in values or floor is None:
            return None
        minimum = floor * width/5
        for i in range(n):
            block = bars[i*width:(i+1)*width]
            if (side*values[i] <= 0 or side*values[i] < minimum
                    or side*(block[-1]["close"]-block[0]["open"]) <= 0
                    or side*(block[-1]["close"]-boundary) <= 0):
                return False
        return True
    result = {mode:evidence(1,n,flow1[-n:]) for n,mode in enumerate(MODES[:3],1)}
    three = [sum(flow1)] if None not in flow1 else [None]
    result["3m"] = evidence(3,1,three)
    result["5m"] = evidence(5,1,flow5)
    return result


def _ema(values, period):
    if len(values) < period:
        return None
    ema = sum(values[:period])/period
    for close in values[period:]:
        ema += (close-ema)*2/(period+1)
    return ema


def _return(plan, status, *reasons):
    plan.update(status=status, reasons=list(reasons), missing=list(reasons))
    return plan


def _live_input_issues(ctx, read, original, close, spot, bounds):
    timing = original.get("feed_timing") or {}
    quote_at = time_or_none(original.get("quote_at"))
    issues = list(original.get("cash_issues") or [])
    if quote_at and (ctx.now - quote_at).total_seconds() > 30:
        issues.append("KLI cash quote exceeds 30 seconds.")
    if getattr(ctx, "expiry_waiting", False):
        issues.append("Waiting for the nearest listed expiration.")
    if issues:
        return issues
    bars = read.get("bars")
    if (not bounds or not bounds[0] <= ctx.now < bounds[1] or not is_security(ctx.ticker)
            or ctx.paused or display_plan(original) or simulated_context(ctx,read)
            or original.get("session") != str(ctx.session) or original.get("expiry") != ctx.expiry
            or original.get("symbol") != ctx.ticker or original.get("source") != ctx.price_provider
            or not spot or not quote_at or quote_at > ctx.now
            or not timing.get("quote_ready") or not read.get("bars_ready") or not close or not bars
            or bars.error or not bars.snapshot or feed_has_delay(bars) or bars.snapshot.meta.get("delayed")
            or bars.snapshot.received_at > ctx.now or bars.snapshot.meta.get("symbol") not in (None,ctx.ticker)
            or not 0 <= (ctx.now-close).total_seconds() < 60 or quote_at < close):
        return ["Fresh, same-source regular-session cash quote and completed minute required."]
    return []


def evaluate(ctx, read, original, zones, *, confirmation="adaptive", minute_flow=None, frozen_zones=None):
    use_footprint = footprint_enabled()
    spot = positive((ctx.chart_quote or {}).get("price"))
    atr = positive((read.get("regime") or {}).get("atr"))
    bounds = rth_bounds(ctx.session)
    closed = time_or_none(read.get("minute_close"))
    gamma = numeric(original.get("gex"))
    gamma_at = time_or_none(original.get("gamma_at"))
    if not gamma_at or not 0 <= (ctx.now-gamma_at).total_seconds() <= 420:
        gamma = None
    env = "Unavailable" if gamma is None else "Positive" if gamma>0 else "Negative" if gamma<0 else "Flat"
    zones = [z for z in zones if positive(z.get("price")) and positive(z.get("low")) and
             positive(z.get("high")) and z["low"] <= z["price"] <= z["high"] and
             numeric(z.get("strength")) is not None and 0 <= z["strength"] <= 100
             and time_or_none(z.get("as_of")) and time_or_none(z["as_of"]) <= ctx.now]
    plan = dict(strategy_family="KLI",version="KLI.1",rule_version="KLI.1",dte=getattr(ctx,"dte",None),symbol=ctx.ticker,session=str(ctx.session),
                expiry=ctx.expiry, source=ctx.price_provider, detected=ctx.now.isoformat(),spot=spot,
                zones=zones, zone=None, direction=0, score=0, evidence={}, confirmations={},
                confirmation_mode=confirmation, setup=None, reaction=None, indicators={}, atr=atr,
                stop=None, entry=None, trigger=None, tp1=None, tp2=None, invalidation=None, hold=None,
                structural_risk=None, contract_recommendation={}, cvd="Unavailable", flow={}, flow_label="Unavailable",
                gamma_environment=env,regime=original.get("regime"), blocks=[], data_reasons=[],
                entry_bar=closed.isoformat() if closed else None, quote_at=original.get("quote_at"),
                demo=bool(display_plan(original) or simulated_context(ctx,read)), rank_contracts=True)
    plan.update(footprint_enabled=use_footprint,rule_version="KLI.1" if use_footprint else "KLI.1-no-footprint")
    opening = opening_fallback_window(ctx.now, bounds)
    if opening:
        plan["opening_diagnostics"] = {"version": 1, "stage": "cash_inputs"}
    if not use_footprint:
        plan["cvd"] = FOOTPRINT_DISABLED
    plan["data_reasons"] = _live_input_issues(ctx, read, original, closed, spot, bounds)
    if plan["data_reasons"]:
        return _return(plan,"WAITING FOR KEY LEVEL",*plan["data_reasons"])
    plan["data_quality"] = {"price":"Current regular-session cash quote", "bar":"Completed 1m", "bar_at":closed.isoformat()}
    if opening:
        plan["opening_diagnostics"]["stage"] = "looking_for_reaction"
    if not zones or not atr:
        return _return(plan,"WAITING FOR KEY LEVEL","Verified key levels and a positive ticker ATR required.")
    major = [z for z in zones if z["strength"] >= 45]
    if not major:
        return _return(plan,"WAITING FOR KEY LEVEL","No level meets the experimental minimum strength of 45.")
    closest = min(major,key=lambda z:abs(spot-z["price"]))
    plan["zone"] = closest
    tail = _bars(read.get("candles",[]), closed, bounds[0])
    if len(tail) < 4:
        return _return(plan,"WAITING FOR KEY LEVEL","Waiting for contiguous completed reaction bars.")
    actionable = major if frozen_zones is None else [z for z in frozen_zones if z["strength"]>=45]
    matches = []
    for i in range(max(2,len(tail)-5),len(tail)):
        for zone in actionable:
            for side in (1,-1):
                pattern = _pattern(tail,zone,side,i)
                if pattern:
                    matches.append((i,zone,side,*pattern))
    if not matches:
        near = abs(closest["price"]-spot)/atr
        status = "REACTION DEVELOPING" if closest["low"]<=spot<=closest["high"] else (
            "APPROACHING KEY LEVEL" if near <= .5 else "WAITING FOR KEY LEVEL")
        # Carry already available workspace evidence even before a trigger without fetching a chain.
        sig = original.get("movement_v3") or {}
        if (sig.get("symbol")==ctx.ticker and sig.get("source")==ctx.price_provider and
                sig.get("preview") is False and time_or_none(sig.get("at"))==closed):
            quality = sig.get("quality") or {}
            features = sig.get("features") or {}
            plan["indicators"] = {key:features.get(key) for key in
                                  ("gex","net_pressure","footprint_pressure","relative_volume","acceleration","range_ratio")}
            plan["indicators"].update(cvd_source=quality.get("cvd"),ema=original.get("ema"),vwap=original.get("vwap"))
            plan["data_quality"].update(netflow=quality.get("netflow"),cvd=quality.get("cvd"))
            if not use_footprint:
                plan["indicators"].update(footprint_pressure=None,cvd_source=FOOTPRINT_DISABLED)
                plan["data_quality"]["cvd"] = FOOTPRINT_DISABLED
        return _return(plan,status,"Awaiting a directional reaction at a level established before the pattern.")
    # Prefer a local reaction over an already-extended one, then the freshest and strongest.
    i,zone,side,setup,anchor = max(matches,key=lambda m:(abs(spot-m[1]["price"])<=.8*atr,m[0],m[1]["strength"],-abs(spot-m[1]["price"])))
    boundary = zone["high"] if side==1 else zone["low"]
    breaking = setup in ("Breakout and retest","Early confirmed breakout")
    watch = "BREAKOUT WATCH" if breaking else "LIQUIDITY TRAP WATCH" if "trap" in setup else "REVERSAL WATCH"
    plan.update(zone=zone,direction=side,setup=setup,reaction=setup,trigger=boundary,entry=spot,
                reaction_at=tail[i]["time"].isoformat(),price_context_ready=True,
                entry_minimum=max(60,MIN_ENTRY_SCORE),regime=original.get("regime"))
    if opening:
        plan["opening_diagnostics"]["stage"] = "reaction_matched"
    if minute_flow is None:
        minute_flow = read["flow_1m"] if "flow_1m" in read else ctx.timeline(interval="1m")
    flow1 = _flow_values(minute_flow,ctx,closed,1,3)
    flow5 = _flow_values(read.get("flow"),ctx,closed,5,1)
    floor = positive((original.get("flow") or {}).get("floor"))
    confirm = _confirmations(tail,side,tail[i]["time"],boundary,bounds[0],flow1,flow5,floor)
    sig = original.get("movement_v3") or {}
    if (time_or_none(sig.get("at")) != closed or sig.get("symbol") != ctx.ticker or
            sig.get("source") != ctx.price_provider or sig.get("preview") is not False):
        sig = {}
    f = sig.get("features") or {}
    cvd = numeric(f.get("footprint_pressure")) if time_or_none((sig.get("freshness") or {}).get("cvd")) == closed else None
    cvd_label = (sig.get("quality") or {}).get("cvd","")
    allowed_sources = {"ES footprint proxy","MES footprint proxy"} if ctx.ticker=="SPX" else {f"{ctx.ticker} observed footprint"}
    observed = use_footprint and cvd is not None and cvd_label in allowed_sources
    if not observed:
        cvd = None
    proxy = original.get("cvd_proxy") or {}
    estimated = numeric(proxy.get("delta")) if proxy.get("quality")=="estimated" and time_or_none(proxy.get("close"))==closed else None
    relative = numeric(f.get("relative_volume"))
    if relative is None:
        volumes = [bar["volume"] for bar in tail[-11:-1]]
        if len(volumes)>=3 and None not in volumes and median(volumes)>0 and tail[-1]["volume"] is not None:
            relative = tail[-1]["volume"]/median(volumes)
    momentum = numeric(f.get("acceleration"))
    closes = [bar["close"] for bar in tail]
    if momentum is None:
        momentum = (closes[-1]-2*closes[-2]+closes[-3])/atr
    directional_cvd = observed and cvd*side > 0
    adaptive = "1m" if directional_cvd and (not breaking or relative is not None and relative>=1.25) else "2x1m"
    if original.get("regime")=="Expanding" and not breaking:
        adaptive = "3x1m"
    chosen = adaptive if confirmation=="adaptive" else confirmation
    if chosen not in MODES:
        raise ValueError("Unknown KLI confirmation mode")
    confirm["adaptive"] = confirm[adaptive]
    current_flow = flow5[-1] if chosen=="5m" else sum(flow1) if chosen=="3m" and None not in flow1 else flow1[-1]
    env_favors = gamma is not None and (gamma<0 if breaking else gamma>0)
    vol_change = numeric(f.get("range_ratio"))
    flip = positive((original.get("gamma_levels") or {}).get("flip")) if gamma is not None else None
    ema = {**(original.get("ema") or {}), "1m_8_10":{"ema8":_ema(closes,8),"ema10":_ema(closes,10)}}
    delta_change = numeric(f.get("footprint_change")) if observed else None
    net_change = flow1[-1]-flow1[-2] if None not in flow1[-2:] else None
    # Disagreement in price and signed delta is an observed short-window divergence proxy.
    cvd_divergence = bool(observed and delta_change is not None and delta_change*side>0 and
                          side*(tail[-2]["close"]-tail[-3]["close"])<0)
    plan["data_quality"].update(netflow=("Available" if current_flow is not None else "Unavailable"),
                                cvd=cvd_label if observed else FOOTPRINT_DISABLED if not use_footprint else "Candle estimate" if estimated is not None else "Unavailable")
    plan.update(confirmations=confirm,confirmation_mode=chosen,gex=gamma,
                flow=dict(floor=floor,momentum=net_change,recent_net=current_flow,
                          direction=(int(current_flow>0)-int(current_flow<0)) if current_flow is not None else None),
                flow_label=f"{current_flow:,.0f} signed premium ({'5m' if chosen=='5m' else '3m' if chosen=='3m' else '1m'})" if current_flow is not None else "Unavailable",
                cvd=FOOTPRINT_DISABLED if not use_footprint else f"{cvd_label}: {cvd:+.2f} normalized signed pressure" if observed else
                    f"Estimated candle CVD: {estimated:+,.0f}" if estimated is not None else "Unavailable",
                indicators=dict(netflow_1m=flow1,netflow_5m=flow5[0],netflow_change=net_change,
                                cvd_pressure=cvd,cvd_source=cvd_label if observed else "Estimated OHLCV" if estimated is not None else "Unavailable",
                                cvd_estimated=estimated,cvd_divergence=cvd_divergence,relative_volume=relative,
                                acceleration=momentum,range_ratio=vol_change,gex=gamma,gamma_flip=flip,
                                near_flip=abs(spot-flip)<=.25*atr if flip else None,ema=ema,
                                vwap=original.get("vwap"),cross_market=sig.get("cross_market"),
                                absorption_proxy=f.get("absorption") if observed else None),
                movement_v3=sig, movement=original.get("movement") or {}, feed_timing=original.get("feed_timing") or {})
    policy = buffered(anchor,side,atr,original.get("regime"),bool(momentum is not None and momentum*side>0))
    policy["reason"] = f"{setup}: invalidation beyond the tested zone or swing extreme"
    stop = policy["stop"]
    targets = sorted({z["low"] if side==1 else z["high"] for z in major if
                      z["id"] != zone["id"] and (z["low"]>max(spot,zone["high"]) if side==1 else z["high"]<min(spot,zone["low"]))},reverse=side==-1)
    from target_room_ai import setting, target_price
    review = original.get("target_room_review")
    row = setting(review, setup, kli=True)
    plan["target_room_review"] = review
    min_reward = row["minimum_room_r"] if row else MIN_REWARD_R
    if row:
        plan["target_room_minimum_r"] = min_reward
    risk = side*(spot-stop)
    if row and row["action"] == "wait":
        return _return(plan, "AVOID", "AI target-room review: KLI strategy unsuitable for this regime/hour.")
    if row and risk > 0 and len(targets) >= 2:
        cap = side*(targets[1]-spot)
        targets[:2] = [target_price(spot, side, min(side*(targets[0]-spot), row["tp1_r"]*risk, cap)),
                       target_price(spot, side, min(row["tp2_r"]*risk, cap))]
    reward = side*(targets[0]-spot) if targets else 0
    rr = reward/risk if risk>0 else 0
    # Only the KLI paper path has an opening exception. Check the latest *completed*
    # five-minute flow bin on its own clock, so valid contrary flow cannot be hidden
    # simply because the cash decision happens at a one-minute boundary.
    momentum_ok = momentum is not None and momentum*side>0
    opening_no_flow = opening_broker_confirmed = False
    if opening:
        latest_five_close = bounds[0] + ((closed-bounds[0]) // (5*MINUTE)) * 5*MINUTE
        latest_five = (_flow_values(read.get("flow"),ctx,latest_five_close,5,1)[0]
                       if latest_five_close > bounds[0] else None)
        all_flow_missing = all(value is None for value in (*flow1,latest_five))
        opening_no_flow = (ctx.price_provider in ("Webull","Schwab") and all_flow_missing
                           and not simulated_feed(minute_flow) and not simulated_feed(read.get("flow")))
        opening_holds = (tail[-2]["time"] >= tail[i]["time"] and
                         all(side*(bar["close"]-boundary)>0 for bar in tail[-2:]) and
                         side*(tail[-1]["close"]-tail[-2]["close"])>0)
        # SPX has no cash share volume. Its exact cash candle range can confirm
        # expansion, while ES/MES footprint contributes only observed pressure.
        index_expansion = ctx.ticker == "SPX" and vol_change is not None and vol_change >= 1.25
        opening_pressure = (directional_cvd and side*cvd >= .5) if use_footprint else True
        participation_ok = not breaking or index_expansion or relative is not None and relative>=1.25
        opening_price_confirmed = opening_holds and momentum_ok and participation_ok
        opening_broker_confirmed = opening_no_flow and opening_price_confirmed and opening_pressure
        # These are observations before geometry, score, exact-contract and risk gates.
        # A null confirmation (e.g. missing calibration) differs from signed opposing flow.
        plan["opening_diagnostics"].update(
            stage="confirmation_evaluated", net_1m=flow1, net_5m=latest_five,
            flow_1m=[_flow_direction(value, side) for value in flow1],
            flow_5m=_flow_direction(latest_five, side), flow_floor=floor,
            standard_mode=chosen, standard_confirmed=confirm[chosen],
            all_flow_missing=all_flow_missing, no_flow_exception_available=opening_no_flow,
            two_closes_held=opening_holds, directional_momentum=momentum_ok,
            breakout_participation=participation_ok if breaking else None,
            price_only_confirmed=opening_price_confirmed,
            footprint_confirmed=opening_pressure if use_footprint else None,
            fallback_confirmed=opening_broker_confirmed)
    if opening_no_flow:
        plan["data_quality"]["netflow"]="Unavailable in opening window"
    if opening_broker_confirmed:
        plan.update(confirmation_mode=OPENING_FALLBACK if use_footprint else "Opening · completed price confirmation",
                    opening_fallback=True,rule_version="KLI.1-opening-broker" if use_footprint else "KLI.1-opening-price")
        confirm["opening_broker"] = True
    aligned = current_flow is not None and current_flow*side>0
    same_dealer = any("dealer" in x.lower() or "gex" in x.lower() for x in zone.get("families",[]))
    evidence = dict(level=round(.2*zone["strength"],1), structure=20,
                    cvd=15 if directional_cvd else 0, netflow=15 if aligned and floor and abs(current_flow)>=floor/5 else 0,
                    dealer=5 if env_favors and same_dealer else 10 if env_favors else 0,
                    momentum=(6 if momentum_ok else 0)+(4 if breaking and vol_change is not None and vol_change>1 or not breaking and cvd_divergence else 0),
                    volume=5 if relative is not None and relative>=1 else 0,location=5 if rr>=min_reward else 0)
    plan.update(evidence=evidence,component_scores=evidence,score=round(sum(evidence.values()),1),stop=stop,invalidation=anchor,structural_risk=policy,
                tp1=targets[0] if targets else None,tp2=targets[1] if len(targets)>1 else None,rr=rr,
                hold=min(15 if breaking else 10, int((bounds[1]-ctx.now).total_seconds()//60)))
    invalid = side*(spot-boundary)<=0 or risk<=0 or stop<=0
    extended = side*(spot-boundary)>.8*atr or risk>2.25*atr
    targets_missing = len(targets)<2 or rr<min_reward or side*(targets[1]-targets[0])<=0 or plan["hold"]<1
    if opening:
        # Shadow only. Preserve the existing score, including zero points for
        # missing observations. Never rank a contract or create an intent here.
        directions = [*plan["opening_diagnostics"]["flow_1m"], plan["opening_diagnostics"]["flow_5m"]]
        condition = ("missing" if all_flow_missing else "opposing" if "opposing" in directions else
                     "uncalibrated" if not floor else "partial" if "missing" in directions else
                     "aligned" if all(d == "aligned" for d in directions) else "mixed")
        blocks = [key for key, failed in (
            ("cash_source", ctx.price_provider not in ("Webull", "Schwab")),
            ("trigger_or_stop", invalid), ("extended", extended), ("target_room", targets_missing),
            ("footprint", not opening_pressure), ("score", plan["score"] < plan["entry_minimum"])
        ) if failed]
        plan["opening_diagnostics"].update(
            flow_condition=condition, independent_blocks=blocks, minimum_score=plan["entry_minimum"],
            min_reward_r=min_reward, reward_r=rr,
            shadow_setup_passed=bool(opening_price_confirmed and not blocks and condition != "opposing"))
    if invalid:
        return _return(plan,"AVOID","The current quote has lost the trigger or invalidated the structural stop.")
    if extended:
        return _return(plan,"AVOID","Entry is extended from the level or structural stop.")
    if targets_missing:
        return _return(plan,"AVOID","Two remaining significant targets, sufficient structural reward/risk and an open holding window required.")
    if confirm[chosen] is not True and not opening_broker_confirmed:
        reason = ("Tradytics flow unavailable. Opening exception needs two completed closes holding the level, "
                  + ("aligned observed broker footprint and directional momentum." if use_footprint else "directional momentum and breakout participation.")
                  if opening_no_flow else
                  f"Waiting for {chosen} synchronized completed directional price and options premium confirmation.")
        return _return(plan,watch,reason)
    if observed and side*cvd < 0:
        return _return(plan,watch,"Observed directional footprint opposes the reaction.")
    if breaking and not (relative is not None and relative>=1 or vol_change is not None and vol_change>1 or
                         net_change is not None and side*net_change>0):
        return _return(plan,watch,"Breakout needs participation through relative volume, volatility expansion or increasing net premium.")
    if not breaking and not (directional_cvd or momentum_ok or net_change is not None and side*net_change>0):
        return _return(plan,watch,"Reversal needs a directional shift in pressure or momentum.")
    if plan["score"] < plan["entry_minimum"]:
        return _return(plan,"GET READY",f"Evidence score below {plan['entry_minimum']}/100.")
    from paper_engine import MAX_DEBIT
    from decision_flow import finalize_contract
    plan.update(status="ENTER LONG" if side==1 else "ENTER SHORT",confirmed=True,missing=[],
                underlying_cost_bps=1.0, premium_review_required=original.get("premium_review_required",False))
    ranked = finalize_contract(ctx,plan,read,track=TRACK)
    rec = ranked.get("contract_recommendation") or {}
    if (not rec.get("selected") or rec.get("status")!="qualified" or rec.get("simulated") is not False or
            rec.get("daily_capacity_verified") is not True or (not rec.get("strategy_only") and
            (positive(rec["selected"].get("cost")) or float("inf"))>MAX_DEBIT)):
        return _return(ranked,"GET READY",rec.get("reason") or "Waiting for a qualified executable option and verified risk capacity.")
    ranked["reasons"] = []
    return ranked


def _source_types(zone):
    # Amounts and provider timestamps change with every refresh of the same dealer series.
    types = set()
    for item in zone["sources"]:
        label, _, provider = item.partition(" · ")
        types.add((label.split(" (")[0],provider.split(" at ")[0]))
    return types


def _frozen(ctx, read, current):
    """Use only a zone map captured before every tested pattern, on this exact feed and scope."""
    close = time_or_none(read.get("minute_close"))
    if not close or not current:
        return []
    cutoff = close-7*MINUTE
    journal = getattr(ctx,"journal",None)
    if journal:
        try:
            rows = journal.records(ctx.ticker,"kli_scan",scope=str(ctx.session),limit=40)
        except (sqlite3.Error, psycopg.Error, OSError):
            rows = []
        for row in rows:
            at = time_or_none(row.get("origin"))
            payload = row["payload"]
            if (at and cutoff-7*MINUTE<=at<=cutoff and payload.get("source")==ctx.price_provider
                    and payload.get("scope")==ctx.scope and payload.get("symbol")==ctx.ticker
                    and "frozen_zones" in payload):
                # Recheck membership in the present book; a vanished dealer wall cannot authorize entry.
                return [z for z in payload["frozen_zones"] if z.get("low") and z.get("high") and
                        any(_source_types(c).intersection(_source_types(z)) and
                            c["low"]<=z["price"]<=c["high"] for c in current)]
    # Historical OHLCV reconstruction is possible only at a genuinely observed cutoff.
    previous = next((b for b in reversed(read["candles"]) if time_or_none(b.get("time_utc"))==cutoff-MINUTE
                     and b.get("closed",True) and not b.get("forming")),None)
    if not previous:
        return []
    from kli_levels import discover_levels
    return discover_levels(ctx,read,spot=previous["close"],asof=cutoff,include_external=False)


def _market_context(ctx, read, plan):
    """Timestamped, explanatory context. Correlated dealer inputs earn no additional score."""
    from dealer_hedging import hedge_snapshot, hedge_scenarios
    from decision_flow import usable_exposure
    from kli_levels import _receipt
    dealer = {}
    for greek in ("gamma", "delta", "vanna", "charm"):
        feed = read.get("gamma_feed") if greek == "gamma" else ctx.exposure(greek)
        if _receipt(feed,ctx.now):
            dealer[greek] = usable_exposure(ctx,greek,feed)
    snap = hedge_snapshot(dealer,ctx.now)
    result = {"modeled_dealer": None, "market_breadth": None}
    if snap:
        result["modeled_dealer"] = {k:snap[k] for k in ("stamp","delta_shares","gex","charm_shares_per_day",
                                                         "vanna_shares_per_iv_point","levels","model")}
        scenarios = hedge_scenarios(snap,plan["spot"],plan["atr"],5)
        result["modeled_dealer"]["five_minute_scenarios"] = scenarios
    breadth = ctx.get("breadth")
    if _receipt(breadth,ctx.now):
        obj = breadth.obj
        at = time_or_none(obj.get("time") or obj.get("updated_at"))
        up, down = numeric(obj.get("up")), numeric(obj.get("down"))
        if at and 0 <= (ctx.now-at).total_seconds() <= 120 and up is not None and down is not None and min(up,down)>=0:
            result["market_breadth"] = {"at":at.isoformat(),"advancing":up,"declining":down,"scope":"US equities"}
    return result


def build_kli(ctx, read, original_plan):
    from kli_levels import discover_levels
    spot = positive((ctx.chart_quote or {}).get("price"))
    zones = discover_levels(ctx,read,spot=spot) if spot else []
    plan = evaluate(ctx,read,original_plan,zones,frozen_zones=_frozen(ctx,read,zones))
    if plan["zone"] and not plan["data_reasons"] and plan["status"] != "WAITING FOR KEY LEVEL":
        plan["market_context"] = _market_context(ctx,read,plan)
    return plan

"""Conditional option scenarios on an absolute calendar-time axis."""
from instrument_universe import INDEX_SYMBOLS, OCC, root_matches
from dataclasses import dataclass
from datetime import datetime, timedelta
import re

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr

from market_session import ET, calendar, rth_bounds
from terminal_data import valid_date
from option_payoff import price_option

YEAR = 365.25 * 86400
UNITS = {"premium":"$/share","delta":"Δ per $","gamma":"Δ per underlying $","iv":"%",
         "theta":"$/calendar day","vega":"$/IV point","rho":"$/rate point","vanna":"Δ/IV point",
         "vomma":"$/IV point²","speed":"gamma/$","charm":"Δ/day","color":"gamma/day"}


@dataclass(frozen=True)
class Spec:
    code: str
    strike: float
    right: str
    american: bool
    last_trade: datetime
    expires: datetime
    settlement: str
    multiplier: int = 100


def contract_spec(row, symbol):
    code = str(row.get("contract","")).replace(" ","").upper()
    m = OCC.fullmatch(code)
    day = valid_date(row.get("expiry"))
    if not m or not day or day.strftime("%y%m%d")!=m[2] or row.get("standard") is False:
        raise ValueError("Missing or inconsistent standard contract identity")
    root = m[1]
    strike = int(m[4])/1000
    right = "call" if m[3]=="C" else "put"
    # Older recordings for the original universe omitted the multiplier.
    legacy_standard = root == symbol and symbol in ("SPY", "QQQ") or symbol == "SPX" and root in ("SPX", "SPXW", "SPXO")
    standard_lot = (row.get("standard") is True or legacy_standard) and not row.get("adjusted")
    multiplier = float(row.get("multiplier", 100 if standard_lot else 0) or 0)
    if (not root_matches(root, symbol, row)
            or row.get("symbol") not in (None,symbol) or row.get("strike")!=strike or strike<=0
            or row.get("type")!=right or not 0 < multiplier <= 10000 or not multiplier.is_integer()
            or multiplier != 100 and row.get("standard") is not True):
        raise ValueError("Adjusted or mismatched contract")
    bounds = rth_bounds(day)
    if not bounds:
        raise ValueError("Expiration is not an exchange session")
    opened, closed = bounds
    if root in ("SPX","SPXO"):
        prev = calendar().previous_session(day.isoformat()).date()
        prev_close = rth_bounds(prev)[1]
        last = prev_close + timedelta(hours=1) if prev_close.astimezone(ET).hour==16 else prev_close
        return Spec(code,strike,right,False,last,opened,"AM · opening settlement reference",int(multiplier))
    if root=="SPXW":
        return Spec(code,strike,right,False,closed,closed,"PM · cash settlement",int(multiplier))
    style = (row.get("exercise_style") or "").upper()
    if symbol == "XSP":
        # Cboe XSP specification: standard and weekly series are PM cash-settled.
        settlement = (row.get("settlement_type") or "").upper()
        if (root != "XSP" or not standard_lot or multiplier != 100 or style not in ("", "E", "EUROPEAN")
                or settlement not in ("", "P", "PM")):
            raise ValueError("Unverified or inconsistent XSP contract specifications")
        return Spec(code,strike,right,False,closed,closed,"PM · cash settlement",int(multiplier))
    if symbol in INDEX_SYMBOLS:
        settlement = (row.get("settlement_type") or "").upper()
        if settlement not in ("P","PM") or style not in ("E","EUROPEAN"):
            raise ValueError("This index series needs verified exercise and settlement specifications")
        return Spec(code,strike,right,False,closed,closed,"PM · cash settlement",int(multiplier))
    if style not in ("", "A", "AMERICAN", "E", "EUROPEAN"):
        raise ValueError("Unknown option exercise style")
    last = closed+timedelta(minutes=15) if symbol in {"SPY", "QQQ"} else closed
    return Spec(code,strike,right,style not in ("E","EUROPEAN"),last,closed,
                "Physical · closing-price payoff reference",int(multiplier))


def _price(spec, spot, years, iv, rate, dividend, steps, *, spatial=False):
    s, t, v = np.broadcast_arrays(np.asarray(spot, float), np.asarray(years, float), np.asarray(iv, float))
    if (not all(np.all(np.isfinite(a)) for a in (s, t, v)) or np.any(s <= 0) or np.any(t < 0) or np.any(v <= 0)
            or not np.isfinite([rate, dividend]).all() or not 4 <= steps <= 512):
        raise ValueError("Invalid scenario inputs")
    call = spec.right == "call"
    # Under continuous carry these cases have no early-exercise premium.
    never_exercise_early = (call and dividend <= 0 <= rate) or (not call and rate <= 0 <= dividend)
    if not spec.american or never_exercise_early:
        mark = price_option(s, spec.strike, t, v, spec.right, rate, dividend)
        if not spatial:
            return mark
        safe_t = np.maximum(t, 1e-12)
        sigma = np.maximum(v, .0001)
        vol_time = sigma * np.sqrt(safe_t)
        d1 = (np.log(s / spec.strike) + (rate - dividend + .5 * sigma**2) * safe_t) / vol_time
        discounted = np.exp(-dividend * safe_t)
        delta = discounted * (ndtr(d1) if call else -ndtr(-d1))
        gamma = discounted * np.exp(-.5 * d1**2) / (np.sqrt(2 * np.pi) * s * vol_time)
        return mark, delta, gamma

    # CRR lattice, with a European continuation over the final step to smooth the payoff kink.
    # The exercise decision is retained at every earlier node (binomial Black-Scholes method).
    dt = np.maximum(t, 1e-14) / steps
    log_up = v * np.sqrt(dt)
    up = np.exp(log_up)[..., None]
    prob = np.expm1((rate - dividend) * dt + log_up) / np.expm1(2 * log_up)
    if np.any((prob < 0) | (prob > 1)):
        raise ValueError("CRR grid unstable at this carry and IV")
    discount = np.exp(-rate * dt)[..., None]
    p = prob[..., None]
    sign = 1 if call else -1
    nodes = s[..., None] * np.exp(log_up[..., None] * (2 * np.arange(steps) - (steps - 1)))
    payoff = sign * (nodes - spec.strike)
    last_step = price_option(nodes, spec.strike, dt[..., None], v[..., None], spec.right, rate, dividend)
    values = np.maximum(payoff, last_step)
    for level in range(steps - 2, -1, -1):
        nodes = nodes[..., :-1] * up
        continuation = discount * ((1 - p) * values[..., :-1] + p * values[..., 1:])
        payoff = sign * (nodes - spec.strike)
        values = np.maximum(payoff, continuation)
        if spatial and level == 2:
            # Slopes live between adjacent nodes. Their separation is half the outside-node price span.
            slopes = np.diff(values, axis=-1) / np.diff(nodes, axis=-1)
            gamma = (slopes[..., 1] - slopes[..., 0]) / ((nodes[..., 2] - nodes[..., 0]) / 2)
        elif spatial and level == 1:
            delta = (values[..., 1] - values[..., 0]) / (nodes[..., 1] - nodes[..., 0])
    intrinsic = np.maximum(sign * (s - spec.strike), 0)
    mark = np.where(t > 0, np.maximum(intrinsic, continuation[..., 0]), intrinsic)
    if not spatial:
        return mark
    # In the immediate-exercise region today's value is locally intrinsic. The derivatives at expiry
    # (and especially the strike kink) are masked by greeks() for all chart series.
    exercise_now = (intrinsic > 0) & (intrinsic > continuation[..., 0])
    return mark, np.where(exercise_now, sign, delta), np.where(exercise_now, 0., gamma)


def value(spec, spot, years, iv, rate=.04, dividend=0., steps=72):
    return _price(spec, spot, years, iv, rate, dividend, steps)


def calibrated_iv(spec, spot, now, mid, rate, dividend):
    years=(spec.expires-now).total_seconds()/YEAR
    if years<=0 or mid<=0:
        return None
    try:
        return float(brentq(lambda vol: float(value(spec,spot,years,vol,rate,dividend))-mid,.02,4.,xtol=1e-6))
    except ValueError:
        return None


def greeks(spec,s,t,v,r=.04,q=0.,extended=False):
    s,t,v=np.broadcast_arrays(np.asarray(s,float),np.asarray(t,float),np.asarray(v,float))
    def spatial(spot, time, vol):
        return _price(spec, spot, time, vol, r, q, 72, spatial=True)

    base, delta, gamma = spatial(s, t, v)
    h = np.minimum(np.maximum(s * .0001, s * v * np.sqrt(t / 72)), s * .1)
    dv=np.minimum(.005,v/4)
    dt=np.minimum(t/2,1/(365.25*24))
    vp,vm=value(spec,s,t,v+dv,r,q),value(spec,s,t,v-dv,r,q)
    tomorrow=value(spec,s,t-dt,v,r,q)
    days=np.where(dt>0,dt*365.25,1.)
    result=dict(premium=base,iv=v*100,delta=delta,gamma=gamma,vega=(vp-vm)/(2*dv)*.01,theta=(tomorrow-base)/days)
    if extended:
        _,dp,_=spatial(s,t,v+dv)
        _,dm,_=spatial(s,t,v-dv)
        _,td,tg=spatial(s,t-dt,v)
        _,_,gu=spatial(s+h,t,v)
        _,_,gd=spatial(s-h,t,v)
        result.update(rho=(value(spec,s,t,v,r+.001,q)-value(spec,s,t,v,r-.001,q))*5,
                      vanna=(dp-dm)/(2*dv)*.01,vomma=(vp-2*base+vm)/dv**2*.0001,
                      speed=(gu-gd)/(2*h),charm=(td-delta)/days,color=(tg-gamma)/days)
    return {k:(val if k=="premium" else np.where(t>0,val,np.nan)) for k,val in result.items()}


def timeline(now, expiry, minutes=0, *, arrival=None):
    seconds=(expiry-now).total_seconds()
    if seconds<=0: raise ValueError("Contract payoff reference has passed")
    days=seconds/86400
    step = minutes or next(m for limit,m in [(1,3),(2,10),(4,20),(8,60),(15,180),(31,360),(float("inf"),1440)] if days<=limit)
    if step<=0 or seconds/(60*step)>5000:
        raise ValueError("Select a coarser interval (at most 5,000 points).")
    times=[now+i*timedelta(minutes=step) for i in range(int(seconds//(60*step))+1)]
    return sorted(set(times+[expiry]+([arrival] if arrival and now<arrival<expiry else [])))


def scenario(spec, now, times, spot, target, arrival, iv, target_iv, rate, dividend, custom=None, *, extended=False):
    if arrival<=now or any(x<now or x>spec.expires for x in times):
        raise ValueError("Scenario time outside contract lifetime")
    seconds=np.array([(t-now).total_seconds() for t in times])
    knots=[(0,spot),*(custom or []),((arrival-now).total_seconds(),target)]
    if any(a[0]>=b[0] or a[1]<=0 for a,b in zip(knots,knots[1:])) or target<=0:
        raise ValueError("Custom price knots must increase in time and have positive prices")
    prices=np.interp(seconds,*zip(*knots))
    fraction=np.minimum(seconds/(arrival-now).total_seconds(),1)
    vols=iv+(target_iv-iv)*fraction
    remaining=np.array([(spec.expires-at).total_seconds()/YEAR for at in times])
    return prices,remaining,greeks(spec,prices,remaining,vols,rate,dividend,extended=extended)


def research_rank(rows,spot,target,arrival,now,rate,dividend,budget,cost,symbol):
    """Conditional net P&L at the ask, with a modeled exit concession. No probability or entry authorization."""
    output=[]
    for row in rows:
        try: spec=contract_spec(row,symbol)
        except (ValueError,TypeError): continue
        if not now < arrival <= min(spec.last_trade,spec.expires) or (budget is not None and row["ask"]*spec.multiplier+cost>budget):
            continue
        from iv_decision import iv_value
        iv=iv_value(row.get("iv"))
        if not iv or not .02<=iv<=4: continue
        try:
            mark=float(value(spec,target,(spec.expires-arrival).total_seconds()/YEAR,iv,rate,dividend))
        except ValueError: continue
        concession=(row["ask"]-row["bid"])/2 if arrival<spec.expires else 0
        pnl=(max(0,mark-concession)-row["ask"])*spec.multiplier-2*cost
        output.append(dict(contract=spec.code,strike=spec.strike,expiry=row["expiry"],conditional_pnl=round(pnl,2),fair_value=mark,
                           debit=row["ask"]*spec.multiplier+cost,spread=round(concession*2,4)))
    return sorted(output,key=lambda x:(-x["conditional_pnl"],x["spread"],x["contract"]))


def block_simulation(spec,candles,now,spot,iv,entry,*,minutes=5,rate=.04,dividend=0.,spread=.1,fee=.65,seed=17):
    """Empirical whole intraday blocks preserve the observed return sequence and jumps."""
    from terminal_data import time_or_none
    from collections import deque
    window=deque(maxlen=minutes+1); blocks=[]; previous=None
    for b in candles:
        stamp=time_or_none(b.get("time_utc"))
        if not stamp or stamp+timedelta(minutes=1)>now or not b.get("closed",True) or b.get("forming"):continue
        if previous is not None and stamp-previous!=timedelta(minutes=1):window.clear()
        window.append(b["close"]);previous=stamp
        if len(window)==minutes+1:blocks.append(np.array(window)/window[0])
    end=now+timedelta(minutes=minutes)
    if len(blocks)<100 or end>min(spec.last_trade,spec.expires):return None
    # Blocks overlap. N paths is not the number of independent sessions.
    rng=np.random.default_rng(seed)
    paths=np.array(blocks)[rng.integers(len(blocks),size=min(400,len(blocks)))]*spot
    times=np.array([(spec.expires-now-timedelta(minutes=j)).total_seconds()/YEAR for j in range(minutes+1)])
    marks=value(spec,paths,times,iv,rate,dividend)
    pnl=(np.maximum(0,marks-spread/2)-entry)*spec.multiplier-2*fee
    ends=pnl[:,-1];tail=ends[ends<=np.quantile(ends,.05)]
    return dict(blocks=len(blocks),paths=len(paths),minutes=minutes,mean_net_pnl=float(ends.mean()),
                loss_fraction=float(np.mean(ends<0)),p05=float(np.quantile(ends,.05)),p95=float(np.quantile(ends,.95)),
                tail_mean=float(tail.mean()),average_mae=float(np.minimum(pnl.min(1),0).mean()),
                average_mfe=float(np.maximum(pnl.max(1),0).mean()),assumptions="Empirical overlapping price blocks; constant IV and quoted spread; uncalibrated.")


def skew_scenario(rows, strike, spot, target):
    """Sticky-moneyness interpolation within one expiry/right. Refuse extrapolation."""
    from iv_decision import iv_value
    knots={}
    for row in rows:
        iv=iv_value(row.get("iv"))
        k=row.get("strike")
        if iv and isinstance(k,(int,float)) and k>0:
            knots[k]=iv
    if len(knots)<3 or min(spot,target)<=0:return None
    axis=sorted(knots)
    equivalent_strike=strike*spot/target
    if not axis[0]<=min(strike,equivalent_strike) or max(strike,equivalent_strike)>axis[-1]:return None
    vols=[knots[k] for k in axis]
    return float(np.interp(equivalent_strike,axis,vols)-np.interp(strike,axis,vols))

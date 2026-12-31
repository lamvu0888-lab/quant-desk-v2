"""Bounded, causal research features. None means insufficient evidence."""
from math import exp, log, sqrt, isfinite
import numpy as np
from scipy.optimize import minimize
from v3_challenger import change_probability

STATES = ("Strong bull", "Bull", "Range", "Distribution proxy", "Bear", "Panic", "Recovery")
# Fixed Gaussian emissions on standardized log returns. These are priors,
# not fitted classifications. Recovery is entered primarily from stressed states.
MEAN = np.array([.9, .34, 0., -.12, -.52, -1.5, 1.1])
SD = np.array([.92, .68, .55, 1.35, .9, 2.4, 1.6])
TRANSITION = np.array([
    [90,6,1,2,1,0,0],[5,87,5,2,1,0,0],[1,4,88,4,3,0,0],
    [1,3,6,80,7,3,0],[0,1,3,3,86,4,3],[0,0,0,4,8,78,10],
    [5,7,3,2,4,4,75]], dtype=float)/100


def number(x):
    return type(x) in (int, float) and isfinite(x)


def regime(returns):
    p = np.array([.05, .2, .5, .1, .1, .03, .02])
    r = np.asarray(returns, float)
    if len(r) < 30:
        return {}
    z = []
    for i in range(15, len(r)):
        u = np.clip(r[i]/max(1e-6, np.std(r[max(0,i-60):i])), -10, 10)
        z.append(u)
        p = (p @ TRANSITION) * np.exp(-.5*((u-MEAN)/SD)**2)/SD
        p /= p.sum()
    return dict(state=STATES[p.argmax()], filtered=dict(zip(STATES, p.tolist())),
                change_mass=change_probability(z), next_state=dict(zip(STATES, (p@TRANSITION).tolist())))


def volatility(r, horizon=15):
    """One-minute returns. Direct HAR regressions and asymmetric GARCH challengers."""
    r = np.asarray(r, float)*10000  # basis points
    if len(r) < 60:
        return {}
    rv = r*r
    out = {"Rolling": float(np.sqrt(rv[-30:].mean()*horizon))}
    if len(r) < 120 or rv.mean() < 1e-10:
        return out
    # Every target ends at or before cutoff. Separate jump and continuous components.
    bp = np.r_[0., np.pi/2 * abs(r[1:]*r[:-1])]
    def features(i):
        m = [rv[i-k:i].mean() for k in (5, 15, 60)]
        return [1., *m, max(0., m[1]-bp[i-14:i].mean())]
    ends = range(60, len(r)-horizon+1)
    if len(ends) >= 30:
        x = np.array([features(i) for i in ends])
        y = [rv[i:i+horizon].sum() for i in ends]
        for name, k in (("HAR-RV",4), ("HAR + jump",5)):
            coef = np.linalg.lstsq(x[:,:k], y, rcond=None)[0]
            v = features(len(r))[:k] @ coef
            if v >= 0:
                out[name] = sqrt(v)
    return out


def garch(r, horizon=15):
    from scipy.signal import lfilter
    r = np.asarray(r[-1500:], float)*10000
    if len(r) < 180 or np.std(r) < 1e-5:
        return {}
    scale = np.std(r)
    r = (r-r.mean())/scale
    out = {}
    for model in ("GARCH","GJR","EGARCH"):
        def variance(par):
            a,b,g = par
            if model == "EGARCH":
                v = [1.]
                for x in r:
                    z = x/sqrt(v[-1])
                    v.append(exp(max(-12,min(12,b*log(v[-1])+a*(abs(z)-sqrt(2/np.pi))+g*z))))
                return np.array(v)
            intercept = 1-a-b-g/2
            if intercept < .001:
                return None
            v = lfilter([1.],[1.,-b],intercept+(a+g*(r<0))*r*r,zi=[b])[0]
            return np.r_[1.,v]
        def objective(par):
            v = variance(par)
            if v is None:
                return 1e8
            return float(np.mean(np.log(v[:-1])+r*r/v[:-1]))
        bounds = [(0,.45),(.1,.995),{"EGARCH":(-.45,.45),"GJR":(0,.4),"GARCH":(0,0)}[model]]
        fit = minimize(objective,[.08,.85,0],bounds=bounds,method="L-BFGS-B",options={"maxiter":45})
        v = variance(fit.x)
        if fit.success and v is not None:
            a,b,g = fit.x
            if model == "EGARCH":
                path = [exp(b**j*log(v[-1])) for j in range(horizon)]
            else:
                path = [1+(v[-1]-1)*(a+b+g/2)**j for j in range(horizon)]
            out[model] = scale*sqrt(sum(path))
    return out


def pressure(quotes, end, events=False):
    """Rows [receipt seconds, bid, ask, bid size, ask size, optional aggressor +/-1].
    Only sequenced event data may supply aggressors or subsecond OFI.
    """
    if len(quotes)<2:
        return {}
    q = np.asarray(quotes, float)
    t,b,a,x,y = q[:,:5].T
    if (not np.isfinite(q).all() or t[-1]>end or np.any(np.diff(t)<=0)
            or min(b)<=0 or min(a-b)<0 or min(x)<=0 or min(y)<=0):
        raise ValueError("invalid or out-of-order quotes")
    if end-t[-1]>5:
        return {}
    def leg(price, size):
        d = np.diff(price)
        return (d>=0)*size[1:] - (d<=0)*size[:-1]
    flow = leg(b,x) - leg(-a,y)
    result = dict(imbalance=float((x[-1]-y[-1])/(x[-1]+y[-1])),
                  microprice=float((a[-1]*x[-1]+b[-1]*y[-1])/(x[-1]+y[-1])),
                  source="sequenced events" if events else "sampled book")
    for window in ((.25,1,5,30) if events else (30,60)):
        mask = t[1:]>end-window
        if t[0]>end-window or not mask.any():
            continue
        if not events and max(np.diff(t)[mask])>20:
            continue
        result[f"{'OFI' if events else 'sampled pressure'} {window}s"] = float(flow[mask].sum())
    if events and q.shape[1]==6:
        # Exponential Hawkes filter, fixed decay and branching prior. No events invented.
        side = q[:,5]
        if not np.isin(side,[-1,0,1]).all():
            raise ValueError("unknown aggressor")
        if end-t[0]>=30:
            for direction,name in ((-1,"sell"),(1,"buy")):
                times = t[side==direction]
                base = np.count_nonzero(times<=end-10)/(end-10-t[0])
                result[name+" intensity/s"] = float(.6*base+.8*np.exp(-2*(end-times)).sum())
    return result


def option_tails(chain):
    """Vertical spread estimates of risk-neutral terminal probabilities at quoted strikes."""
    k, call = np.asarray(chain["calls"], float).T
    spot, discount = chain["spot"], chain["discount"]
    if (len(k)<5 or not np.isfinite([k,call]).all() or min(k)<=0 or min(call)<0
            or not 0<discount<=1.2 or not k[0]<spot<k[-1] or min(np.diff(k))<=0):
        raise ValueError("invalid chain")
    cdf = 1+np.diff(call)/np.diff(k)/discount
    if min(cdf)<-1e-7 or max(cdf)>1.0000001 or min(np.diff(cdf)) < -1e-7:
        raise ValueError("nonconvex or invalid call surface")
    mid = (k[1:]+k[:-1])/2
    return {f"{move:+g}%": float(np.interp(strike,mid,np.clip(cdf,0,1)))
            for move in (-20,-10,-5,-2,-1,-.5,0,.5,1,2,5,10,20)
            if mid[0] <= (strike:=spot*(1+move/100)) <= mid[-1]}


def stress_matrix(history):
    """Aligned rows of five stress percentiles, expressed as fractions."""
    x = np.array(history, float)
    if (x.ndim!=2 or x.shape[1]!=5 or len(x)<20 or not np.isfinite(x).all()
            or x.min()<0 or x.max()>1 or x.std(axis=0).min()<1e-9):
        return None
    w = x[-1]/5
    return float(100*sqrt(max(0.,w@np.corrcoef(x.T)@w)))


def context(data):
    """All features are aligned, point-in-time observations supplied by the offline adapter."""
    out = {}
    def ready(*keys):
        return all(number(data.get(k)) for k in keys)
    for name, fields in {
        "Fundamental vulnerability": "low_unemployment cape core_inflation inverted_curve ism private_deficit",
        "Crowding": "concentration turnover relative_valuation factor_correlation",
        "Risk appetite": "cyclicals small_caps credit_appetite equity_appetite fx_appetite",
        "Breadth": "advancers above_vwap up_volume",
        "Credit stress": "high_yield investment_grade excess_premium",
    }.items():
        keys = fields.split()
        if ready(*keys) and all(0<=data[k]<=1 for k in keys):
            out[name] = 100*sum(data[k] for k in keys)/len(keys)
    if ready("actual","consensus","surprise_sd") and data["surprise_sd"]>0:
        out["Release surprise (z)"] = (data["actual"]-data["consensus"])/data["surprise_sd"]
    if ready("implied_var","forecast_var") and min(data["implied_var"],data["forecast_var"])>=0:
        out["Variance premium"] = data["implied_var"]-data["forecast_var"]
    for a,b in (("vix1d","vix9d"),("vix9d","vix"),("vix","vix3m")):
        if ready(a,b) and min(data[a],data[b])>0:
            out[a+"/"+b] = data[a]/data[b]
    if ready("hedge_usd","liquidity_usd") and data["liquidity_usd"]>0 and data.get("matched") is True:
        out["Signed hedge / liquidity"] = data["hedge_usd"]/data["liquidity_usd"]
    if ready("gex_usd_1pct","liquidity_usd","shock_pct") and data.get("matched") is True and data["liquidity_usd"]>0:
        out["Gamma hedge / liquidity scenario"] = -data["gex_usd_1pct"]*data["shock_pct"]/data["liquidity_usd"]
    if "stress_history" in data:
        out["Correlated stress"] = stress_matrix(data["stress_history"])
    if ready("curve_spread","probit_intercept","probit_slope"):
        from scipy.special import ndtr
        out["Recession probit (external coefficients)"] = float(ndtr(data["probit_intercept"]+data["probit_slope"]*data["curve_spread"]))
    return out


def daily(prices):
    p = np.asarray(prices,float)
    if len(p)<201 or not np.isfinite(p).all() or p.min()<=0:
        return {}
    r = np.diff(np.log(p))
    sigma = max(1e-6, np.std(r[-20:])*sqrt(252))
    positions = [np.sign(p[-1]-p[-k:].mean()) for k in (20,50,100,200)]
    return {"CTA trend proxy":float(np.mean(positions)*min(1,.1/sigma)),
            "Annualized volatility":float(sigma), "20d drawdown":float(p[-1]/max(p[-20:])-1),
            "20d momentum":float(p[-1]/p[-21]-1),
            "Momentum reversal watch":bool(min(p[-20:])/max(p[-60:])<.9 and
                 sigma>np.std(r[-200:])*sqrt(252) and r[-1]>0)}


def depth_events(data,cut):
    """Optional incremental exchange events, ordered by contiguous sequence number.
    [time, sequence, level, side (+1 bid, -1 ask), action, size]."""
    events = data.get("depth",[])
    if not events:
        return {}
    flow = np.zeros(5)
    cancel = {1:0.,-1:0.}
    added = {1:0.,-1:0.}
    executed = {1:0.,-1:0.}
    last_t,seq = -1,None
    for t,n,level,side,kind,size in events:
        if (not last_t<=t<=cut or not all(number(v) for v in (t,size)) or size<=0
                or type(n)!=int or (seq is not None and n!=seq+1) or type(level)!=int
                or not 1<=level<=5 or side not in (1,-1) or kind not in ("add","cancel","trade")):
            raise ValueError("incomplete or invalid depth sequence")
        last_t,seq = t,n
        if t<=cut-5:
            continue
        flow[level-1] += side*size*(1 if kind=="add" else -1)
        {"cancel":cancel,"trade":executed,"add":added}[kind][side] += size
    if events[0][0]>cut-5 or cut-last_t>1:
        return {}
    result = {"depth net flow by level 5s":flow.tolist(),"canceled bid minus ask":cancel[1]-cancel[-1]}
    for side,name in ((1,"bid"),(-1,"ask")):
        removed = executed[side]+cancel[side]
        if removed:
            result[name+" replenishment ratio"] = added[side]/removed
    return result


def diagnostic(context,book,recovery):
    """A deterministic explanation with explicit missing factors. No arbitrary vote inflation."""
    clues = []
    gamma = context.get("gex")
    if number(gamma):
        clues.append("Negative modeled gamma can amplify either direction." if gamma<0 else
                     "Nonnegative modeled gamma may dampen movement.")
    if "vix9d/vix" in context and context["vix9d/vix"]>1:
        clues.append("Short-dated implied volatility exceeds 30-day volatility.")
    if number(context.get("Breadth")) and context["Breadth"]<35:
        clues.append("Participation is weak across the supplied breadth measures.")
    if recovery.get("reclaimed_prior_low") and recovery.get("flow_improving"):
        clues.append("Price regained the prior low while signed flow improved.")
    if book.get("imbalance",0)<-.4:
        clues.append("Displayed bid size is small compared with ask size.")
    if number(context.get("Correlated stress")) and context["Correlated stress"]>65:
        clues.append("Multiple supplied stress measures are elevated together.")
    return clues

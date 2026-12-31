"""Longer horizon research is separate from the intraday direction task."""
import numpy as np
from scipy.optimize import minimize
from .evaluate import normalize, logistic


def quantiles(x,y,z):
    """Smoothed pinball loss with a small fixed L2 penalty. All units in bp."""
    from scipy.special import expit
    forecasts = []
    for alpha in (.1,.5,.9):
        def loss(w):
            residual = y-x@w
            cost = (alpha*residual + .2*np.logaddexp(0,-5*residual)).mean()
            gradient = -x.T@(alpha-expit(-5*residual))/len(y)
            return cost+.0001*(w[1:]@w[1:]),gradient+.0002*np.r_[0.,w[1:]]
        res = minimize(loss,np.zeros(x.shape[1]),jac=True,method="L-BFGS-B",options={"maxiter":300})
        if not res.success:
            return None
        forecasts.append(z@res.x)
    return np.sort(np.column_stack(forecasts),axis=1)


def drawdowns(prices):
    """Prices must be consecutive adjusted daily closes, oldest first, through the as-of date."""
    p = np.asarray(prices,float)
    if p.ndim!=1 or len(p)>30000 or not np.isfinite(p).all() or np.any(p<=0):
        raise ValueError("invalid daily history")
    if len(p)<252:
        return []
    r = np.diff(np.log(p))
    result = []
    def features(i):
        return [r[i-20:i].std(),r[i-60:i].std(),p[i]/p[i-20]-1,p[i]/p[i-200]-1,
                p[i]/max(p[i-60:i+1])-1]
    for h,loss in ((20,.05),(60,.1),(252,.2)):
        # Non-overlapping outcome windows going backwards from the cutoff.
        idx = list(range(len(p)-1-h,199,-h))[::-1]
        y = np.array([int(p[i+1:i+h+1].min()<=p[i]*(1-loss)) for i in idx])
        row = dict(sessions=h,loss=loss,windows=len(idx),events=int(y.sum()),
                   frequency=float(y.mean()) if idx else None,status="Insufficient independent windows")
        result.append(row)
        if len(y)<80 or min(sum(y==0),sum(y==1))<12:
            continue
        x,z = normalize(np.array([features(i) for i in idx]),np.array([features(len(p)-1)]))
        row.update(estimate=float(logistic(x,y,z,2)[0,1]),status="Experimental · uncalibrated")
    return result


def anomaly(history):
    """Compare only the final window with prior completed sessions."""
    try:
        from sklearn.ensemble import IsolationForest
    except ImportError:
        return None
    groups = [[r["x"] for r in day if r["h"]==5] for day in history]
    if len(groups)<5 or not groups[-1]:
        return None
    x = sum(groups[-21:-1],[])
    if len(x)<120:
        return None
    model = IsolationForest(n_estimators=48,max_samples=128,n_jobs=1,random_state=17).fit(x)
    return float(-model.decision_function([groups[-1][-1]])[0])

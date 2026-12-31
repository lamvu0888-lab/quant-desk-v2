"""Temporal validation. Never pool different instruments, horizons or overlapping books."""
from collections import defaultdict
from math import sqrt
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax

HORIZONS = (5,15,30,60,"close")


def fit_logit(x, y, classes=3):
    def objective(flat):
        w = flat.reshape(x.shape[1], classes)
        prob = softmax(x@w, axis=1)
        loss = -np.log(np.maximum(1e-15,prob[np.arange(len(y)),y])).sum()
        grad = x.T@(prob-np.eye(classes)[y])
        return loss + .5*np.sum(w[1:]**2), (grad+np.vstack([w[:1]*0,w[1:]])).ravel()
    fit = minimize(objective,np.zeros(x.shape[1]*classes),jac=True,method="L-BFGS-B",
                   options={"maxiter":180})
    if not fit.success:
        raise ValueError("logistic fit failed")
    return fit.x.reshape(-1,classes)


def logistic(x, y, test, classes=3):
    return softmax(test@fit_logit(x,y,classes),axis=1)


def normalize(train, test):
    mean, scale = train.mean(axis=0), train.std(axis=0)
    def f(a):
        return np.column_stack([np.ones(len(a)), np.clip((a-mean)/np.maximum(scale,1e-9),-6,6)])
    return f(train), f(test)


def observations(bars, end):
    """Sample every five minutes. Reject labels crossing gaps or the session close."""
    if len(bars)<31:
        return []
    p = np.array([b["close"] for b in bars])
    r = np.diff(np.log(p))*1e4
    ts = np.array([b["t"] for b in bars])
    rows = []
    for i in range(30,len(p)):
        if ts[i]%300 or ts[i]-ts[i-30]!=1800:
            continue
        window = r[i-30:i]
        vol = max(.1,np.std(window))
        x = [*window[-8:],window[-3:].sum(),window[-15:].sum(),sum(window),
             np.std(window[-5:]),vol,(p[i]/max(p[i-30:i+1])-1)*1e4,
             (end-ts[i])/60, (p[i]/p[i-30:i+1].mean()-1)*1e4]
        for h in HORIZONS:
            n = int((end-ts[i])/60) if h=="close" else h
            if n<1 or ts[i]+60*n>end:
                continue
            rec = dict(t=int(ts[i]),h=h,x=x)
            if i+n<len(p) and ts[i+n]-ts[i]==60*n:
                move = log_return(p[i+n],p[i])
                band = .35*vol*sqrt(n)
                rec.update(y=int(move>band)-int(move< -band)+1,move=move,
                           low=float((min(b["low"] for b in bars[i+1:i+n+1])/p[i]-1)*100),
                           rv=float(np.linalg.norm(r[i:i+n])))
            rows.append(rec)
    return rows


def log_return(last, first):
    return float(np.log(last/first)*1e4)


def challengers(x, y, test, names):
    """Optional dependencies live only in the isolated research environment."""
    for name in names:
        try:
            if name == "lightgbm":
                from lightgbm import LGBMClassifier
                m = LGBMClassifier(n_estimators=40,num_leaves=7,n_jobs=1,verbosity=-1,random_state=17)
            elif name == "xgboost":
                from xgboost import XGBClassifier
                m = XGBClassifier(n_estimators=40,max_depth=3,n_jobs=1,random_state=17)
            elif name in ("transformer","lstm"):
                from .sequence import predict
                yield name,predict(name,x,y,test)
                continue
            else:
                raise ValueError("unknown challenger")
            m.fit(x,y)
            yield name,m.predict_proba(test)
        except ImportError:
            yield name,None


def forecast(sets, extras=()):
    """Past sessions for fit, next block for temperature, last sessions for untouched test."""
    summary = []
    for horizon in HORIZONS:
        groups = [[r for r in s if r["h"]==horizon and "y" in r] for s in sets]
        groups = [s for s in groups if s]
        n = len(groups)
        item = dict(horizon=str(horizon),sessions=n,rows=sum(map(len,groups)),status="Insufficient history")
        summary.append(item)
        if n<12:
            continue
        # Expanding training folds. All observations from one session stay together.
        trials = defaultdict(list)
        actual, ret, tails, risk = [], [], [], []
        skipped = set()
        last_stamp = None
        event_labels = []
        qpred = None
        for start in range(n-3,n):
            train = sum(groups[max(0,start-42):start-2],[])
            cal = groups[start-2]+groups[start-1]
            test = groups[start]
            if len(train)<120 or len(test)<5:
                continue
            y = np.array([r["y"] for r in train])
            if np.bincount(y,minlength=3).min()<10:
                continue
            x, z = normalize(np.array([r["x"] for r in train]),np.array([r["x"] for r in cal+test]))
            cy = np.array([r["y"] for r in cal])
            base = np.tile(np.bincount(y,minlength=3)/len(y),(len(test),1))
            trials["base"].extend(base)
            preds = []
            for name,probs in [("logit",logistic(x,y,z)),*challengers(x,y,z,extras)]:
                if probs is None:
                    skipped.add(name)
                    continue
                logp = np.log(np.maximum(probs,1e-9))
                temp = min((.8,1.,1.5,2.,3.), key=lambda k:
                           -np.log(softmax(logp[:len(cal)]/k,axis=1)[np.arange(len(cal)),cy]).mean())
                pred = softmax(logp[len(cal):]/temp,axis=1)
                trials[name].extend(pred)
                preds.append(pred)
            trials["ensemble"].extend(np.mean(preds,axis=0))
            last_stamp = test[-1]["t"]
            event_labels.extend(int(r["low"]<=-1) for r in test)
            if start==n-1:
                from .tail import quantiles
                qpred = quantiles(x,np.array([r["move"] for r in train]),z[-1:])
            actual.extend(r["y"] for r in test)
            ret.extend(r["move"] for r in test)
            # Conditional quantiles based on training-only volatility terciles.
            cuts = np.quantile([r["x"][12] for r in train],[1/3,2/3])
            strata = np.searchsorted(cuts,[r["x"][12] for r in train])
            stats = {}
            for j in set(strata):
                cohort = [r for r,k in zip(train,strata) if j==k]
                stats[j] = (np.quantile([r["move"] for r in cohort],[.1,.5,.9]),
                            np.mean([r["low"]<=-1 for r in cohort]))
            for row in test:
                bucket = np.searchsorted(cuts,row["x"][12])
                qtile, tail = stats[min(stats,key=lambda j:abs(j-bucket))]
                tails.append(qtile)
                risk.append(tail)
        if not actual:
            continue
        a = np.eye(3)[actual]
        scores = {k:float(np.mean(np.sum((np.asarray(v)-a)**2,axis=1))) for k,v in trials.items() if len(v)==len(a)}
        q = np.array(tails)
        alerts = np.array(risk)>=.1
        hits = np.array(event_labels,dtype=bool)
        precision = float(hits[alerts].mean()) if alerts.any() else None
        recall = float(alerts[hits].mean()) if hits.any() else None
        item.update(status="Historical walk-forward",test_rows=len(a),brier=scores,
                    last_down_range_up=trials["ensemble"][-1].tolist(),
                    last_test_utc=last_stamp,
                    regression_quantiles_bp=qpred[0].tolist() if qpred is not None else None,
                    downside_events=sum(event_labels), downside_brier=float(np.mean((np.array(risk)-event_labels)**2)),
                    precision=precision,recall=recall,false_alarms=int(np.sum(alerts & ~hits)),
                    last_quantiles_bp=q[-1].tolist(), last_low_1pct_frequency=float(risk[-1]),
                    central_coverage=float(np.mean((ret>=q[:,0]) & (ret<=q[:,2]))), unavailable=sorted(skipped))
    return summary


def trade_review(rows):
    """Score each variant independently in its declared unit. No summation of parallel books."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["symbol"], row["variant"], row.get("unit","reported R")].append(row)
    report = []
    for (symbol,name,unit),book in sorted(groups.items()):
        book.sort(key=lambda b:(b["day"],int(b["minute"])))
        clean = [b for b in book if b.get("reason")!="gap" and b.get("R") not in ("",None)]
        days = sorted({b["day"] for b in clean})
        if not clean:
            continue
        values = np.array([float(b["R"]) for b in clean])
        if not np.isfinite(values).all():
            raise ValueError("bad outcome")
        losses = -sum(values[values<0])
        equity = np.r_[0.,np.cumsum(values)]
        item = dict(symbol=symbol,strategy=name,unit=unit,sessions=len(days),n=len(clean),
                    excluded=len(book)-len(clean),mean=float(values.mean()),win=float(np.mean(values>0)),
                    pf=float(sum(values[values>0])/losses) if losses else None,
                    drawdown=float(max(np.maximum.accumulate(equity)-equity)),status="Descriptive only")
        report.append(item)
        if len(days)<12 or len(values)<40:
            continue
        def features(b):
            entry = float(b["entry"])
            risk = abs(entry-float(b["stop"]))
            return [int(b["minute"]),int(b["side"]),risk/entry,abs(float(b["target"])-entry)/risk]
        inputs = np.array([features(b) for b in clean])
        forecasts, outcome, estimates, refs = [],[],[],[]
        for day in days[-4:]:
            past = np.array([b["day"]<day for b in clean])
            test = np.array([b["day"]==day for b in clean])
            y = values[past]
            if min(sum(y>0),sum(y<0))<5:
                continue
            x,z = normalize(inputs[past],inputs[test])
            prob = logistic(x,(y>0).astype(int),z,2)[:,1]
            forecasts.extend(prob)
            refs.extend([np.mean(y>0)]*len(prob))
            estimates.extend(prob*y[y>0].mean()+(1-prob)*y[y<=0].mean())
            outcome.extend(values[test])
        if forecasts:
            obs = np.array(outcome)>0
            item.update(status="Exploratory walk-forward",test_n=len(obs),
                        brier=float(np.mean((np.array(forecasts)-obs)**2)),
                        baseline=float(np.mean((np.array(refs)-obs)**2)),
                        estimated_mean=float(np.mean(estimates)),actual_mean=float(np.mean(outcome)))
    return report

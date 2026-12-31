"""Isolated shadow scoring from a copy of an authorized completed-minute stream.

No sockets, subscriptions, order messages or database access. One JSON object
per line, input and output. Run on a separate machine from the trading workers.
"""
import os
for variable in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS"):
    if __name__=="__main__":
        os.environ[variable]="1"

from datetime import datetime,timezone
import json
import sys
from pathlib import Path
from collections import deque
import numpy as np
from scipy.special import softmax
from market_session import rth_bounds,ET
from hedge_context import exact_contract
from . import SCHEMA,SYMBOLS,LIMIT
from .evaluate import fit_logit,normalize,observations,HORIZONS
from .models import regime,volatility,number
from .archive import epoch
from .report import extras


def freeze(sets,day):
    """Small numeric bundle, fit before the out-of-sample stream. No executable serialization."""
    bundle = {}
    for h in HORIZONS:
        groups = [[r for r in dayset if r["h"]==h and "y" in r] for dayset in sets]
        groups = [g for g in groups if g]
        if len(groups)<12:
            continue
        train = sum(groups[-42:-2],[])
        cal = groups[-2]+groups[-1]
        y = np.array([r["y"] for r in train])
        if len(y)<120 or np.bincount(y,minlength=3).min()<10:
            continue
        raw = np.array([r["x"] for r in train])
        x,z = normalize(raw,np.array([r["x"] for r in cal]))
        weights = fit_logit(x,y)
        cy = [r["y"] for r in cal]
        temperature = min((.8,1.,1.5,2.,3.),key=lambda k:
                          -np.log(softmax(z@weights/k,axis=1)[np.arange(len(cy)),cy]).mean())
        bundle[str(h)] = dict(weights=weights.tolist(),mean=raw.mean(0).tolist(),
                              scale=np.maximum(raw.std(0),1e-9).tolist(),temperature=temperature,
                              through=day)
    return bundle


class Stream:
    def __init__(self, models):
        self.models = models
        self.windows = {}
        self.seen = {}

    def step(self, msg, now):
        sym = msg["symbol"]
        bar = msg["bar"]
        t = epoch(bar["end"])
        seen = epoch(msg["received"])
        if (sym not in SYMBOLS or msg.get("completed") is not True or not msg.get("source")
                or t%60 or not t<=seen<=now<=t+60 or not t>self.seen.get(sym,0)
                or not all(number(bar.get(k)) for k in ("close","low","high"))
                or not 0<bar["low"]<=bar["close"]<=bar["high"]):
            raise ValueError("ineligible minute")
        day = datetime.fromtimestamp(t,ET).date().isoformat()
        o,c = rth_bounds(day)
        if not o.timestamp()<t<=c.timestamp():
            raise ValueError("outside cash session")
        code = msg.get("contract")
        if sym in ("MES","MNQ") and not exact_contract(sym,code):
            raise ValueError("contract required")
        context = extras(dict(inputs=msg.get("inputs",[]),start=o.timestamp()),now)
        key = (day,code,msg["source"])
        prev,buf = self.windows.get(sym,(None,None))
        if prev!=key or t-self.seen.get(sym,0)!=60:
            buf = deque(maxlen=390)
        buf.append(dict(t=t,close=bar["close"],low=bar["low"],high=bar["high"]))
        self.seen[sym] = t
        self.windows[sym] = (key,buf)
        r = np.diff(np.log([b["close"] for b in buf]))
        output = dict(mode="SHADOW",symbol=sym,asof=bar["end"],observed=msg["received"],
                      count=len(buf),context=context,regime=regime(r),volatility=volatility(r),
                      forecasts={},status="Warming up" if len(buf)<31 else "Descriptive only")
        if len(buf)>=31 and t%300==0:
            for row in observations(list(buf)[-31:],c.timestamp()):
                h = str(row["h"])
                model = self.models.get(sym,{}).get(h)
                if not model or model["through"]>=day:
                    continue
                z = (np.array(row["x"])-model["mean"])/model["scale"]
                scores = np.r_[1.,np.clip(z,-6,6)]@model["weights"]
                output["forecasts"][h] = softmax(scores/model["temperature"]).tolist()
            if output["forecasts"]:
                output["status"]="Experimental frozen logit · down/range/up"
        return output


def main():
    from .view import parse
    doc = parse(Path(sys.argv[1]).read_bytes())
    stream = Stream({k:v.get("frozen",{}) for k,v in doc["symbols"].items()})
    while line:=sys.stdin.buffer.readline(LIMIT+1):
        if len(line)>LIMIT:
            raise ValueError("oversized input")
        try:
            row = stream.step(json.loads(line),datetime.now(timezone.utc).timestamp())
            print(json.dumps(row,allow_nan=False,separators=(",",":")),flush=True)
        except (KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError):
            print('{"mode":"SHADOW","status":"Rejected input"}',flush=True)


if __name__=="__main__":
    main()

"""Walk-forward audit of two shipped path models on a common underlying-price target."""
import argparse
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from market_session import ET, rth_bounds
from trade_probability import TRAINING_MINUTES, fitting_sample, simulate_paths

MINUTE = timedelta(minutes=1)


def evaluate(path):
    with path.open() as source:
        candles = [{"time_utc": r["timestamp"], **{k: float(r[k]) for k in ("open","high","low","close")}}
                   for r in csv.DictReader(source)]
    times = [datetime.fromisoformat(row["time_utc"]) for row in candles]
    if any(t.tzinfo is None for t in times) or times != sorted(set(times)):
        raise ValueError("Unique ordered time-zone-aware minute stamps required")
    days = sorted({t.astimezone(ET).date() for t in times})
    observations = []
    ambiguous = 0
    development_labels = []
    for i in range(len(times)-5):
        at = times[i] + MINUTE
        day = at.astimezone(ET).date()
        opened, closed = rth_bounds(day)
        if i+1 < TRAINING_MINUTES or (at-opened) % (5*MINUTE) or at+5*MINUTE > closed:
            continue
        if any(times[i+j] != at+(j-1)*MINUTE for j in range(1,6)):
            continue
        fit = fitting_sample(candles[:i+1], at)
        spot = candles[i]["close"]
        width = spot * fit["local"] * np.sqrt(5)
        upper, lower = spot+width, spot-width
        label = 0
        for bar in candles[i+1:i+6]:
            up, down = bar["high"] >= upper, bar["low"] <= lower
            if up or down:
                label = None if up and down else int(up)
                break
        if label is None:
            ambiguous += int(day not in days[:2])
            continue
        if day in days[:2]:
            development_labels.append(label)
            continue
        row = {"day": str(day), "at":at.isoformat(), "label":label,
               "frozen_base_rate": (sum(development_labels)+1)/(len(development_labels)+2)}
        for model in ("block","gaussian"):
            paths = simulate_paths(fit,spot,5,int((at-opened)/MINUTE),n=2000,seed=805,model=model)
            up,down = paths["high"] >= upper, paths["low"] <= lower
            # p(up first | order is identifiable); neither remains a negative.
            idx = (up | down).argmax(axis=1)
            j = np.arange(len(idx))
            valid = ~(up[j,idx] & down[j,idx])
            row[model] = float(up[j,idx][valid].mean())
        observations.append(row)
    scores = {}
    for model in ("block","gaussian","frozen_base_rate"):
        probs = np.array([r[model] for r in observations])
        labels = np.array([r["label"] for r in observations])
        if len(probs):
            p = np.clip(probs, .5/2001, 1-.5/2001)
            scores[model] = {"mean_p":float(probs.mean()),"observed":float(labels.mean()),
                             "brier":float(np.mean((probs-labels)**2)),
                             "log_loss":float(-np.mean(labels*np.log(p)+(1-labels)*np.log1p(-p))),
                             "reliability":[{"n":len(mask),"forecast":float(probs[mask].mean()),
                                             "observed":float(labels[mask].mean())}
                                            for mask in np.array_split(np.argsort(probs),min(3,len(probs))) if len(mask)]}
    return {"development_windows":len(development_labels),"ambiguous":ambiguous,"eligible":len(observations),"scores":scores,"rows":observations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    print(json.dumps(evaluate(parser.parse_args().bars), indent=2, allow_nan=False))

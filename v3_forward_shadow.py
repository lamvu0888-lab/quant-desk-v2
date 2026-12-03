"""Pre-registered, forward-only movement experiments. Never used by execution."""
from collections import defaultdict
from datetime import timedelta
from math import isfinite

import numpy as np

from market_session import calendar, rth_bounds
from terminal_data import time_or_none
from v3_movement import THRESHOLDS

RULE = "movement-threshold-forward-v1"
CUTS = (55, 60, 65, 70, 75)
DEV_SESSIONS, DEV_WINDOWS = 20, 200
FORWARD_SESSIONS, FORWARD_WINDOWS, FORWARD_EVENTS = 10, 120, 20
MIN_ALERTS = 20
HORIZON = timedelta(minutes=5)
INELIGIBLE_STATES = {"FAILED MOVE", "EXHAUSTION", "CONFLICTING PRESSURE"}


def independent_windows(labels, symbol, config):
    """At most one point-in-time sample at a time, even across sources and scopes."""
    rows, bounds_by_day = [], {}
    for row in labels:
        if (row.get("horizon") != 5 or row.get("symbol") != symbol
                or row.get("version") != config["version"] or row.get("mode") != config["mode"]
                or row.get("source") not in ("Schwab", "Webull", "Tradytics")
                or row.get("outcome") not in ("up", "down", "neither", "ambiguous")):
            continue
        at, end = time_or_none(row.get("at")), time_or_none(row.get("end"))
        score = row.get("ignition")
        if (not at or not end or not HORIZON <= end-at < HORIZON+timedelta(minutes=1)
                or row.get("label") not in (-1,0,1) or row.get("side") not in (-1,0,1)
                or type(score) not in (int,float) or not isfinite(score) or not 0 <= score <= 100):
            continue
        day = row["session"]
        if day not in bounds_by_day:
            bounds_by_day[day] = rth_bounds(day)
        bounds = bounds_by_day[day]
        if bounds and bounds[0] <= at < end <= bounds[1]:
            rows.append((day, at, end, row))
    limits, accepted = {}, []
    for day, at, end, row in sorted(rows, key=lambda v: (v[0],v[1],v[2],v[3]["source"],v[3].get("scope",""))):
        if day in limits and at < limits[day]:
            continue
        limits[day] = end
        # Reserve the window before reading its outcome, so ambiguous bars do not bias selection.
        if row["outcome"] != "ambiguous":
            accepted.append(row)
    return accepted


def _counts(rows, cut):
    predictions = tuple(r for r in rows if r["side"] and r["ignition"] >= cut and r["state"] not in INELIGIBLE_STATES)
    return (sum(r["side"] == r["label"] for r in predictions), len(predictions), sum(bool(r["label"]) for r in rows))


def _f1(values):
    correct, alerts, directional = values
    return 2*correct/max(1,alerts+directional)


def _paired_interval(groups):
    dates = sorted(groups)
    counts = np.asarray([groups[d] for d in dates],dtype=np.float64)
    rng = np.random.default_rng(1922)
    samples = counts[rng.integers(0,len(dates),size=(2000,len(dates)))].sum(axis=1)
    delta = 2*samples[:,1,0]/np.maximum(1,samples[:,1,1:].sum(axis=1))
    delta -= 2*samples[:,0,0]/np.maximum(1,samples[:,0,1:].sum(axis=1))
    return list(map(float,np.quantile(delta,[.025,.975])))


def freeze(rows, through, now, config):
    """Choose on measured past windows; register the future sessions before seeing any outcome."""
    rows = [r for r in rows if r["session"] <= through and time_or_none(r["end"]) <= now]
    coverage = {"sessions":len({r["session"] for r in rows}),"windows":len(rows),
                "directional_windows":sum(bool(r["label"]) for r in rows)}
    status = {"status":"Collecting development evidence", "development":coverage,
              "minimum_sessions":DEV_SESSIONS,"minimum_windows":DEV_WINDOWS,"promotion":False}
    if (coverage["sessions"] < DEV_SESSIONS or coverage["windows"] < DEV_WINDOWS
            or coverage["directional_windows"] < FORWARD_EVENTS):
        return None,status
    baseline = THRESHOLDS[config["mode"]]
    incumbent = _f1(_counts(rows,baseline))
    proposed = max(CUTS,key=lambda cut:(_f1(_counts(rows,cut)),-abs(cut-baseline)))
    if proposed == baseline or _f1(_counts(rows,proposed)) <= incumbent + 1e-12:
        return None,dict(status,status="No threshold beat the current setting in development")
    c = calendar()
    return dict(frozen_at=now.isoformat(),frozen_session=through,config=config,
                test_start=str(c.session_offset(through,1).date()),
                test_end=str(c.session_offset(through,FORWARD_SESSIONS).date()),
                baseline=baseline,candidate=proposed,development=coverage),None


def forward_result(rows, trial, through):
    """Measure coverage during the trial; judge it only at the pre-registered horizon."""
    frozen = time_or_none(trial["frozen_at"])
    groups = defaultdict(list)
    for r in rows:
        if trial["test_start"] <= r["session"] <= min(through,trial["test_end"]) and time_or_none(r["at"]) > frozen:
            groups[r["session"]].append(r)
    result = dict(trial,session_coverage=len(groups),matched_windows=sum(map(len,groups.values())),
                  minimum_sessions=FORWARD_SESSIONS,minimum_windows=FORWARD_WINDOWS,promotion=False,final=False)
    if through < trial["test_end"]:
        return dict(result,status="Collecting unseen sessions")
    result.update(final=True,evaluated_on=through)
    if len(groups) < FORWARD_SESSIONS or result["matched_windows"] < FORWARD_WINDOWS:
        return dict(result,status="Insufficient forward coverage")
    counts = {day:(_counts(rows,trial["baseline"]),_counts(rows,trial["candidate"])) for day,rows in groups.items()}
    baseline = tuple(map(sum, zip(*(c[0] for c in counts.values()))))
    candidate = tuple(map(sum, zip(*(c[1] for c in counts.values()))))
    result.update(directional_windows=baseline[2],baseline_alerts=baseline[1],candidate_alerts=candidate[1])
    if baseline[2] < FORWARD_EVENTS or min(baseline[1],candidate[1]) < MIN_ALERTS:
        return dict(result,status="Insufficient forward outcomes or warnings")
    interval = _paired_interval(counts)
    status = ("Better in this fixed shadow test" if interval[0] > 0 else
              "Worse in this fixed shadow test" if interval[1] < 0 else "Inconclusive in this fixed shadow test")
    return dict(result,status=status,baseline_f1=_f1(baseline),candidate_f1=_f1(candidate),paired_interval95=interval)


def track(journal, symbol, labels, through, now, version, mode):
    """Persist a fixed candidate and its one-time result separately from rolling checks."""
    config = {"version":version,"mode":mode,"rule":RULE}
    scope = f"{RULE}:{version}:{mode}"
    rows = independent_windows(labels,symbol,config)
    prior = journal.records(symbol,"v3_shadow_trial",scope=scope,limit=1)
    if prior:
        trial = prior[0]["payload"]
        result_scope = scope + ":" + trial["frozen_session"]
        terminal = journal.records(symbol,"v3_shadow_result",scope=result_scope,limit=1)
        if not terminal:
            result = forward_result(rows,trial,through)
            if result["final"]:
                journal.insert(f"v3:shadow-result:{symbol}:{result_scope}",symbol,"v3_shadow_result",result_scope,now,result)
            return result
        if terminal[0]["payload"]["evaluated_on"] >= through:
            return terminal[0]["payload"]
    trial, waiting = freeze(rows,through,now,config)
    if trial is None:
        return waiting
    ident = f"v3:shadow-trial:{symbol}:{scope}:{through}"
    if not journal.insert(ident,symbol,"v3_shadow_trial",scope,now,trial):
        latest = journal.records(symbol,"v3_shadow_trial",scope=scope,limit=1)
        if latest:
            trial = latest[0]["payload"]
    return forward_result(rows,trial,through)

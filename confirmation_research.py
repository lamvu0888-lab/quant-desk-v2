"""Offline confirmation ablations on recorded, completed, same-source observations."""
from collections import Counter
from datetime import timedelta
from math import isfinite

from market_session import rth_bounds
from terminal_data import time_or_none
from v3_research import scope_rows

MINUTE = timedelta(minutes=1)
RULES = ("one_1m", "two_1m", "three_1m", "one_3m", "one_5m", "two_5m", "production_entry")


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _directions(rows, at, origin, opened):
    record = rows[at]["payload"]
    values = []
    for offset in range(3):
        row = rows.get(at - offset * MINUTE)
        if not row or time_or_none(row["origin"]) > origin:
            break
        sig = row["payload"]["signal"]
        if time_or_none((sig.get("freshness") or {}).get("netflow")) != at - offset * MINUTE:
            break
        net = sig["features"].get("net_value")
        if not _number(net):
            break
        values.append(net)
    def streak(n):
        if len(values) < n:
            return None
        return int(min(values[:n]) > 0) - int(max(values[:n]) < 0)
    picks = {rule: streak(n) for n, rule in enumerate(RULES[:3], 1)}
    # A 3m aggregate may reverse sign inside its component minutes.
    picks["one_3m"] = None
    if (at - opened) % (3 * MINUTE) == timedelta() and len(values) == 3:
        picks["one_3m"] = (sum(values) > 0) - (sum(values) < 0)
    confirmation = (record.get("context") or {}).get("flow_confirmation") or {}
    intervals = confirmation.get("intervals") or []
    picks["one_5m"] = picks["two_5m"] = None
    floor = confirmation.get("floor")
    if intervals and _number(floor) and floor > 0 and time_or_none(intervals[-1].get("close")) == at:
        last = intervals[-1].get("net")
        if _number(last):
            picks["one_5m"] = int(last >= floor) - int(last <= -floor)
            if len(intervals) == 2 and time_or_none(intervals[0].get("close")) == at - 5 * MINUTE:
                prev = intervals[0].get("net")
                if _number(prev):
                    picks["two_5m"] = int(min(prev,last) >= floor) - int(max(prev,last) <= -floor)
    picks["production_entry"] = {"ENTER LONG": 1, "ENTER SHORT": -1}.get(record.get("decision"), 0)
    return picks


def comparison(records, labels):
    """Count paired correct-side first touches vs actual entry on each rule's observable rows."""
    targets = {(r["source"], r["scope"], r["symbol"], r["session"], r["version"], r["mode"], r["at"], r["horizon"]):r
               for r in labels if r["outcome"] != "ambiguous"}
    counters = {}
    for (symbol, day, source, scope, version, mode), rows in scope_rows(records).items():
        opened, _ = rth_bounds(day)
        for at, row in rows.items():
            origin = time_or_none(row["origin"])
            if at is None or origin is None or not at <= origin < at + MINUTE:
                continue
            picks = _directions(rows, at, origin, opened)
            for h in (1, 3, 5, 10, 15, 30):
                outcome = targets.get((source, scope, symbol, day, version, mode, row["origin"], h))
                if outcome is None:
                    continue
                for rule, side in picks.items():
                    stats = counters.setdefault(str(h), {}).setdefault(rule, Counter())
                    if side is None:
                        stats["unavailable"] += 1
                        continue
                    stats["eligible"] += 1
                    label = outcome["label"]
                    base = picks["production_entry"]
                    stats["directional_outcomes"] += int(bool(label))
                    stats["signals"] += int(bool(side))
                    stats["correct"] += int(bool(side) and side == label)
                    stats["baseline_signals"] += int(bool(base))
                    stats["baseline_correct"] += int(bool(base) and base == label)
    return {"unit": "overlapping scan origins; completed flow direction versus recorded Trade Plan entry",
            "outcome": "first underlying barrier touched; no option fills inferred",
            "horizons": counters, "promotion": False}

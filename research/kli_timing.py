"""Offline matched timing ablation around a frozen 15-minute opening range.

Uses underlying OHLCV, never substitutes for orders, options quotes, or GEX.
Input bar timestamps are the start of the minute, timezone-aware.
"""
import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo


ET = ZoneInfo("America/New_York")
MINUTE = timedelta(minutes=1)
HORIZON = 15
RULES = ("one_1m", "two_1m", "three_1m", "one_3m", "one_5m", "adaptive")


@dataclass(frozen=True)
class Bar:
    open: float
    high: float
    low: float
    close: float
    volume: float


def sessions(path):
    days = defaultdict(dict)
    with path.open() as handle:
        for r in csv.DictReader(handle):
            t = datetime.fromisoformat(r["timestamp"])
            if t.tzinfo is None or t.second or t.microsecond:
                raise ValueError("Expected timezone-aware minute-aligned timestamps")
            t = t.astimezone(ET)
            if not time(9, 30) <= t.time() < time(16):
                continue
            b = Bar(*(float(r[k]) for k in ("open", "high", "low", "close", "volume")))
            if not (math.isfinite(b.high) and 0 < b.low <= min(b.open,b.close)
                    <= max(b.open,b.close) <= b.high):
                raise ValueError(f"Invalid OHLC at {t}")
            if not math.isfinite(b.volume) or b.volume < 0:
                raise ValueError(f"Invalid volume at {t}")
            if t in days[t.date()]:
                raise ValueError(f"Duplicate bar at {t}")
            days[t.date()][t] = b
    return days


def first_entry(rule, path, minute_of_day, level, side, setup, expansion):
    if rule == "adaptive":
        # Fixed hypothesis. Test urgency only when an expanding bar accepts outside.
        count = 1 if setup == "acceptance" and expansion else 2
        width = 1
    else:
        width, count = {"one_1m":(1,1), "two_1m":(1,2), "three_1m":(1,3),
                        "one_3m":(3,1), "one_5m":(5,1)}[rule]
    run = 0
    for delay in range(width, HORIZON):
        if (minute_of_day + delay) % width:
            continue
        bar = path[delay - 1]
        if side * (bar.close - level) > 0 and side * (bar.close - path[delay-width].open) > 0:
            run += 1
            if run >= count:
                return delay
        else:
            run = 0
    return None


def opportunities(day, bars, cost):
    start = datetime.combine(day, time(9, 30), ET)
    opening = [bars.get(start + i * MINUTE) for i in range(15)]
    if None in opening:
        return []
    levels = [("OR high", max(b.high for b in opening), 1),
              ("OR low", min(b.low for b in opening), -1)]
    result = []
    next_origin = start + 15 * MINUTE
    for t, b in sorted(bars.items()):
        if t < next_origin:
            continue
        prior = [bars.get(t - i * MINUTE) for i in range(1, 16)]
        if None in prior:
            continue
        crossed = [(name, level, outward) for name, level, outward in levels if b.low <= level <= b.high]
        if len(crossed) != 1:
            continue
        name, level, outward = crossed[0]
        if b.close == level or b.close == b.open:
            continue
        side = 1 if b.close > level else -1
        if (b.close - b.open) * side <= 0:
            continue
        setup = "acceptance" if side == outward else "rejection"
        expanded = (b.high-b.low) > median(x.high-x.low for x in prior)
        path = [bars.get(t + j * MINUTE) for j in range(HORIZON + 1)]
        next_origin = t + (HORIZON + 1) * MINUTE
        if None in path:
            continue
        item = {"time":t.isoformat(), "zone":name, "setup":setup, "net":{}, "delay":{}}
        item["filters"] = {
            "range_expanded": expanded,
            "volume_above_recent_median": b.volume > median(x.volume for x in prior),
            "prior_three_minute_trend_aligned": side * (prior[0].close - prior[2].open) > 0,
        }
        for rule in RULES:
            delay = first_entry(rule, path, int((t-start)/MINUTE), level, side, setup, expanded)
            item["delay"][rule] = delay
            item["net"][rule] = (side * (path[-1].open / path[delay].open - 1)*10000 - cost
                                 if delay is not None else 0.)
        result.append(item)
    return result


def summarize(rows):
    reports = {}
    for rule in RULES:
        values = [r["net"][rule] for r in rows]
        traded = [r for r in rows if r["delay"][rule] is not None]
        equity = peak = dd = 0.
        for net in values:
            equity += net
            peak = max(peak, equity)
            dd = max(dd, peak-equity)
        reports[rule] = {"eligible":len(rows), "entered":len(traded),
                         "positive":sum(r["net"][rule] > 0 for r in traded),
                         "mean_net_bps_per_opportunity":mean(values) if values else None,
                         "median_minutes_after_reaction_close":median(r["delay"][rule]-1 for r in traded) if traded else None,
                         "max_cumulative_drawdown_bps":dd if rows else None}
    return reports


def evaluate(path, cost):
    if not math.isfinite(cost) or cost < 0:
        raise ValueError("Round-trip basis points must be finite and nonnegative")
    days = sessions(path)
    records = [row for day in sorted(days) for row in opportunities(day, days[day], cost)]
    filters = {}
    for name in ("range_expanded", "volume_above_recent_median", "prior_three_minute_trend_aligned"):
        eligible = [r for r in records if r["filters"][name]]
        kept = sum(r["net"]["one_1m"] for r in eligible)
        paired = [0 if r["filters"][name] else -r["net"]["one_1m"] for r in records]
        filters[name] = {"retained":len(eligible), "mean_net_bps_per_original_opportunity":kept/len(records) if records else None,
                         "mean_paired_change_bps":mean(paired) if paired else None}
    return {"filters_added_to_one_1m":filters, "input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
            "cost_bps":cost, "sessions":{str(k):len(v) for k,v in sorted(days.items())},
            "all": summarize(records),
            "by_date":{str(day):summarize([r for r in records if r["time"][:10] == str(day)]) for day in sorted(days)},
            "by_level":{name:summarize([r for r in records if r["zone"] == name]) for name in ("OR high","OR low")},
            "by_reaction":{s:summarize([r for r in records if r["setup"] == s]) for s in ("acceptance","rejection")},
            "opportunities":records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    parser.add_argument("--cost-bps", type=float, default=2.)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.bars, args.cost_bps), indent=2, allow_nan=False))

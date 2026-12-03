"""Price-only timing control. No flow, options, paper fills or executable quotes are inferred."""
import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
MINUTE = timedelta(minutes=1)
WINDOWS = {"one_1m": (1, 1), "two_1m": (1, 2), "three_1m": (1, 3),
           "one_3m": (3, 1), "one_5m": (5, 1), "two_5m": (5, 2)}


def replay(path, round_trip_bps=2.0):
    days = defaultdict(dict)
    with path.open() as file:
        for row in csv.DictReader(file):
            stamp = datetime.fromisoformat(row["timestamp"])
            if stamp.tzinfo is None:
                raise ValueError("Timestamp must include its timezone")
            at = stamp.astimezone(ET)
            if at in days[at.date()]:
                raise ValueError("Duplicate minute")
            days[at.date()][at] = {k: float(row[k]) for k in ("open", "high", "low", "close")}
    results = []
    for day, bars in sorted(days.items()):
        opened = datetime.combine(day, datetime.min.time(), ET).replace(hour=9, minute=30)
        last_exit = opened
        for at, bar in sorted(bars.items()):
            # Observation is a breach at minute CLOSE of a prior 15-minute range.
            if at < last_exit or at < opened + 15 * MINUTE:
                continue
            prior = [bars.get(at-i*MINUTE) for i in range(1, 16)]
            if None in prior:
                continue
            side = int(bar["close"] > max(b["high"] for b in prior)) - int(bar["close"] < min(b["low"] for b in prior))
            if not side:
                continue
            start = at + MINUTE
            deadline = start + 15 * MINUTE
            last_exit = deadline
            future = [bars.get(start+i*MINUTE) for i in range(16)]
            if None in future:
                continue
            end_price = future[-1]["open"]
            entry = future[0]["open"]
            result = {"session": day.isoformat(), "origin": start.isoformat(), "side": side}
            for name, (width, required) in WINDOWS.items():
                run = 0
                net = 0.0
                delay = None
                spent = None
                for i in range(width, 15):
                    if (start + i * MINUTE - opened) % (width * MINUTE):
                        continue
                    signed = side * (future[i-1]["close"] - future[i-width]["open"])
                    run = run+1 if signed > 0 else 0
                    if run >= required:
                        delay = i
                        price = future[i]["open"]
                        net = side * (end_price-price)/price*10000 - round_trip_bps
                        spent = side * (price-entry)/entry*10000
                        break
                result[name] = {"net_bps":net,"delay_minutes":delay,"move_used_bps":spent}
            result["breakout_only"] = {"net_bps":side*(end_price-entry)/entry*10000-round_trip_bps,
                                      "delay_minutes":0,"move_used_bps":0}
            results.append(result)
    summary = {}
    for name in ("breakout_only", *WINDOWS):
        values = [r[name] for r in results]
        entered = [v for v in values if v["delay_minutes"] is not None]
        summary[name] = {"opportunities":len(values),"entered":len(entered),
                         "mean_net_bps_per_opportunity":sum(v["net_bps"] for v in values)/len(values) if values else None,
                         "median_delay_min":median(v["delay_minutes"] for v in entered) if entered else None,
                         "median_move_used_bps":median(v["move_used_bps"] for v in entered) if entered else None}
    return {"round_trip_bps":round_trip_bps,"summary":summary,"opportunities":results}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    parser.add_argument("--round-trip-bps", type=float, default=2.0)
    args = parser.parse_args()
    if not 0 <= args.round_trip_bps < 10000:
        parser.error("round-trip-bps must be finite and nonnegative, below 10000")
    print(json.dumps(replay(args.bars, args.round_trip_bps), indent=2, allow_nan=False))

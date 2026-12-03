"""Point-in-time replay of KLI's actual zone and reaction functions on historical SPY bars.

Run from the project root: python -m research.kli_geometry /path/to/SPY.csv
"""
import argparse
from collections import defaultdict
from dataclasses import asdict
import json
from pathlib import Path
from statistics import mean

from desk_analytics import realized_regime
from kli_engine import _bars, _pattern
from kli_levels import price_zones
from market_session import rth_bounds
from research.kli_timing import MINUTE, sessions
from terminal_data import chart_buckets


def evaluate(path):
    days = sessions(path)
    candles = []
    records = []
    for day, bars in sorted(days.items()):
        opened, _ = rth_bounds(day)
        next_at = opened
        previous = len(candles)
        ordered = sorted(bars)
        candles.extend(dict(time_utc=t.isoformat(), **asdict(bars[t])) for t in ordered)
        for i,t in enumerate(ordered):
            if t < next_at or i < 8 or ordered[i-8] != t-8*MINUTE:
                continue
            cutoff = t - 7*MINUTE
            frozen = candles[:previous+i-7]
            atr = realized_regime(chart_buckets(frozen,5)).get("atr")
            if not atr:
                continue
            zones = price_zones(frozen, "SPY", day, cutoff, frozen[-1]["close"], atr)
            tail = _bars(candles[:previous+i+1], t+MINUTE, opened)
            matches = []
            for z in zones:
                if z["strength"] < 45 or abs(bars[t].close-z["price"]) > .8*atr:
                    continue
                for side in (1,-1):
                    reaction = _pattern(tail,z,side,len(tail)-1)
                    if reaction:
                        matches.append((z,side,reaction[0]))
            if not matches:
                continue
            zone, side, setup = max(matches,key=lambda m:(m[0]["strength"],-abs(bars[t].close-m[0]["price"])))
            # First post-reaction open -> same common 5-minute horizon. Drop incomplete paths.
            next_at = t+7*MINUTE
            future = [bars.get(t+j*MINUTE) for j in range(1,7)]
            if None in future:
                continue
            net = side*(future[-1].open/future[0].open-1)*10000-2
            records.append({"at":t.isoformat(), "zone":zone["id"], "setup":setup, "side":side, "net_bps":net})
    groups = defaultdict(list)
    for r in records:
        groups[r["setup"]].append(r["net_bps"])
    return {"events":len(records), "results":{k:{"n":len(v), "mean_net_bps":mean(v)} for k,v in groups.items()},
            "observations":records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    print(json.dumps(evaluate(parser.parse_args().bars), allow_nan=False, indent=2))

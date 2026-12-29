"""Isolated cash-open research. No execution, broker or notification imports."""
import csv
import json
import math
import sys
from collections import defaultdict

SYMBOLS = ("SPX", "SPY", "QQQ", "MES", "MNQ")
PROXY = {"MES": "SPX", "MNQ": "QQQ"}
VARIANTS = ("legacy22", "orb5", "orb15", "orb30", "retest", "failed",
            "vwap", "cvd", "gex", "volume")
POINT = {"MES": 5, "MNQ": 2}
FIELDS = ("minute", "open", "high", "low", "close", "volume", "delta")


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def valid(bars):
    for i, (m, o, h, l, c, v, d) in enumerate(bars):
        if m != i or not all(map(number, (o, h, l, c))) or not 0 < l <= min(c, o) <= max(c, o) <= h:
            return False
    return True


def evaluate(symbol, bars, gamma=None):
    """One closed prefix. gamma is an as-of value prefiltered by the adapter."""
    n = len(bars)
    if symbol not in SYMBOLS or not 6 <= n <= 75 or not valid(bars):
        return {}, {}
    _, o, h, l, c, v, _ = bars[-1]
    prev = bars[-2]
    volumes = [r[5] for r in bars]
    vol_ok = all(number(x) and x >= 0 for x in volumes) and sum(volumes) > 0
    recent = bars[-3:]
    available = dict(vwap=vol_ok, volume=vol_ok and sum(volumes[-11:-1]) > 0,
                     gex=number(gamma),
                     cvd=all(number(r[6]) and number(r[5]) and abs(r[6]) <= r[5] for r in recent))
    signals = {}
    for side in (1, -1):
        edge, opposite = (2, 3) if side == 1 else (3, 2)
        if side * (c - o) <= 0:
            continue
        for width in (5, 15, 30):
            if n <= width:
                continue
            level = max(side * r[edge] for r in bars[:width])
            if side * prev[4] <= level < side * c:
                signals[f"orb{width}"] = side
        if n <= 15:
            continue
        level = max(side * r[edge] for r in bars[:15])
        far = min(side * r[opposite] for r in bars[:15])
        if side * prev[4] > level and side * bars[-3][4] <= level and side * (prev[4]-prev[1]) > 0:
            if side * bars[-1][opposite] <= level < side * c:
                signals["retest"] = side
        if side * prev[4] < far <= side * c <= level and side * bars[-3][4] >= far and side * (prev[4]-prev[1]) < 0:
            signals["failed"] = side
        if signals.get("orb15") != side:
            continue
        if n >= 22:
            signals["legacy22"] = side
        if available["vwap"]:
            mean = sum(sum(r[2:5]) / 3 * r[5] for r in bars) / sum(volumes)
            if side * (c - mean) > 0:
                signals["vwap"] = side
        if available["volume"] and v >= 1.5 * sum(volumes[-11:-1]) / 10:
            signals["volume"] = side
        if available["cvd"] and side * sum(r[6] for r in recent) > 0:
            signals["cvd"] = side
        if available["gex"] and gamma < 0:
            signals["gex"] = side
    return signals, available


def simulate(symbol, bars, n, side):
    """Fill next open, one adverse tick each way. Return net initial risk units."""
    tick = .25 if symbol in POINT else .01
    history = bars[max(0, n-12):n-2]
    pad = max(tick, .2 * sum(r[2]-r[3] for r in history) / len(history))
    low = 3 if side == 1 else 2
    stop = math.floor((min(side*r[low] for r in bars[n-2:n])-pad)/tick)*tick
    entry = side * bars[n][1] + tick
    risk = entry - stop
    if side * bars[n][1] <= stop or risk < tick:
        return None
    target = entry + math.ceil(1.8*risk/tick)*tick
    for i in range(n, n+30):
        _, o, h, l, c, _, _ = bars[i]
        if side*o <= stop:
            price, reason = side*o, "gap"
        elif side*o >= target:
            price, reason = target, "target"
        elif min(side*l, side*h) <= stop:
            price, reason = stop, "stop"
        elif max(side*l, side*h) >= target:
            price, reason = target, "target"
        else:
            price, reason = side*c, "timeout"
            continue
        break
    net = price - tick - entry - (2.5/POINT[symbol] if symbol in POINT else 0)
    return dict(minute=n, side=side, entry=side*entry, stop=side*stop, target=side*target,
                exit_minute=i+1, exit_price=side*(price-tick), reason=reason, R=net/risk)


def replay(row, gamma):
    symbol, day, bars = row["symbol"], row["scope"], row["bars"]
    if symbol not in SYMBOLS or len(bars) != 105 or not valid(bars):
        raise ValueError("Incomplete or invalid opening window")
    trades, counts, eligible = [], defaultdict(int), defaultdict(int)
    busy = defaultdict(int)
    for n in range(6, 76):
        value = gamma.get((PROXY.get(symbol, symbol), n))
        signals, coverage = evaluate(symbol, bars[:n], value)
        for variant in VARIANTS:
            if n > {"orb5": 5, "legacy22": 21, "orb30": 30}.get(variant, 15):
                eligible[variant] += int(coverage.get(variant, True))
        for variant, side in signals.items():
            counts[variant] += 1
            if n < busy[variant]:
                continue
            trade = simulate(symbol, bars, n, side)
            if trade:
                busy[variant] = trade["exit_minute"]
                trades.append(dict(day=day, symbol=symbol, contract=row.get("contract"),
                                   variant=variant, gamma=value, **trade))
    return trades, counts, eligible


def report(data, max_age=90):
    if max_age not in (90, 180):
        raise ValueError("Expected 90 or 180 seconds")
    groups, ledger, excluded = defaultdict(list), [], []
    seen = set()
    for day in sorted(data):
        gamma = {(r["symbol"], r["m"]): r["gex"] for r in data[day]["gamma"]
                 if number(r.get("age")) and 0 <= r["age"] <= max_age}
        for row in data[day]["rows"]:
            symbol = row["symbol"]
            if (symbol, day) in seen or day != row["scope"]:
                raise ValueError("Duplicate or mismatched session")
            seen.add((symbol, day))
            try:
                trades, counts, eligible = replay(row, gamma)
            except ValueError as exc:
                excluded.append((day, symbol, str(exc)))
                continue
            ledger.extend(trades)
            for variant in VARIANTS:
                groups[symbol, variant].append((eligible[variant], counts[variant]))
    summary = []
    for (symbol, variant), sessions in sorted(groups.items()):
        rows = [r for r in ledger if r["symbol"] == symbol and r["variant"] == variant]
        results = [r["R"] for r in rows]
        gain = sum(max(x, 0) for x in results)
        loss = -sum(min(x, 0) for x in results)
        equity = peak = dd = 0
        for x in results:
            equity += x
            peak = max(peak, equity)
            dd = max(dd, peak-equity)
        summary.append(dict(symbol=symbol, variant=variant, sessions=len(sessions),
                            covered_minutes=sum(x for x,y in sessions), signals=sum(y for x,y in sessions),
                            trades=len(rows), before_952=sum(r["minute"] < 22 for r in rows),
                            win_pct=round(100*sum(x>0 for x in results)/len(rows), 1) if rows else None,
                            PF_R=round(gain/loss, 3) if loss else None,
                            net_R=round(equity, 3) if rows else None, drawdown_R=round(dd, 3) if rows else None))
    return summary, ledger, excluded


if __name__ == "__main__":
    with open(sys.argv[1]) as src:
        data = json.load(src)
    summary, ledger, excluded = report(data)
    sensitivity, extra, _ = report(data, 180)
    for source, output in ((sensitivity, summary), (extra, ledger)):
        for r in source:
            if r["variant"] == "gex":
                output.append(dict(r, variant="gex180_research"))
    for name, rows in (("summary", summary), ("trades", ledger)):
        with open(name+".csv", "w", newline="") as f:
            if rows:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    print("Excluded", excluded)

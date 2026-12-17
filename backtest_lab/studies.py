"""Secondary studies. All results are cash-only, conditional on observed inputs."""

from collections import Counter
from math import isfinite
from statistics import mean

from ema_trend import ema_lines, ema_read
from market_session import rth_bounds
from range_reversal import established_range
from terminal_data import chart_buckets

from .metrics import group, interval
from .replay import MIN, BASE
from .store import eastern, stamp, save, fetch, digest
from .vendor import safe_snapshot

VERSION = "diagnostics.1"


def ema(seq, n):
    value = None
    for i, b in enumerate(seq, 1):
        if i == n:
            value = mean(x["close"] for x in seq[:n])
        elif i > n:
            value += (b["close"] - value) * 2 / (n + 1)
        yield value


def directional(bars):
    """Signal generator sees only current or earlier completed bucket indices."""
    frames = {i: chart_buckets(bars, i) for i in (1, 3, 5, 15)}
    lines = {i: ema_lines(xs, i * MIN) for i, xs in frames.items()}
    fast, slow = list(ema(bars, 8)), list(ema(bars, 10))
    previous = {}

    def trend(i, n):
        k = n // i - 1
        if k <= 0:
            return 0
        return ema_read(frames[i][k], lines[i][k], lines[i][k - 1])["direction"]

    for n in range(16, len(bars) + 1):
        b = bars[n - 1]
        p = b["close"]
        past = bars[n - 16 : n - 1]
        width = mean(x["high"] - x["low"] for x in past)
        if width <= 0:
            continue
        one, three, five, fifteen = (trend(w, n) for w in (1, 3, 5, 15))
        state = "Range" if not five else ("Up" if five > 0 else "Down")
        regime = state if n >= 110 else "5m warming up"
        out = {}
        if n % 3 == 0 and three:
            k = n // 3 - 1
            if all(
                trend(3, n - i * 3) == three and three * (frames[3][k - i]["close"] - lines[3][k - i][0]) > 0
                for i in (0, 1)
            ):
                out["EMA 9/21 trend"] = three
        for w, d in ((1, one), (3, three)):
            if n % w == 0 and d and d == five:
                out[f"5m trend + {w}m execution"] = d
        if one and one == three == five == fifteen:
            out["Multi-timeframe confirmation"] = one
        if one and b["low"] <= lines[1][n - 1][0] <= b["high"] and one * (p - lines[1][n - 1][0]) > 0:
            out["EMA pullback"] = one
        v = frames[1][n - 1]["session_vwap"]
        prior = frames[1][n - 2]["session_vwap"]
        for s in (1, -1):
            hi, lo = ("high", "low") if s > 0 else ("low", "high")
            if (
                s * (fast[n - 1] - slow[n - 1]) > 0
                and s * (p - past[-1][hi]) > 0
                and s * (past[-1][lo] - fast[n - 2]) <= 0
            ):
                out["EMA 8/10 continuation"] = s
            if v and prior:
                if s * (past[-1]["close"] - prior) <= 0 < s * (p - v):
                    out["VWAP reclaim" if s > 0 else "VWAP rejection"] = s
                if s * (v - p) > width and s * (p - past[-1]["close"]) > 0:
                    out["VWAP mean reversion"] = s
            edge = lambda xs: max(s * x[hi] for x in xs)
            opening = edge(bars[:15])
            if s * past[-1]["close"] <= opening < s * p:
                out["Opening range breakout"] = s
            if s * p > edge(past):
                out["Market structure breakout"] = s
                vols = [x.get("volume") for x in past + [b]]
                if all(vols) and vols[-1] > 1.5 * mean(vols[:-1]):
                    out["Volume expansion breakout"] = s
            old = edge(past[:-1])
            if s * past[-1]["close"] > old and s * b[lo] <= old < s * p:
                out["Breakout and retest"] = s
            if s * b[hi] > edge(past) > s * p:
                out["Liquidity sweep reversal"] = -s
            if n % 5 == 0 and n >= 65:
                box = established_range(frames[5][n // 5 - 13 : n // 5 - 1])
                if box and s * frames[5][n // 5 - 1][hi] >= s * box[hi] > s * p:
                    out["Range reversal"] = -s
        fresh = {k: v for k, v in out.items() if previous.get(k) != v}
        previous = out
        yield n, regime, fresh


def factor_study(bars):
    """Fixed endpoint 15 minutes after next completed close. No implied fill or stop."""
    signals = list(directional(bars))
    outcomes = []
    until = {}
    for n, regime, candidates in signals:
        for name, side in candidates.items():
            if n < until.get(name, 0) or n + 15 >= len(bars):
                continue
            until[name] = n + 15
            entry = bars[n]["close"]
            end = bars[n + 15]["close"]
            outcomes.append(
                dict(
                    strategy=name,
                    regime=regime,
                    side=side,
                    entry=eastern(stamp(bars[n]["time_utc"]) + MIN),
                    exit=eastern(stamp(bars[n + 15]["time_utc"]) + MIN),
                    price=entry,
                    exit_price=end,
                    minutes=15,
                    move=round(side * (end - entry), 6),
                )
            )
    return outcomes


def ladder_study(symbol, day, bars, gamma):
    """Follow a frozen published snapshot for 15m. Never replace a missing strike."""
    opened, _ = rth_bounds(day)
    result = []
    for scope, g in gamma:
        request = stamp(g["requested"])
        if not safe_snapshot(g, symbol, request, 90 if scope == "0dte" else 360):
            continue
        at = max(request, stamp(g["time"]) + MIN)
        n = int((at - opened + MIN) / MIN)
        if n < 1 or n + 15 > len(bars):
            continue
        spot = bars[n - 1]["close"]
        weights = [abs(r["net"]) for r in g.get("rows") or [] if isinstance(r.get("net"), (float, int))]
        concentration = max(weights) / sum(weights) if sum(weights) > 0 else None
        levels = {
            key: x
            for key, x in (g.get("levels") or {}).items()
            if key in ("call_wall", "put_wall", "major_positive", "major_negative", "flip")
            and isinstance(x, (float, int))
            and isfinite(x)
            and x > 0
        }
        for key, price in levels.items():
            side = 1 if price > spot else -1
            touch = next((k for k in range(n, n + 15) if bars[k]["low"] <= price <= bars[k]["high"]), None)
            x = dict(
                scope=scope,
                model=eastern(g["time"]),
                start=eastern(opened + n * MIN),
                regime="Positive" if g["total"] > 0 else "Negative" if g["total"] < 0 else "Flat",
                level=key,
                price=price,
                distance=abs(price - spot),
                concentration=concentration,
                touched=touch is not None,
            )
            if touch is not None:
                x.update(
                    minutes=touch - n + 1,
                    crossed=side * (bars[touch]["close"] - price) > 0,
                    continuation=side * (bars[n + 14]["close"] - price) > 0,
                )
            result.append(x)
    return result


def paired(paths):
    answer = []
    for (symbol, name), sample in group(paths, ["symbol", "strategy"]).items():
        families = group([x for x in sample if x.get("move") is not None], ["day", "signal"])
        arms = sorted({p["variant"] for p in sample})
        for arm in arms:
            diffs = []
            for (day, signal), items in families.items():
                grouped = {x["variant"]: x["move"] for x in items}
                if BASE in grouped and arm in grouped:
                    diffs.append(dict(day=day, delta=grouped[arm] - grouped[BASE]))
            if arm == BASE or not diffs:
                continue
            ci = interval(diffs, "delta", len(arms) - 1)
            answer.append(
                dict(
                    symbol=symbol,
                    strategy=name,
                    variant=arm,
                    paired=len(diffs),
                    mean_difference=round(mean(x["delta"] for x in diffs), 5),
                    lower=ci[0] if ci else None,
                    upper=ci[1] if ci else None,
                )
            )
    return answer


def evidence(studies, paper):
    """Descriptive screening only. No ranking on unobserved options or forward cohorts."""
    gates = Counter()
    misses = Counter()
    paths = []
    for x in studies:
        body = x["body"]
        gates.update(p["reason"] for p in body["profile"] if p.get("net_pnl") is None)
        misses.update(p.get("gate") or p.get("rank_gate") or p.get("phase") for p in body["missed"])
        paths.extend(dict(p, symbol=x["symbol"], day=x["day"]) for p in body["paths"])
    result = []
    if paper:
        best = max(paper, key=lambda p: p["pnl"])
        net = sum(x["pnl"] for x in paper)
        result.append(
            f"{len(paper)} paper positions netted {net:+.2f} USD. Excluding the largest result leaves {net - best['pnl']:+.2f} USD."
        )
    if gates:
        reason, count = gates.most_common(1)[0]
        result.append(f"Leading unpriced profile outcome · {reason} ({count} of {sum(gates.values())}).")
    if misses:
        reason, count = misses.most_common(1)[0]
        result.append(
            f"Recheck {count} target-first windows against avoided losses. Most common recorded gate · {reason}."
        )
    return dict(
        summary=result, paired=paired(paths), unpriced=[dict(reason=k, n=v) for k, v in gates.most_common()]
    )


def supplement(j, history, stop):
    prior = {(x["symbol"], x["day"]) for x in fetch(j, "factors", limit=90) if x["body"]["version"] == VERSION}
    for symbol, sessions in history.items():
        for day, (source, bars, _) in sessions.items():
            if stop.is_set():
                return
            if (symbol, day) in prior:
                continue
            gamma = [
                (scope, x["body"]) for scope in ("all", "0dte") for x in fetch(j, "gamma_" + scope, day, symbol)
            ]
            save(
                j,
                "factors",
                day,
                symbol,
                dict(
                    version=VERSION,
                    source=source,
                    hash=digest([bars, gamma]),
                    observations=factor_study(bars),
                    levels=ladder_study(symbol, day, bars, gamma),
                ),
            )
            stop.wait(0.05)

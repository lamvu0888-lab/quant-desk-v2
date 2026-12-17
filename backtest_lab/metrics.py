"""Evidence strata are part of each cohort key. Never pool sources or instruments."""

import random
from collections import defaultdict
from math import sqrt
from statistics import mean, stdev


def group(rows, keys):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row.get(k) for k in keys)].append(row)
    return groups


def describe(rows, field="pnl"):
    rows = sorted((x for x in rows if x.get(field) is not None), key=lambda x: x.get("exit") or x["day"])
    if not rows:
        return {"n": 0}
    vals = [r[field] for r in rows]
    win = [v for v in vals if v > 0]
    loss = [v for v in vals if v < 0]
    pnl = peak = dd = 0
    daily = defaultdict(float)
    for r in rows:
        pnl += r[field]
        daily[r["day"]] += r[field]
        peak = max(peak, pnl)
        dd = max(dd, peak - pnl)
    sd = stdev(daily.values()) if len(daily) > 1 else 0
    downside = sqrt(mean(min(0, x) ** 2 for x in daily.values()))
    holds = [r["minutes"] for r in rows if r.get("minutes") is not None]
    return {
        "n": len(rows),
        "sessions": len(daily),
        "total": round(pnl, 4),
        "positive %": round(100 * len(win) / len(rows), 2),
        "expectancy": round(mean(vals), 5),
        "drawdown": round(dd, 4),
        "profit factor": -sum(win) / sum(loss) if loss else None,
        "mean win": mean(win) if win else None,
        "mean loss": mean(loss) if loss else None,
        "active Sharpe": mean(daily.values()) / sd if sd else None,
        "active Sortino": mean(daily.values()) / downside if downside else None,
        "mean minutes": mean(holds) if holds else None,
    }


def table(rows, keys, field="pnl"):
    return [dict(zip(keys, k), **describe(g, field)) for k, g in group(rows, keys).items()]


def interval(rows, field="pnl", trials=1):
    """Deterministic session-cluster bootstrap with familywise Bonferroni tails."""
    blocks = [(sum(r[field] for r in xs), len(xs)) for xs in group(rows, ["day"]).values()]
    if len(blocks) < 20 or len(rows) < 60:
        return None
    rng = random.Random(1431)
    scores = []
    for _ in range(max(2000, 400 * trials)):
        batch = rng.choices(blocks, k=len(blocks))
        scores.append(sum(p for p, n in batch) / sum(n for p, n in batch))
    scores.sort()
    tail = int(0.025 * len(scores) / trials)
    return scores[tail], scores[-1 - tail]


def walk(rows, field="pnl", holdout=20):
    """Research folds leave the most recent holdout sessions untouched by selection."""
    days = sorted({r["day"] for r in rows})
    if len(days) < 60 + holdout or holdout < 1:
        return []
    dev = days[:-holdout]
    out = []
    for i in range(40, len(dev) - 19, 20):

        def sets(lo, hi):
            return group([r for r in rows if r["day"] in dev[lo:hi]], ["variant"])

        train, val, test = sets(0, i - 10), sets(i - 10, i), sets(i, i + 20)
        eligible = []
        for key, sample in train.items():
            ci = interval(sample, field, len(train))
            if ci and ci[0] > 0 and len(val[key]) >= 10 and mean(r[field] for r in val[key]) > 0:
                eligible.append((ci[0], key))
        best = max(eligible)[1] if eligible else None
        out.append(
            dict(
                first=dev[i],
                last=dev[i + 19],
                variant=best[0] if best else "NO TRADE",
                metrics=describe(test.get(best, []), field),
                holdout_from=days[-holdout],
            )
        )
    return out


def recommendation(native, forward):
    """Offline watchlist only. Validated quote evidence and independent paper support required."""
    choices = []
    rejected = {}
    for key, sample in group(native, ["strategy", "symbol", "regime", "version"]).items():
        check = [
            r for r in forward if tuple(r.get(k) for k in ("strategy", "symbol", "regime", "version")) == key
        ]
        valid = [r for r in sample if r.get("evidence") == "Real quotes" and r.get("oos") and r.get("liquid")]
        ci = interval(valid, trials=max(1, len({r["strategy"] for r in native})))
        last = max((r["day"] for r in valid), default="")
        check = [r for r in check if r["day"] > last]
        if not all(key) or not ci or ci[0] <= 0 or len(check) < 30 or mean(r["pnl"] for r in check) <= 0:
            rejected[str(key)] = "Requires positive corrected OOS lower bound and forward support"
        else:
            choices.append((ci[0], str(key)))
    ranked = sorted(choices, reverse=True)
    return dict(
        choice=ranked[0][1] if ranked else "NO TRADE", alternatives=ranked[1:], rejected=rejected, promote=False
    )


def validated_trials(experiments, through):
    """Exclude unresolved primary orders and conflicting repeats from selector evidence."""
    from .store import stamp

    primary = {}
    for rec in experiments:
        data = rec["body"]
        signal = data["intent"]
        spec = (
            rec["symbol"],
            signal.get("strategy"),
            signal.get("version"),
            signal.get("regime"),
            signal.get("signal"),
        )
        boundary = signal.get("frozen_through")
        if (
            not all(spec)
            or not boundary
            or not boundary < rec["day"] <= through
            or signal.get("partition") != "oos"
            or signal.get("parity_verified") is not True
            or stamp(signal["signal"]).date().isoformat() != rec["day"]
        ):
            continue
        selected = [
            r
            for r in data["results"]
            if r.get("rank") == 1
            and r.get("width") == 1
            and r.get("slip") == 0
            and r.get("rule") == "Baseline"
            and r.get("evidence") == "Real quotes"
        ]
        if spec in primary or len(selected) != 1 or selected[0].get("status") != "Closed":
            primary[spec] = None
        else:
            p = selected[0]
            primary[spec] = dict(
                symbol=rec["symbol"],
                strategy=signal["strategy"],
                version=signal["version"],
                regime=signal["regime"],
                day=rec["day"],
                exit=p["exit"],
                pnl=p["pnl"],
                evidence="Real quotes",
                oos=True,
                liquid=True,
            )
    incomplete = {s[:4] for s, v in primary.items() if v is None}
    return [v for s, v in primary.items() if s[:4] not in incomplete]

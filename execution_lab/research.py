"""Execution evidence. Recorded costs, hypothetical cost shocks and sized tape are distinct."""

from collections import Counter, defaultdict
from random import Random
from statistics import mean
from math import ceil
from backtest_lab.metrics import describe, group
from backtest_lab.store import save, stamp, migrate, eastern, fetch
from backtest_lab.execution import simulate
from .rules import account, ratchet, day

DELAY = (0, 50, 100, 250, 500, 1000, 2000, 3000, 5000, 10000, 15000, 30000)
TTL = (1000, 3000, 5000, 10000, 15000, 30000)
SHOCK = (0, 0.01, 0.03, 0.05, 0.10, 0.25)


def distribution(xs):
    v = sorted(xs)
    if not v:
        return {}
    return dict(
        n=len(v),
        minimum=v[0],
        average=round(mean(v), 3),
        median=(v[len(v) // 2] + v[(len(v) - 1) // 2]) / 2,
        p95=v[ceil(0.95 * len(v)) - 1],
        p99=v[ceil(0.99 * len(v)) - 1],
        maximum=v[-1],
    )


def study(rows):
    rows = sorted(rows, key=lambda r: r["exit"])
    grid = []
    for key, items in [("All", rows)] + [
        (k[0], v) for k, v in group(rows, ["strategy"]).items()
    ]:
        for extra in SHOCK:
            shocked = [
                dict(r, pnl=round(r["pnl"] - 200 * extra * r["qty"], 2)) for r in items
            ]
            grid.append(dict(strategy=key, extra=extra, **describe(shocked)))
    return dict(
        paper=describe(rows),
        scenarios=grid,
        origin_ms=distribution(
            [r["origin_ms"] for r in rows if r.get("origin_ms") is not None]
        ),
        without_best=round(
            sum(x["pnl"] for x in rows) - max((x["pnl"] for x in rows), default=0), 2
        ),
    )


def paper(rows):
    out = []
    for t in rows:
        if (
            not t.get("fills")
            or t.get("symbol") not in ("SPX", "SPY", "QQQ")
            or not t.get("closed")
        ):
            continue
        out.append(
            dict(
                strategy=t.get("track") or "Original",
                symbol=t["symbol"],
                day=t["session"],
                entry=eastern(t["opened"]),
                path=t.get("entry_path", "legacy"),
                first_check_ms=round(
                    (stamp(t["first_fill_check"]) - stamp(t["origin"])).total_seconds()
                    * 1000
                )
                if t.get("first_fill_check")
                else None,
                book_check_ms=round(
                    (
                        stamp(t["first_book_check_at"]) - stamp(t["origin"])
                    ).total_seconds()
                    * 1000
                )
                if t.get("first_book_check_at")
                else None,
                exit=eastern(t["closed"]),
                origin_ms=round(
                    1000 * (stamp(t["opened"]) - stamp(t["origin"])).total_seconds()
                ),
                qty=t["qty"],
                contract=t["contract"],
                pnl=round(sum(f["pnl"] for f in t["fills"]), 2),
            )
        )
    return out


def diagnostic(events):
    counts = Counter(x["event"] for x in events)
    orders = {}
    signals = {}
    lat = defaultdict(list)
    closed = []
    slip = defaultdict(list)
    for x in events:
        t = x["at"]
        k = x["event"]
        if k == "SIGNAL":
            signals[x["signal"]] = x["created"]
            lat["Reference age at signal"].append(x["created"] - x["market_time"])
        if k == "VERIFIED":
            lat["Account and price checks"].append(x["microseconds"] / 1000)
        if k == "RECEIPT" and x.get("sent"):
            lat["Receipt round trip"].append(x["returned"] - x["sent"])
            if x["sent"] <= x["received"] <= x["returned"]:
                lat["Publish to browser"].append(x["received"] - x["sent"])
            else:
                counts["CLOCK SKEW"] += 1
        if k == "SUBMITTED":
            orders[x["order"]] = t
        if k == "ACKNOWLEDGED" and x["order"] in orders:
            lat["Acknowledgment"].append(t - orders[x["order"]])
        if "slip" in x:
            slip[x["side"]].append(x["slip"])
            lat[x["side"] + " fill"].append(x["latency"])
            if x["signal"] in signals and (
                x["side"] == "entry" or x["reason"] == "Synthetic scenario"
            ):
                lat["Signal to fill"].append(t - signals[x["signal"]])
        if k == "CLOSED":
            closed.append(
                dict(
                    day=day(t),
                    strategy=x["strategy"],
                    account=x["account"],
                    pnl=x["pnl"],
                )
            )
    return dict(
        counts=dict(counts),
        latency={k: distribution(v) for k, v in lat.items()},
        slip={k: distribution(v) for k, v in slip.items()},
        accounts=[
            dict(account=k[0], strategy=k[1], **describe(v))
            for k, v in group(closed, ["account", "strategy"]).items()
        ],
        reasons=dict(
            Counter(
                x["reason"]
                for x in events
                if x["event"] in ("EXPIRED", "REJECTED", "DECLINED", "EXIT BLOCKED")
            )
        ),
    )


def daily(j, date):
    from .feed import paper_rows

    migrate(j)
    if fetch(j, "execution_v1", date, limit=1):
        return
    rows = paper(paper_rows(j, date))
    data = study(rows)
    try:
        from paper_tape import archive

        totals = Counter()
        sized = Counter()
        for q in archive(j, date):
            symbol = "SPX" if q["contract"].startswith("SPX") else q["contract"][:-15]
            totals[symbol] += 1
            if all((q[k] or 0) >= 1 for k in ("bid_size", "ask_size")):
                sized[symbol] += 1
        data["tape"] = {
            s: dict(observed=totals[s], sized=sized[s]) for s in ("SPX", "SPY", "QQQ")
        }
    except Exception:
        data["tape"] = {}
    data.update(
        trades=rows,
        mirror={},
        recommendation="Check sized observations and gaps around each entry and exit before tuning latency, TTL or rank.",
    )
    try:
        with j.connection() as db:
            results = db.execute(
                "SELECT body FROM qd_mock_events_v1 WHERE run='mirror' ORDER BY seq DESC LIMIT 5000"
            ).fetchall()
        import json

        events = [json.loads(x[0]) for x in reversed(results)]
        data["mirror"] = diagnostic([x for x in events if day(x["at"]) == date])
    except Exception:
        data["mirror_status"] = "No accessible mirror evidence"
    save(j, "execution_v1", date, "ALL", data)


def tape(intent, candidates, events, resolution_ms=None, seed=1712):
    """Independent trials. Never interpolate. Variable draws are indexed to the same stream."""
    rng = Random(seed)
    for c in candidates:
        meta = {
            k: c.get(k)
            for k in (
                "contract",
                "rank",
                "moneyness",
                "dte",
                "delta",
                "gamma",
                "theta",
                "iv",
                "volume",
                "open_interest",
            )
        }
        for scenario in (*DELAY, "variable"):
            latency = rng.choice(DELAY[1:]) if scenario == "variable" else scenario
            for ttl in TTL:
                for extra, widen in ((0, 1), (0.01, 1), (0.03, 1.5), (0.10, 2)):
                    result = dict(
                        meta,
                        delay=latency,
                        scenario=scenario,
                        ttl=ttl,
                        slip=extra,
                        widen=widen,
                    )
                    if (
                        resolution_ms is None
                        or resolution_ms <= 0
                        or resolution_ms > min(ttl, latency or ttl)
                    ):
                        yield dict(result, status="Unsupported resolution")
                        continue
                    if latency >= ttl:
                        yield dict(result, status="Expired")
                        continue
                    trial = simulate(
                        intent,
                        c,
                        events,
                        latency=latency / 1000,
                        slip=extra,
                        widen=widen,
                        age=ttl / 1000,
                        entry_window_ms=ttl,
                        ceiling=intent.get("maximum_entry_price"),
                    )
                    yield {**result, **trial}


def evaluate(days, profile, size):
    """Rows within each day are ordered realized results. Without intratrade marks this is a lower bound on breaches."""
    a = account("simulation", profile, size)
    for i, session in enumerate(days, 1):
        a["opening"] = a["equity"]
        for change in session:
            a["equity"] += change
            a["realized"] = round(a["realized"] + change, 2)
            a["results"].append(change)
            a["by_day"][i] = a["by_day"].get(i, 0) + change
            ratchet(a)
            if a["status"] == "BREACH":
                return "breach", i
            if a["passed"]:
                return "pass", i
        ratchet(a, True)
    return "pending", len(days)


def bootstrap(sessions, profile, size, trials=500, seed=87):
    if len(sessions) < 60 or sum(map(len, sessions)) < 100:
        return {"status": "Insufficient sessions or trades"}
    rng = Random(seed)
    counts = Counter()
    times = []
    for _ in range(trials):
        batch = []
        for _ in range(12):
            k = rng.randrange(len(sessions) - 4)
            batch.extend(sessions[k : k + 5])
        state, n = evaluate(batch, profile, size)
        counts[state] += 1
        if state == "pass":
            times.append(n)
    return dict(
        status="Realized-only proxy",
        trial_count=trials,
        pass_share=counts["pass"] / trials,
        breach_share=counts["breach"] / trials,
        days_to_pass=mean(times) if times else None,
    )


if __name__ == "__main__":
    import sys, json

    with open(sys.argv[1]) as f:
        data = json.load(f)
    for row in tape(**data):
        print(json.dumps(row, allow_nan=False))

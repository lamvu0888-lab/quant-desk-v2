"""Deterministic offline simulation and isolated microbenchmarks. No external calls."""

import sys, json, time, random
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from execution_lab.engine import MockDX
from execution_lab.feed import universe, ticket, quotes, project
from execution_lab.rules import hours, ms, instrument, match, RULES, SIZES
from execution_lab.research import (
    DELAY,
    TTL,
    distribution,
    diagnostic,
    study,
    evaluate,
    bootstrap,
    paper,
    group,
)
from backtest_lab.store import stamp
from paper_engine import EXECUTION_BOOKS

start, end = hours("2026-12-17")
series = list(universe(start))


def fixture():
    e = MockDX()
    e.tick(start, quotes(start, series))
    e.mode("Mock Automatic")
    e.d["connected"] = True
    return e


def latency():
    e = fixture()
    code = series[4][0]
    s = ticket(e, code, ["MOCK-001"])
    out = {}
    for name, fn in [
        ("uncached", lambda: instrument.__wrapped__(code)),
        ("cached", lambda: instrument(code)),
        ("match", lambda: match(s, e.book[code], e.t)),
        (
            "policy and verification",
            lambda: e.verify(
                e.d["accounts"]["MOCK-001"], s, s["limit"], 1, e.d["policy"]
            ),
        ),
        ("serialize signal", lambda: json.dumps(s)),
    ]:
        xs = []
        for i in range(1000):
            t = time.perf_counter_ns()
            fn()
            xs.append(round((time.perf_counter_ns() - t) / 1000, 3))
        out[name] = distribution(xs)
    return out


def stress():
    rng = random.Random(92)
    rows = []
    for delay in (*DELAY, "variable"):
        for ttl in TTL:
            for scen in (
                "Normal",
                "Wide",
                "Thin",
                "Chop",
                "Surge",
                "Collapse",
                "Outage",
            ):
                e = fixture()
                e.d["policy"].update(ttl=ttl, age=2500)
                s = ticket(e, series[4][0], ["MOCK-001"], 2)
                s["signal_validity_seconds"] = ttl / 1000
                e.receive(s)
                lag = delay if type(delay) == int else rng.randrange(30, 6500)
                t = start + lag
                e.book = quotes(t, series, scen)
                e.tick(t)
                e.execute(s["signal_id"], "MOCK-001")
                e.tick(t + 85)
                n = sum(
                    p["qty"] for p in e.d["accounts"]["MOCK-001"]["positions"].values()
                )
                reason = e.events[-1].get("reason", "")
                e.stop()
                e.tick(t + 185, quotes(t + 185, series))
                e.tick(t + 285, quotes(t + 285, series))
                assert not e.d["accounts"]["MOCK-001"]["positions"]
                rows.append(
                    dict(
                        scenario=scen,
                        lag=delay,
                        actual_ms=lag,
                        ttl_ms=ttl,
                        contracts=n,
                        reason=reason,
                        simulated_net=e.d["accounts"]["MOCK-001"]["realized"]
                        if n
                        else None,
                    )
                )
    return rows


def full():
    e = MockDX()
    e.tick(start - 3600000)
    e.mode("Mock Automatic")
    e.d["connected"] = True
    for i in range(390):
        t = start + i * 60000
        e.tick(t, quotes(t, series))
        if i in (0, 29, 30, 100, 215, 388):
            code = series[4 if i % 2 else 34][0]
            s = ticket(e, code, list(e.d["accounts"]), 2)
            e.receive(s)
            for a in s["accounts"]:
                e.execute(s["signal_id"], a)
            e.tick(t + 81)
            if i == 30:
                s = ticket(
                    e,
                    code,
                    ["MOCK-001"],
                    1,
                    "PARTIAL_EXIT",
                    "MARKET",
                    position=s["position_id"],
                )
                e.receive(s)
                e.execute(s["signal_id"], "MOCK-001")
                e.tick(t + 200)
        if i == 389:
            e.tick(t + 100)
        for a in e.d["accounts"].values():
            assert all(p["qty"] > 0 for p in a["positions"].values())
        e.tick(t + 350, quotes(t + 350, series))
        e.tick(t + 500)
    assert all(
        not a["positions"] and not e.active(a["id"]) for a in e.d["accounts"].values()
    )
    return diagnostic(e.events)


def audit(trades):
    rows = paper(trades)
    out = study(rows)
    out["by_day"] = {k[0]: study(v)["paper"] for k, v in group(rows, ["day"]).items()}
    out["without_two_best"] = round(sum(sorted(x["pnl"] for x in rows)[:-2]), 2)
    out["projection"] = []
    for r in trades:
        e = MockDX()
        e.tick(ms(stamp(r["opened"])))
        e.d["connected"] = True
        e.mode("Mock Automatic")
        s = next(project(e, r, ["MOCK-001"]))
        match(e.d["seen"][s], e.book[r["contract"]], e.t)
        e.execute(s, "MOCK-001")
        out["projection"].append(
            dict(
                contract=r["contract"],
                outcome=e.events[-1]["event"],
                reason=e.events[-1].get("reason"),
            )
        )
    out["coverage"] = []
    for name in sorted(set(EXECUTION_BOOKS) | {x["strategy"] for x in rows}):
        data = [r for r in rows if r["strategy"] == name]
        out["coverage"].append(
            dict(
                strategy=name, observed=len(data), delay="Missing continuous quote path"
            )
        )
    out["accounts"] = []
    for k, v in group(rows, ["strategy"]).items():
        sessions = [
            [r["pnl"] for r in sorted(v, key=lambda r: r["exit"]) if r["day"] == d]
            for d in sorted(set(r["day"] for r in rows))
        ]
        for plan in RULES:
            for size in SIZES:
                status, n = evaluate(sessions, plan, size)
                out["accounts"].append(
                    dict(
                        strategy=k[0],
                        profile=plan,
                        size=size,
                        realized_proxy=status,
                        sessions=n,
                        forecast=bootstrap(sessions, plan, size)["status"],
                    )
                )
    return out


if __name__ == "__main__":
    report = {
        "microseconds": latency(),
        "synthetic": stress(),
        "synthetic_session": full(),
    }
    if len(sys.argv) > 1:
        report["paper"] = audit(json.loads(Path(sys.argv[1]).read_text()))
    print(json.dumps(report, allow_nan=False, indent=2))

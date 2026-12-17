"""Off-hours cycle. No operational updates. Failures cannot terminate the paper loop."""

import json
from datetime import datetime, timedelta

from market_session import ET, active_session, rth_bounds

from .catalog import prompt
from .metrics import recommendation, table, validated_trials
from .replay import BASE, VERSION, level_study, replay
from .store import UTC, digest, eastern, fetch, migrate, save, stamp
from .vendor import SYMBOLS, Reader, sync, probe_routes


def forward(j, day):
    with j.connection() as db:
        rows = db.execute(
            j.sql("SELECT body FROM qd_paper_trade WHERE session=? AND state='CLOSED'"), (day,)
        ).fetchall()
    out = []
    for (raw,) in rows:
        t = json.loads(raw)
        if t.get("symbol") not in SYMBOLS or not t.get("fills") or not t.get("opened") or not t.get("closed"):
            continue
        p = t["plan"]
        out.append(
            dict(
                strategy=t.get("track", "Original"),
                symbol=t["symbol"],
                entry=eastern(t["opened"]),
                exit=eastern(t["closed"]),
                minutes=round((stamp(t["closed"]) - stamp(t["opened"])).total_seconds() / 60, 2),
                day=day,
                pnl=round(sum(f["pnl"] for f in t["fills"]), 2),
                regime=p.get("regime"),
                setup=p.get("setup"),
                ask=t.get("entry_ask"),
                bid=t["fills"][-1].get("bid"),
                qty=t.get("qty"),
                price=t.get("spot"),
                contract=t.get("contract"),
                dte=t.get("dte"),
                strike=t.get("strike"),
                target=p.get("tp1"),
                stop=p.get("stop"),
                side=p.get("direction"),
                reason=t["reason"],
                version=p.get("rules_version"),
                spread=t.get("spread"),
                auto=p.get("auto_pick"),
                evidence="Paper",
            )
        )
    return out


def study(j, history, symbol, day, plans):
    import profile_review
    from research.kli_timing import Bar, opportunities
    from v3_provenance import display_only

    source, bars, received = history[symbol][day]
    gamma = [r["body"] for r in fetch(j, "gamma_all", day, symbol)]
    flow = fetch(j, "timeline", day, symbol, 1)
    points = flow[0]["body"] if flow else []
    decisions, paths = replay(symbol, day, history, gamma, points)
    volume = all((b.get("volume") or 0) > 0 for b in bars)
    timing = []
    if volume:
        minutes = {
            stamp(b["time_utc"]).astimezone(ET): Bar(*(b[k] for k in ("open", "high", "low", "close", "volume")))
            for b in bars
        }
        timing = opportunities(stamp(bars[0]["time_utc"]).date(), minutes, 0.0)
    plan = plans.get(symbol)
    levels = level_study(bars, plan["levels"], plan["legs"]) if plan else []
    archive = j.records(symbol, "paper_learning_review", scope=day, limit=1)
    review = archive[0]["payload"] if archive else {}
    scans = j.records(symbol, "paper_scan_event", scope=day, limit=1500)
    profiles = profile_review.review(
        symbol,
        day,
        [(stamp(r["origin"]), r["payload"]) for r in reversed(scans) if not display_only(r["payload"])],
        [],
    )
    rank = j.records(symbol, "contract_rank_validation", scope=day, limit=1)
    inputs = dict(
        source=source,
        bars=len(bars),
        volume=volume,
        gamma=len(gamma),
        flow=len(points),
        scans=len(scans),
        levels=len(levels),
        chart_plan=bool(plan and plan.get("capture")),
        quote_scans=profiles["with_books"],
        hash=digest([bars, gamma, points]),
        received=eastern(received),
    )
    save(j, "evaluations", day, symbol, dict(version=VERSION, inputs=inputs, rows=decisions))
    save(
        j,
        "study",
        day,
        symbol,
        dict(
            version=VERSION,
            inputs=inputs,
            paths=paths,
            levels=levels,
            timing=timing,
            profile=profiles["signals"],
            books=profiles["books"],
            missed=review.get("opportunity_windows", []),
            avoided=review.get("avoided_loss_windows", []),
            frozen=review.get("outcomes", {}),
            ranking={
                k: rank[0]["payload"].get(k) for k in ("sessions", "independent_origins", "status", "version")
            }
            if rank
            else {},
            signals=sum(1 for d in decisions if d["pick"]),
            evaluations=sum(len(d["books"]) for d in decisions),
        ),
    )


def latest(rows):
    seen = set()
    for x in rows:
        key = x["symbol"], x["day"]
        if key not in seen:
            seen.add(key)
            yield x


def report(studies, paper, decision=None):
    report = {
        "decision": decision or recommendation([], paper),
        "paper": table(paper, ["symbol", "strategy"]),
        "missed": sum(len(x["body"]["missed"]) for x in studies),
        "avoided": sum(len(x["body"]["avoided"]) for x in studies),
    }
    paths = [
        dict(p, day=x["day"], symbol=x["symbol"])
        for x in studies
        for p in x["body"]["paths"]
        if p.get("move") is not None
    ]
    main = [p for p in paths if p["variant"] == BASE]
    report["matrix"] = table(main, ["symbol", "strategy", "regime"], "move")
    report["variants"] = table(paths, ["symbol", "variant"], "move")
    report["confirmation"] = table(main, ["symbol", "gamma", "flow"], "move")
    report["contracts"] = table(paper, ["symbol", "dte"])
    report["profile"] = table(
        [
            dict(x, day=s["day"], symbol=s["symbol"])
            for s in studies
            for x in s["body"]["profile"]
            if x.get("net_pnl") is not None
        ],
        ["symbol", "setup"],
        "net_pnl",
    )
    report["questions"] = [
        "Daily evidence is descriptive. No promotion. See paper winners and losses by book.",
        "Compare matched delays and exits in underlying points only. No provisional tape.",
        "Gamma and flow partitions require matched observations. Missing context remains unknown.",
        "Review favorable rejected paths against avoided stops. Neither establishes executable profit.",
        "Collect simultaneous alternative contracts, sized quotes and publication clocks before changing ranking.",
    ]
    return report


def cycle(j, now, key, auth, stop, *, reader=None):
    import rotation
    from morning_overview import select_morning
    from .studies import VERSION as STUDY_VERSION, supplement, evidence
    from warning_history import archived_sessions

    migrate(j)
    day = str(active_session(now))
    if fetch(j, "complete_" + STUDY_VERSION, day, limit=1):
        return
    for symbol in SYMBOLS:
        for name in rotation.BOOKS:
            spec = prompt(name, symbol, day)
            save(j, "prompt", day, symbol, spec, key=spec["id"])
    if key:
        try:
            client = reader or Reader(key, auth, pause=lambda delay: stop.wait(delay))
            sync(j, day, client)
            if not stop.is_set():
                probe_routes(j, day, client)
        except Exception as exc:
            save(j, "failure", day, "ALL", dict(stage="vendor", error=type(exc).__name__))
    history = {s: archived_sessions(j, s, now) for s in SYMBOLS}
    known = {(x["symbol"], x["day"]) for x in fetch(j, "study", limit=100) if x["body"]["version"] == VERSION}
    errors = 0
    days = sorted({d for h in history.values() for d in h if d <= day}, reverse=True)
    for d in days:
        if stop.is_set():
            return
        pending = [s for s in SYMBOLS if d in history[s] and (s, d) not in known]
        if not pending:
            continue
        try:
            with j.connection() as db:
                plans = select_morning(db, j.sql, d, rth_bounds(d)[0], now)
        except Exception as exc:
            plans = {}
            save(j, "failure", d, "ALL", dict(stage="levels", error=type(exc).__name__))
        for s in pending:
            if stop.is_set():
                return
            try:
                study(j, history, s, d, plans)
            except Exception as exc:
                errors += 1
                save(j, "failure", d, s, dict(stage="replay", error=type(exc).__name__))
            stop.wait(0.15)
    studies = list(latest(fetch(j, "study", limit=120)))
    paper = []
    for d in sorted(set(days + [day])):
        if d == day or not fetch(j, "paper", d, limit=1):
            save(j, "paper", d, "ALL", forward(j, d))
    for record in latest(fetch(j, "paper", limit=60)):
        paper.extend(record["body"])
    supplement(j, history, stop)
    if stop.is_set():
        return
    vetted = validated_trials(fetch(j, "option_experiment", limit=1500), day)
    decision = recommendation(vetted, [x for x in paper if x["day"] <= day])
    decision["eligible_quote_trials"] = len(vetted)
    for period, start in (
        ("daily", day),
        (
            "week",
            str(datetime.fromisoformat(day).date() - timedelta(days=datetime.fromisoformat(day).weekday())),
        ),
        ("month", day[:8] + "01"),
    ):
        result = report(
            [s for s in studies if start <= s["day"] <= day],
            [p for p in paper if start <= p["day"] <= day],
            decision,
        )
        result.update(
            evidence(
                [s for s in studies if start <= s["day"] <= day], [p for p in paper if start <= p["day"] <= day]
            )
        )
        save(j, period, day, "ALL", result)
    if not errors and all(any(x["day"] == day and x["symbol"] == s for x in studies) for s in SYMBOLS):
        save(j, "complete", day, "ALL", {"version": VERSION})
        save(j, "complete_" + STUDY_VERSION, day, "ALL", {"version": STUDY_VERSION})


def background(j, key, auth, stop):
    import os
    if os.getenv("QD_EXECUTOR", "1") == "1" and not stop.is_set():
        try:
            from execution_lab.research import daily
            daily(j, str(active_session(datetime.now(UTC))))
        except Exception as exc:
            print(f"Execution evidence unavailable ({type(exc).__name__}).", flush=True)
    try:
        cycle(j, datetime.now(UTC), key, auth, stop)
    except Exception as exc:
        print(f"Backtest Lab paused ({type(exc).__name__}).", flush=True)

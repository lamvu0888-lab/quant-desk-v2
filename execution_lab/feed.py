"""Server-side mock book and read-only paper journal projection."""

import math

from uuid import uuid4
import json
from market_session import calendar, active_session
from backtest_lab.store import stamp
from .rules import instrument, normalize, ms, day, utc, hours, check, number, ENTRY


def clock_start(wall):
    return hours(str(active_session(utc(wall))))[0] + 1800000


def universe(t):
    date = day(t)
    dates = [calendar().session_offset(date, i).date() for i in (0, 1, 5)]
    for symbol, base, step in (("SPX", 7000, 5), ("QQQ", 620, 1), ("SPY", 700, 1)):
        for exp in dates:
            for k in range(-2, 3):
                for side in "CP":
                    root = "SPXW" if symbol == "SPX" else symbol
                    yield (
                        f"{root}{exp:%y%m%d}{side}{(base + k * step) * 1000:08d}",
                        base,
                        step,
                    )


def quotes(t, series, scenario="Normal"):
    if scenario == "Outage":
        return {}
    z = t / 1000
    wave = math.sin(z * 0.32) * 0.23 + math.sin(z * 0.07) * 0.45
    if scenario == "Surge":
        wave += 2
    if scenario == "Collapse":
        wave -= 2
    if scenario == "Chop":
        wave = math.sin(z * 6) * 0.85
    out = {}
    for code, base, step in series:
        c, sym, last = instrument(code)
        spot = round(base + step * wave, 2)
        side = 1 if c["option_type"] == "CALL" else -1
        m = (spot - c["strike"]) * side
        days = (stamp(c["expiration"] + "T00:00:00+00:00").date() - utc(t).date()).days
        vol = (4.2 if sym == "SPX" else 1.3) * (1 + max(0, days)) ** 0.5
        mid = 0.5 * (m + math.hypot(m, vol * 2))
        spread = 0.8 if scenario == "Wide" else 0.05 if sym == "SPX" else 0.02
        bid = max(0.01, round(mid - spread / 2, 2))
        size = 1 if scenario == "Thin" else 20
        out[code] = dict(
            instrument_id=code,
            contract=c,
            underlying=sym,
            spot=spot,
            at=t,
            eligible=t < last,
            bid=bid,
            ask=round(bid + spread, 2),
            bid_size=size,
            ask_size=size,
            regime="Synthetic range",
            delta=round(side * 0.5 * (1 + m / math.hypot(m, vol * 2)), 3),
            gamma=round(2 * vol**2 / math.hypot(m, vol * 2) ** 3, 3),
            theta=round(-vol / (2 + 2 * max(0, days)), 3),
            vega=round(vol * 0.04, 3),
            volume=round(1500 / (1 + abs(m))),
            oi=round(15000 / (1 + abs(m))),
            source="Synthetic",
        )
    return out


def ticket(
    e,
    code,
    accounts,
    qty=1,
    action=None,
    order_type="LIMIT",
    limit=None,
    trigger=None,
    position=None,
):
    code = normalize(code)
    q = e.book[code]
    side = 1 if q["contract"]["option_type"] == "CALL" else -1
    x = q["spot"]
    width = 5 if q["underlying"] == "SPX" else 1
    sid = uuid4().hex
    action = action or "ENTER_" + q["contract"]["option_type"]
    ceiling = round(q["ask"] + 0.05, 2)
    return dict(
        schema_version="1.0",
        environment="MOCK",
        execution_mode="MOCK",
        signal_id=sid,
        seq=e.d["seq"] + 1,
        strategy="Synthetic ticket",
        strategy_version="1.0",
        action=action,
        accounts=accounts,
        quantity=qty,
        order_type=order_type,
        limit=limit if limit is not None else ceiling if action in ENTRY else q["bid"],
        trigger=trigger,
        market_time=q["at"],
        created=e.t,
        signal_validity_seconds=5,
        underlying=q["underlying"],
        instrument_id=code,
        contract=q["contract"],
        position_id=position or sid,
        score=87,
        confidence=0.87,
        reference_bid=q["bid"],
        reference_ask=q["ask"],
        maximum_entry_price=ceiling,
        underlying_price=x,
        regime=q["regime"],
        stop=x - side * width,
        target=x + side * width * 2,
        rationale="Synthetic scenario",
        risk_budget=3000,
        permissions=["MOCK_LONG"],
        exit={"hold_ms": 900000},
    )


def paper_rows(j, date):
    with j.connection() as db:
        rows = db.execute(
            j.sql(
                "SELECT body FROM qd_paper_trade WHERE session=? AND state IN ('OPEN','CLOSED') ORDER BY origin"
            ),
            (date,),
        ).fetchall()
    return [json.loads(x[0]) for x in rows]


def project(e, r, accounts):
    """Mirror a selected paper contract. Do not infer missing score, firm size or independent bid."""
    code = normalize(r["contract"])
    c, sym, last = instrument(code)
    plan = r["plan"]
    check(
        r["symbol"] == sym
        and r["expiry"] == c["expiration"]
        and r["strike"] == c["strike"]
        and r["multiplier"] == 100,
        "paper contract",
    )
    pid = str(r["id"])
    strategy = r.get("track") or "Original"
    opened = ms(stamp(r["opened"]))
    reg = plan.get("regime") or "UNKNOWN"
    for i, row in enumerate([None] + r.get("fills", [])):
        sid = "paper-" + pid + "-" + str(i)
        if sid in e.d["seen"]:
            continue
        if row and ("paper-" + pid + "-0") in e.d["seen"]:
            accounts = e.d["seen"]["paper-" + pid + "-0"]["accounts"]
        at = ms(stamp(row["at"])) if row else opened
        qtime = ms(stamp(row["quote_at"] if row else r["entry_quote_at"]))
        bid, ask = (
            (row["bid"], row.get("ask")) if row else (r["entry_bid"], r["entry_ask"])
        )
        size = lambda v: int(v) if number(v) and v == int(v) else 0
        q = dict(
            underlying=sym,
            instrument_id=code,
            contract=c,
            at=qtime,
            bid=bid,
            ask=ask,
            spot=r["spot"],
            regime=reg,
            eligible=e.t < last,
            source="Paper snapshot",
            bid_size=size(row.get("bid_size") if row else r.get("entry_bid_size")),
            ask_size=size(0 if row else r.get("entry_ask_size")),
        )
        if not number(ask, 0.01) or not number(bid, 0.01):
            continue
        if qtime > e.book.get(code, {}).get("at", 0):
            e.book[code] = q
        a = "SELL_TO_CLOSE" if row else "ENTER_" + c["option_type"]
        s = ticket(
            e,
            code,
            accounts,
            row["qty"] if row else r["qty"],
            a,
            "MARKET" if row else "LIMIT",
            position=pid,
        )
        score = plan.get("score")
        score = score if number(score, 0, 100) else 0
        s.update(
            signal_id=sid,
            created=at,
            market_time=qtime,
            score=score,
            confidence=score / 100,
            reference_bid=bid,
            reference_ask=ask,
            maximum_entry_price=ask,
            limit=ask,
            underlying_price=r["spot"],
            regime=reg,
            strategy=strategy,
            strategy_version=str(plan.get("rules_version") or "unversioned"),
            rationale=str(row["reason"] if row else plan.get("setup") or "paper entry")[
                :180
            ],
            stop=plan["stop"],
            target=plan.get("tp1"),
            origin=ms(stamp(r["origin"])),
            source="Paper snapshot",
            exit={"hold_ms": max(1, ms(stamp(r["deadline"])) - opened)},
        )
        e.receive(s)
        yield sid

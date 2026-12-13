"""Fixed broker snapshots only. No live stores, quotes, orders or accounts."""
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timedelta
import json
from threading import Lock
from types import SimpleNamespace

import pytest

from market_session import rth_bounds
from profile_option_replay import cached_books, replay
from tradytics_feed import Feed, Snapshot

DAY = "2026-12-14"
OPEN, CLOSE = rth_bounds(DAY)
START = OPEN + timedelta(minutes=20)
SECOND = timedelta(seconds=1)
SIGNAL = dict(setup="Reversal", side=1, entry=500, stop=499, tp1=502, tp2=503)


def chain(now, symbol="SPY", source="Webull", side=1, strike=500, bid=2., day=DAY):
    root = "SPXW" if symbol == "SPX" else symbol
    code = f"{root}{day[2:].replace('-', '')}{'C' if side == 1 else 'P'}{strike * 1000:08d}"
    row = dict(symbol=symbol, standard=True, contract=code, type="call" if side == 1 else "put",
               expiry=day, strike=strike, multiplier=100, updated_at=(now - 2 * SECOND).isoformat(),
               bid_size=15, ask_size=9, bid=bid, ask=bid + .1)
    meta = dict(symbol=symbol, expiry=day, delay_minutes=0, source=source)
    return Feed(Snapshot([row], meta, now - SECOND))


def context(now, webull=None, schwab=None, symbol="SPY", day=DAY):
    def forbid(*args, **kwargs):
        pytest.fail("Public getters may touch LRU state or dispatch provider requests")

    web = OrderedDict([((symbol, day), SimpleNamespace(feed=webull)), ("sentinel", None)])
    sch = OrderedDict()
    for right, feed in (schwab or {}).items():
        key = ("option_chain", tuple(sorted(dict(symbol=symbol, expiry=day, right=right).items())))
        sch[key] = SimpleNamespace(feed=feed)
    sch["sentinel"] = None
    return SimpleNamespace(ticker=symbol, session=day, expiry=day, now=now,
                           webull_store=SimpleNamespace(_entries={"options": web}, _lock=Lock(), options=forbid),
                           schwab_store=SimpleNamespace(_entries=sch, _lock=Lock(), get=forbid))


def sample(s, symbol="SPY", side=1, start=START, day=DAY, strike=500, bid=2.):
    now = start + s * SECOND
    bar = dict(open=500, high=500.3, low=499.7, close=500)
    ctx = context(now, chain(now, symbol, side=side, strike=strike, bid=bid, day=day), symbol=symbol, day=day)
    return dict(at=now.isoformat(), decided_at=(now + SECOND).isoformat(),
                through=now.replace(second=0).isoformat(), bar=bar, spot=500, source="Schwab",
                cash_at=(now - 2 * SECOND).isoformat(), cash_received_at=(now - SECOND).isoformat(),
                bar_received_at=(now - SECOND).isoformat(),
                books=cached_books(ctx, 500))


def path(symbol="SPY", side=1, hit="tp1", strike=500):
    rows = [sample(t, symbol, side, strike=strike, bid=2.9 if t == 145 else 2.) for t in (5, 25, 65, 125, 145)]
    for row in rows[-2:]:
        if (side == 1) == (hit == "tp1"):
            row["bar"]["high"] = 502
        else:
            row["bar"]["low"] = 498
    return rows


def run(rows):
    result = replay("SPY", DAY, rows, 0, SIGNAL)
    json.dumps(result, allow_nan=False)
    return result


def test_cache_only_immutable_bounded_exact_routes():
    webull = chain(START)
    for side in (1, -1):
        for strike in range(495, 505):
            if not (strike == 500 and side == 1):
                webull.snapshot.data.append(chain(START, side=side, strike=strike).rows[0])
    ctx = context(START, webull, dict(call=chain(START, source="Schwab"), put=chain(START, source="Schwab", side=-1)))
    web = ctx.webull_store._entries["options"]
    sch = ctx.schwab_store._entries
    before = deepcopy((web, sch))
    books = cached_books(ctx, 500)
    assert (web, sch) == before
    assert len(books) == 14
    assert {(b["source"], b["type"]) for b in books} == {
        ("Webull", "call"), ("Webull", "put"), ("Schwab", "call"), ("Schwab", "put")}
    json.dumps(books, allow_nan=False)
    assert cached_books(context(START), 500) == []
    ctx.preview = True
    assert cached_books(ctx, 500) == []


@pytest.mark.parametrize("change", [
    dict(bid_size=None), dict(ask_size=0), dict(bid=3), dict(bid=float("nan")), dict(ask=10),
    dict(source="Schwab"), dict(sandbox=True), dict(delay_minutes=15), dict(multiplier=10),
    dict(standard=False), dict(adjusted=True), dict(contract="QQQ261214C00500000"),
    dict(deliverable_symbol="QQQ"), dict(verified_root="SPX"), dict(stale=True),
    dict(type="put"), dict(strike=501), dict(expiry="2026-12-15"), dict(symbol="QQQ"),
    dict(updated_at=(START - 30 * SECOND).isoformat()), dict(updated_at=START.isoformat()),
])
def test_excludes_unsuitable_or_contradictory_books(change):
    feed = chain(START)
    feed.rows[0].update(change)
    assert cached_books(context(START, feed), 500) == []


def test_feed_provenance_clock_and_repeated_series():
    for change in (dict(source="Schwab"), dict(demo=True), dict(delay_minutes=None), dict(delayed=True)):
        feed = chain(START)
        feed.snapshot.meta.update(change)
        assert cached_books(context(START, feed), 500) == []
    assert cached_books(context(START, chain(START + 2 * SECOND)), 500) == []
    assert cached_books(context(START, chain(START, "SPX")), 500) == []
    assert cached_books(context(START, schwab={"put": chain(START, source="Schwab")}), 500) == []
    feed = chain(START)
    feed.snapshot.data.append(feed.rows[0])
    assert cached_books(context(START, feed), 500) == []
    ctx = context(START, chain(START))
    ctx.option_max_age = 2
    assert cached_books(ctx, 500) == []


@pytest.mark.parametrize("symbol,side,strike", [("SPY", 1, 500), ("SPX", 1, 505), ("QQQ", -1, 499)])
@pytest.mark.parametrize("hit", ["tp1", "stop"])
def test_passive_markout_has_new_ask_then_later_bid_and_costs(symbol, side, strike, hit):
    rows = path(symbol, side, hit, strike)
    before = deepcopy(rows)
    signal = dict(SIGNAL, side=side, stop=500-side, tp1=500+side*2, tp2=None)
    result = replay(symbol, DAY, rows, 0, signal)
    assert rows == before
    assert result["state"] == "priced"
    assert result["exit_reason"] == ("TP1" if hit == "tp1" else "Stop")
    assert result["contract"] == rows[0]["books"][0]["contract"]
    assert result["entry_at"] == rows[1]["decided_at"]
    assert result["exit_trigger_at"] == rows[3]["decided_at"]
    assert result["exit_at"] == rows[4]["decided_at"]
    assert result["entry_ask"] == 2.1 and result["exit_bid"] == 2.9
    assert result["net_pnl"] == 76.7 and result["hypothetical"]
    assert result["slippage"] == 2 and result["fees"] == 1.3


@pytest.mark.parametrize("i", [0, 1, 4])
@pytest.mark.parametrize("field,value", [
    ("bid_size", 0), ("source", "demo"), ("delay_minutes", 10), ("ask", 20),
    ("updated_at", START.isoformat()), ("received_at", CLOSE.isoformat()), ("contract", "SPY261214P00500000"),
])
def test_missing_evidence_at_each_step_never_prices(i, field, value):
    rows = path()
    rows[2]["books"] = []
    rows[i]["books"][0][field] = value if field != "updated_at" else (START - 31 * SECOND).isoformat()
    result = run(rows)
    assert result["state"] == "unverified" and result["net_pnl"] is None


def test_select_at_decision_only_and_never_switch_venue_or_series():
    rows = path()
    rows[0]["books"].insert(0, sample(5, strike=501)["books"][0])
    rows[1]["books"] = sample(25, strike=501)["books"]
    rows[2]["books"][0]["source"] = "Schwab"
    result = run(rows)
    assert result["contract"] == "SPY261214C00500000"
    assert result["entry_at"] is None and result["net_pnl"] is None
    assert run(path(strike=502))["contract"] is None


def test_no_hindsight_even_when_receipt_is_new():
    rows = path()
    rows[0]["decided_at"] = (START + 23 * SECOND).isoformat()
    rows[2]["books"] = []
    assert run(rows)["entry_at"] is None
    rows = path()
    rows[4]["books"][0]["updated_at"] = rows[3]["decided_at"]
    assert run(rows)["exit_at"] is None
    rows = path()
    rows[1]["decided_at"] = rows[0]["at"]
    assert run(rows)["entry_at"] is None
    rows = path()
    rows[0]["decided_at"] = (START + 34 * SECOND).isoformat()
    assert run(rows)["contract"] is None  # book expired between scan and decision
    rows = path()
    rows[0]["books"][0]["max_age"] = 3
    assert run(rows)["contract"] is None
    rows = path()
    rows[3]["bar_received_at"] = rows[4]["at"]
    assert run(rows)["exit_at"] is None


def test_confirmed_schwab_path_and_no_extrapolation_after_large_move():
    rows = path()
    for row in rows:
        now = datetime.fromisoformat(row["at"])
        feed = chain(now, source="Schwab")
        row["books"] = cached_books(context(now, schwab={"call": feed}), 500)
    assert run(rows)["venue"] == "Schwab" and run(rows)["state"] == "priced"
    rows[-1]["books"] = cached_books(context(now, schwab={"call": feed}), 510)
    assert not rows[-1]["books"] and run(rows)["net_pnl"] is None


def test_rejected_setup_and_limit_are_not_markouts():
    rows = path()
    rows[1]["spot"] = 500.5
    assert "target room" in run(rows)["reason"]
    rows[1]["spot"] = 499.9
    assert run(rows)["state"] == "rejected"
    rows = path()
    rows[1]["books"][0]["ask"] = rows[2]["books"][0]["ask"] = 2.2
    assert run(rows)["entry_at"] is None
    assert "above" in run(rows)["reason"]
    rows = path()
    rows[1]["books"] = []
    rows[2]["bar"]["low"] = 498
    assert run(rows)["state"] == "rejected"


def test_ambiguous_bar_missing_bar_revised_bar_source_change_and_partial_history():
    rows = path()
    rows[3]["bar"]["low"] = 498
    assert "Ambiguous" in run(rows)["reason"]
    rows = path()
    rows[2]["bar"]["high"] = 502
    assert "Ambiguous" in run(rows)["reason"]
    rows = path()
    assert "gap" in run(rows[:2] + rows[3:])["reason"]
    rows[1]["bar"]["close"] = 500.1
    assert "revision" in run(rows)["reason"]
    rows = path()
    rows[2]["source"] = "Webull"
    assert run(rows)["net_pnl"] is None
    rows = path()
    for i in range(5):
        assert run(rows[:i])["net_pnl"] is None
    rows[1]["cash_received_at"] = rows[2]["at"]
    assert run(rows)["entry_at"] is None


@pytest.mark.parametrize("day,reason", [(DAY, "Time"), ("2026-11-27", "Session")])
def test_horizon_and_early_close_require_observed_book(day, reason):
    end = rth_bounds(day)[1]
    start = START if day == DAY else end - timedelta(minutes=3)
    t = 16 * 60 + 5 if day == DAY else 155
    rows = [sample(s, start=start, day=day) for s in [5, 25, *range(65, t, 60), t]]
    result = replay("SPY", day, rows, 0, SIGNAL)
    assert result["exit_reason"] == reason and result["state"] == "priced"
    rows[-1]["books"] = []
    assert replay("SPY", day, rows, 0, SIGNAL)["net_pnl"] is None

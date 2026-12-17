"""Local, synthetic market data through indicator, rank, execution and reporting."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
import rotation as r
from rotation_paper import aligned_pair
from tests.test_profile_structure import bars
from tests.test_profile_paper_path import run_profile
from tests.test_profile_paper_ledger import market as paper_fixture, grants, intent, START, DAY

market = paper_fixture
from paper_pnl import panels, performance


def evaluate(name, side, symbol):
    values = [(100, 100.4, 99.6, 100.2)] * 28 + [(100, 100.3, 99.3, 100.1), (100.1, 100.8, 100, 100.7)]
    prior, remaining = 99, 60
    if name == r.GAP:
        values = values[-16:]
        prior = 108
    if name == r.VWAP:
        values = (
            [(96, 96.2, 95.8, 96)] * 5
            + [(99, 99.15, 98.85, 99.1)] * 23
            + [(99, 99.4, 97.9, 99.2), (99.2, 100.7, 99.1, 100.6)]
        )
    if name in (r.POWER, r.PAIR, r.SQUEEZE):
        values = [(100, 100.5, 99.5, 100.1)] * 24 + [(100, 100.1, 99.9, 100)] * 5 + [(100, 102.5, 99.9, 102.4)]
    rows = bars(values, side)
    for i, b in enumerate(rows):
        b["volume"] = 3000 if i == len(rows) - 1 else 1000
    pair = (0.002 * side, 0.001 * side) if symbol != "QQQ" else (0.001 * side, 0.002 * side)
    return r.evaluate(
        symbol,
        rows,
        len(rows),
        remaining,
        rows[-1]["close"],
        prior=prior if side == 1 else 200 - prior,
        volume=r.volume_context(rows),
        gamma=dict(regime="Positive", major=[[100 - 0.5 * side, 1]]),
        pair=pair,
    )


@pytest.mark.parametrize("symbol", r.SYMBOLS)
@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("name", r.BOOKS)
def test_dual_direction(name, side, symbol):
    scan = evaluate(name, side, symbol)
    signal = scan["rows"][name]
    assert signal["status"] == "Confirmed", signal
    assert signal["side"] == side and signal["rr"] >= 1.35
    assert side * (signal["entry"] - signal["trigger"]) > 0
    assert side * (signal["invalidation"] - signal["stop"]) > 0
    assert scan["pick"] in r.BOOKS


@pytest.mark.parametrize("symbol,side", [("SPX", 1), ("SPY", 1), ("QQQ", -1)])
def test_standalone_trigger_rank_fill_and_bid_exit(tmp_path, monkeypatch, symbol, side):
    _, requested, journal, worker = run_profile(tmp_path, monkeypatch, symbol, side, True)
    (scan,) = journal.records(symbol, "paper_scan_event")
    study = scan["payload"]["rotation"]
    assert study["pick"] == r.FAIL, study

    def read():
        with journal.connection() as db:
            return [t for t in worker.ledger.rows(db) if t["track"] == r.FAIL]

    (trade,) = read()
    assert trade["state"] == "OPEN", trade["reason"]
    assert trade["plan"]["auto_pick"] and trade["qty"] == 1
    assert trade["contract"] in requested
    (pick,) = journal.records(symbol, "rotation_pick")
    assert pick["payload"]["ref"] == trade["id"]
    from terminal_data import time_or_none

    after = time_or_none(trade["deadline"]) + timedelta(seconds=2)
    monkeypatch.setenv("QD_ROTATION_PAPER_ENTRIES", "false")
    worker.get_now = lambda: after

    def quotes(*args, symbols, **kwargs):
        return [
            dict(
                symbol=c,
                quote_time=after.isoformat(),
                bid=2.20,
                ask=2.21,
                bid_size=2,
                ask_size=2,
                delay_minutes=0,
            )
            for c in symbols.split(",")
        ]

    worker.webull._option_request = quotes
    worker.poll()
    (trade,) = read()
    assert trade["state"] == "CLOSED" and trade["fills"][0]["bid"] == 2.2


def test_per_book_admission_and_halt(market, monkeypatch):
    grants(market)
    for kind, name in r.KINDS.items():
        payload = intent(name)
        p = payload["plan"]
        p.update(
            session=DAY,
            strategy_family="Rotation",
            price=675,
            auto_pick=name == r.FAIL,
            component_scores={"confirmed": 82},
        )
        p["structural_risk"]["reference"] = 674
        assert market.journal.insert(kind, "SPY", kind, DAY, START, payload)
    market.worker.poll()
    trades = list(market.rows().values())
    assert len(trades) == 8
    assert all(t["state"] == "OPEN" for t in trades)
    monkeypatch.setenv("QD_ROTATION_PAPER_ENTRIES", "false")
    market.spot = 678
    market.bid = 3.1
    market.now += timedelta(seconds=5)
    market.worker.poll()
    assert all(t["state"] == "OPEN" and t.get("exit_qty") == 1 for t in market.rows().values())
    market.now += timedelta(seconds=2)
    market.worker.poll()
    trades = list(market.rows().values())
    assert all(t["state"] == "CLOSED" for t in trades)
    assert performance(trades, market.now).combined.total == 8 * 6870
    assert panels(trades, market.now)["strategy"].count("+$68.70") == 27


def test_no_cross_journal_or_stale_relative_strength():
    a, b = SimpleNamespace(), SimpleNamespace()
    rows = [dict(close=100 + i) for i in range(15)]
    assert not aligned_pair(a, "SPY", START, rows, "v1")
    assert not aligned_pair(b, "QQQ", START, rows, "v1")
    assert not aligned_pair(a, "QQQ", START, rows, "v2")
    assert aligned_pair(a, "QQQ", START, rows, "v1")
    assert not aligned_pair(a, "SPY", START + 2 * r.MINUTE, rows, "v1")


def test_missing_inputs_and_session_guards():
    data = bars([(100, 101, 99, 100)] * 28 + [(100, 100.5, 98, 100), (100, 101, 100, 100.9)])
    assert not r.evaluate("SPX", data, 30, 15, 100.9)["pick"]
    assert not r.evaluate("NVDA", data, 30, 20, 100.9)["pick"]
    scan = r.evaluate("SPY", data, 30, 20, 100.9)
    for name in (r.CVD, r.WALL, r.GAP, r.POWER, r.VWAP, r.SQUEEZE, r.PAIR):
        assert scan["rows"][name]["status"] == "Waiting"
    assert scan["pick"] == r.FAIL
    assert not r.evaluate("SPY", data, 30, 20, 99)["pick"]


def test_paper_ui_has_one_selector_subset_and_one_copy_of_each_fill(market, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from pathlib import Path
    from paper_engine import dump
    from tests.test_profile_paper_ledger import CONTRACT

    monkeypatch.setenv("PAPER_HIDE_DEMO", "1")
    monkeypatch.setenv("MONITOR_JOURNAL_PATH", str(market.journal.path))
    monkeypatch.delenv("MONITOR_JOURNAL_DSN", raising=False)
    with market.journal.connection() as db:
        for i, name in enumerate(r.BOOKS):
            origin = START.isoformat()
            trade = dict(
                id=str(i),
                track=name,
                plan=dict(auto_pick=i == 0, setup=name),
                contract=CONTRACT,
                session=DAY,
                origin=origin,
                opened=origin,
                closed=origin,
                state="CLOSED",
                symbol="SPY",
                fills=[dict(at=origin, qty=1, pnl=10)],
                reason="Test",
            )
            db.execute(
                "INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                (str(i), origin, DAY, origin, "CLOSED", dump(trade)),
            )
    app = AppTest.from_file(
        Path(__file__).resolve().parents[1] / "paper_dashboard.py", default_timeout=20
    ).run()
    assert not app.exception
    assert set(r.BOOKS).issubset(app.selectbox(key="paper_strategy_filter").options)
    assert "+$80.00" in "".join(e.proto.body for e in app.get("html"))
    app.selectbox(key="paper_strategy_filter").set_value("Automatic picks").run()
    app.toggle(key="show_paper_ledger").set_value(True).run()
    assert not app.exception and app.metric[0].value == "$10.00"
    assert any("Selected strategy" in e.value and len(e.value) == 1 for e in app.dataframe)
    next(w for w in app.toggle if w.label == "Live updates").set_value(False).run()
    assert not app.exception and app.selectbox(key="paper_strategy_filter").value == "Automatic picks"


def test_delta_requires_actual_divergence_and_wrong_stamps_never_select():
    data = bars([(100, 100.4, 99.6, 100.2)] * 28 + [(100.2, 100.3, 99.3, 100.1), (100.1, 100.8, 100, 100.7)])
    for b in data:
        b["volume"] = 100
    scan = r.evaluate("SPY", data, 30, 60, 100.7, volume=r.volume_context(data))
    assert scan["rows"][r.CVD]["status"] == "Waiting"
    from paper_pnl import choices_table

    scan["through"] = START.isoformat()
    assert r.FAIL in choices_table({"SPY": scan}, START)
    assert r.FAIL not in choices_table({"SPY": scan}, START + 2 * r.MINUTE)

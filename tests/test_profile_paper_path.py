"""Offline broker replay through the real profile calculations, ranker, journal and worker."""
from datetime import timedelta
from functools import cached_property

import pytest

import paper_engine
from market_session import calendar, rth_bounds
from paper_engine import BASELINE, FEE, PaperWorker
from paper_evidence import session_report
from paper_scan_health import worker_status
from paper_session_profile import ARCHIVE
from profile_books import PROFILE_BOOKS, PROFILE_KINDS
from terminal_data import time_or_none
from tests import test_standalone_fill_replay as fixture
from tests.test_profile_structure import bars, profile


REVERSALS = {"Value area reversal", "Liquidity sweep reversal"}
CONTINUATIONS = {"Breakout retest", "Low-volume acceleration"}


def run_profile(tmp_path, monkeypatch, symbol="SPY", side=1, reversal=True, fault=None, *, exit_price=None, gamma_factory=None):
    inputs = fixture.synthetic_inputs(side)
    now = inputs["now"]
    prior = calendar().previous_session(str(inputs["session"])).date()
    opened, closed = rth_bounds(prior)
    if reversal is None:
        # Leave the base fixture's Original setup intact and anchor a retest to the same close.
        values = []
        levels = profile(102, 103, 104.70, nodes=(106, 107))
    elif reversal:
        values = [(100.48, 100.8, 100.3, 100.4)] * 10
        values[4] = (100.48, 100.8, 100.2, 100.4)  # Swing that the reclaim minute sweeps.
        values += [(100.4, 100.7, 99.8, 100.5), (100.5, 101.1, 100.25, 101)]
        levels = profile(100, 104, 107, side)
    else:
        values = [(99.3, 99.7, 99.1, 99.5)] * 10
        values += [(99.5, 100.2, 99.4, 100.1), (100.1, 101.2, 99.9, 101)]
        levels = profile(95, 98, 100, side, lows=(100.5,))
    for candle, prices in zip(inputs["candles"][-12:], bars(values, side, now-timedelta(minutes=12))):
        candle.update(prices, symbol=symbol, vwap=prices["close"])
    inputs["spot"] = inputs["candles"][-1]["close"]
    monkeypatch.setattr(fixture, "synthetic_inputs", lambda: inputs)
    contract = "ESZ26" if symbol == "SPX" else symbol
    if symbol == "SPX":
        # The shared fixture rescales cash to 7,050 for its SPXW chain. ES trades ten points higher.
        for key in ("val", "poc", "vah"):
            levels[key] = 7060 + 25 * (levels[key] - inputs["spot"])
        for key in ("nodes", "low_volume_nodes"):
            levels[key] = [7060 + 25 * (price - inputs["spot"]) for price in levels[key]]
    levels.update(through=closed.isoformat(), minutes=(closed-opened)//timedelta(minutes=1),
                  method="minute-bar approximation", volume=390000)
    workers = []

    def start_worker(*args, **kwargs):
        worker = PaperWorker(*args, **kwargs)
        workers.append(worker)
        # The shared replay reuses its scan-time cash quote. Profile entries need a new one.
        def cash(at, price):
            if exit_price and at > now + timedelta(seconds=2):
                return exit_price, (at-timedelta(seconds=1)).isoformat()
            return price, at.isoformat()

        class FillDesk(paper_engine.Desk):
            def quote(self):
                q = super().quote()
                price, stamp = cash(self.now, q["price"])
                return dict(q, price=price, price_at=stamp)

            @cached_property
            def schwab_quote(self):
                return fixture.feed(self.quote(), self.now, symbol=symbol, source="Schwab")

        if fault != "no_new_cash":
            monkeypatch.setattr(paper_engine, "Desk", FillDesk)
            prices = worker.webull.prices

            def refreshed(symbols):
                snaps = prices(symbols)
                at = worker.get_now()
                if at > now:
                    for name, snap in snaps.items():
                        price, stamp = cash(at, snap["quote"].obj["last_price"])
                        snap["quote"] = fixture.feed(dict(last_price=price, price_time_utc=stamp),
                                                     at, symbol=name, source="Webull")
                return snaps

            worker.webull.prices = refreshed
        worker.ledger.journal.insert("prior", symbol, ARCHIVE, str(prior), closed,
                                     dict(profile=levels, instrument=contract, source="Webull"))
        if symbol == "SPX" and fault != "missing_proxy":
            points = [dict(time=(time_or_none(c["time_utc"])+timedelta(minutes=1)).isoformat(),
                           volume=1000, **{k: 7060 + 25*(c[k]-inputs["spot"]) for k in ("open", "high", "low", "close")})
                      for c in inputs["candles"]]
            worker.webull.futures_activity = lambda *a, **kw: fixture.feed(
                dict(contract=contract, points=points), now, symbol=contract, delay_minutes=0)
        if fault in {"wrong_contract", "stale_book", "equal_book", "no_size"}:
            original = worker.webull._option_request

            def broken_book(*a, **kw):
                rows = original(*a, **kw)
                for row in rows:
                    if fault == "wrong_contract":
                        row["symbol"] = row["symbol"].replace("SPY", "QQQ")
                    elif fault == "no_size":
                        row["bid_size"] = None
                    else:
                        row["quote_time"] = (now - timedelta(seconds=45 if fault == "stale_book" else 0)).isoformat()
                return rows

            worker.webull._option_request = broken_book
        return worker

    monkeypatch.setattr(fixture, "PaperWorker", start_worker)
    scenario = ("cache_replaced_stale_prior" if fault == "stale_rank" else
                "cache_replaced" if symbol == "SPX" else fault)
    positions, requested, journal = fixture.replay(
        tmp_path, monkeypatch, symbol, BASELINE, fault=scenario, gamma_factory=gamma_factory,
        finish_window=fault in {"wide_quote", "wrong_contract", "stale_book", "equal_book", "no_size", "no_new_cash"})
    trades = [p for p in positions if p["track"] in PROFILE_BOOKS]
    return trades, requested, journal, workers[0]


@pytest.mark.parametrize("symbol,side,reversal,exit_price,reason", [
    ("SPY", 1, True, 104., "TP1"), ("QQQ", -1, True, 101., "STOP"),
    ("SPY", -1, False, 96., "TP1"), ("QQQ", 1, False, 99., "STOP"),
    ("SPX", 1, True, None, "TIME LIMIT"),
])
def test_overlapping_profile_entries_and_bid_exits(tmp_path, monkeypatch, symbol, side, reversal, exit_price, reason):
    trades, requested, journal, worker = run_profile(tmp_path, monkeypatch, symbol, side, reversal, exit_price=exit_price)
    scan, = journal.records(symbol, "paper_scan_event")
    expected = REVERSALS if reversal else CONTINUATIONS
    assert {s["setup"] for s in scan["payload"]["profile_shadow"]["signals"]} == expected
    assert len(trades) == 2 and {t["track"] for t in trades} == expected
    assert len({t["id"] for t in trades}) == 2
    assert {PROFILE_KINDS[key]: ref for key, ref in scan["payload"]["refs"].items() if key in PROFILE_KINDS} == {
        t["track"]: t["id"] for t in trades}
    status = worker_status(journal, symbol, worker.get_now())
    assert {label for kind, label in PROFILE_KINDS.items() if status["families"][kind]["phase"] == "filled"} == expected
    for trade in trades:
        assert trade["state"] == "OPEN", trade["reason"]
        rec = trade["plan"]["contract_recommendation"]
        chosen = rec["selected"]
        assert rec["mode"] == "paper_atm" and rec["capacity_track"] == trade["track"]
        assert chosen["type"] == ("call" if side > 0 else "put")
        assert trade["qty"] == 1 and trade["contract"] == chosen["contract"] in requested
        assert trade["entry_ask"] == chosen["ask"] and trade["estimated_risk"] > 0
        assert time_or_none(chosen["quote_at"]) <= time_or_none(chosen["received_at"]) <= time_or_none(trade["origin"])
        assert time_or_none(trade["origin"]) < time_or_none(trade["entry_quote_at"]) <= time_or_none(trade["opened"])
        assert time_or_none(trade["entry_quote_at"]) <= time_or_none(trade["entry_quote_received_at"]) <= time_or_none(trade["opened"])
        cash = trade["last_fill_cash"]
        assert time_or_none(trade["origin"]) < time_or_none(cash["market_at"]) <= time_or_none(cash["received_at"])
        stages = {r["payload"]["stage"] for r in journal.records(symbol, "paper_entry_event")
                  if r["payload"]["ref"] == trade["id"]}
        assert stages == {"reserved", "first_book", "qualified_book", "opened"}
        if symbol == "SPX":
            assert trade["contract"] == "SPXW261106C07055000"

    # A halt on new entries must still permit closing existing paper positions.
    monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "false")
    after = time_or_none(trades[0]["opened" if exit_price else "deadline"])
    worker.get_now = lambda: after + timedelta(seconds=2)
    bid, ask = {"TP1": (3.01, 3.02), "STOP": (.05, .06), "TIME LIMIT": (1.70, 1.75)}[reason]

    def exit_quotes(*args, symbols, **kwargs):
        return [dict(symbol=code, quote_time=worker.get_now().isoformat(), bid=bid, ask=ask,
                     bid_size=2, ask_size=2, delay_minutes=0) for code in symbols.split(",")]

    worker.webull._option_request = exit_quotes
    with worker.ledger.lock() as held:
        worker.poll(held)
    with journal.connection() as db:
        closed = [t for t in worker.ledger.rows(db) if t["track"] in expected]
        report = session_report(db, journal.sql, symbol, trades[0]["session"])
    assert len(closed) == 2
    assert {row["family"] for row in report["intents"] if row["ledger"] == "CLOSED"} == expected
    assert {row["family"]: row["selected"] for row in report["rankings"] if row["family"] in expected} == {
        t["track"]: t["contract"] for t in closed}
    for trade in closed:
        assert trade["state"] == "CLOSED" and trade["reason"] == reason
        fill, = trade["fills"]
        assert fill["bid"] == bid and fill["qty"] == 1
        assert time_or_none(trade["exit_at"]) < time_or_none(fill["quote_at"]) <= time_or_none(fill["received_at"])
        assert fill["pnl"] == pytest.approx(round((bid-trade["entry_ask"])*100-2*FEE, 2))
    assert not journal.records(symbol, "paper_management")


def test_existing_strategy_still_fills_alongside_profile(tmp_path, monkeypatch):
    trades, _, journal, worker = run_profile(tmp_path, monkeypatch, reversal=None)
    assert [t["track"] for t in trades] == ["Breakout retest"]
    with journal.connection() as db:
        assert {t["track"] for t in worker.ledger.rows(db) if t["state"] == "OPEN"} == {BASELINE, "Breakout retest"}


@pytest.mark.parametrize("fault", ["stale_watchlist", "stale_cash", "missing_proxy", "stale_rank", "paused"])
def test_no_profile_reservation_when_inputs_or_grants_fail(tmp_path, monkeypatch, fault):
    if fault == "paused":
        monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "false")
    symbol = "SPX" if fault in ("missing_proxy", "stale_rank") else "SPY"
    trades, _, journal, _ = run_profile(tmp_path, monkeypatch, symbol, fault=fault)
    assert trades == []
    if fault == "stale_rank":
        scan, = journal.records(symbol, "paper_scan_event")
        assert {PROFILE_KINDS[k] for k, phase in scan["payload"]["families"].items()
                if k in PROFILE_KINDS and phase == "option ranking rejected"} == REVERSALS


@pytest.mark.parametrize("fault", ["wide_quote", "wrong_contract", "stale_book", "equal_book", "no_size", "no_new_cash"])
def test_queued_profiles_require_a_valid_exact_post_reservation_book(tmp_path, monkeypatch, fault):
    trades, requested, _, _ = run_profile(tmp_path, monkeypatch, fault=fault)
    assert len(trades) == 2 and bool(requested) == (fault != "no_new_cash")
    for trade in trades:
        assert trade["state"] == "SKIPPED" and trade["reason"].startswith("Fill window elapsed")
        assert not trade.get("opened") and not trade["fills"]

"""Standalone reservations wake the sole execution worker without bypassing its checks."""
from datetime import timedelta
from functools import partial
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import paper_abc_scheduler as scheduler
import paper_dashboard as dashboard
import paper_engine as engine
from tests.test_paper_dashboard import START
from tests.test_profile_paper_ledger import grants, market
from tests.test_profile_paper_path import run_profile
from tests.test_standalone_fill_replay import replay
from tests.test_ranked_paper_path import CODE, desk, snap, trade
from tradytics_feed import Feed, FeedStore, Snapshot


@pytest.mark.parametrize("family", [engine.BASELINE, engine.EARLY, engine.KLI, "profile"])
def test_committed_reservation_wakes_worker(tmp_path, monkeypatch, family):
    ready = Event()
    monkeypatch.setattr(scheduler, "scan_plans", partial(scheduler.scan_plans, entry_ready=ready))
    if family == "profile":
        trades, *_ = run_profile(tmp_path, monkeypatch, "QQQ")
    else:
        trades, *_ = replay(tmp_path, monkeypatch, "QQQ", family)
    assert ready.is_set() and trades
    assert all(t.get("first_fill_check") for t in trades if t.get("entry_audit"))


def test_paced_poll_wait_and_signal(monkeypatch):
    now = [0.]
    monkeypatch.setattr(dashboard, "session_state", lambda: {"status": "OPEN"})
    monkeypatch.setattr(dashboard, "time", SimpleNamespace(monotonic=lambda: now[0]))
    def wait(seconds):
        now[0] += seconds
        return False
    ready = Mock()
    ready.wait.side_effect = wait
    stop = Event()
    dashboard._wait_for_poll(stop, ready, False, 0)
    assert now[0] == 5
    dashboard._wait_for_poll(stop, ready, True, 10)
    assert now[0] == 6
    dashboard._wait_for_poll(stop, ready, False, 10)
    assert now[0] == 10
    ready.wait.side_effect = lambda _: True
    dashboard._wait_for_poll(stop, ready, False, 15)
    assert now[0] == 10
    stop.set()
    ready.wait.side_effect = lambda _: pytest.fail("blocked during shutdown")
    dashboard._wait_for_poll(stop, ready, False, 15)


@pytest.mark.parametrize("fault", [None, "expired", "revoked", "high_ask"])
def test_waiting_for_post_reservation_cash_retries_only_until_first_book(market, fault):
    grants(market)
    market.enqueue("first")
    market.now = START
    assert market.worker.poll() is True
    assert market.rows()["first"]["state"] == "PENDING"
    market.now += timedelta(seconds=31 if fault == "expired" else 1)
    if fault == "revoked":
        market.flags.clear()
    if fault == "high_ask":
        market.overrides["ask"] = 2.50
    assert market.worker.poll() is False
    trade_row = market.rows()["first"]
    assert trade_row["first_fill_check"] == engine.stamp(START)
    assert trade_row["state"] == {None:"OPEN", "expired":"SKIPPED", "revoked":"PENDING", "high_ask":"PENDING"}[fault]


def test_schwab_exact_book_warms_in_parallel_but_webull_remains_primary(monkeypatch):
    order = dict(trade(), entry_audit=True)
    now = START + timedelta(seconds=2)
    ctx = desk(now)
    ctx.schwab_store = Mock(spec=FeedStore)
    ctx.schwab_store.get.return_value = Feed(loading=True)
    def primary(*_):
        ctx.schwab_store.get.assert_called_once_with("paper_option_quotes", symbol=CODE)
        return snap(now)
    monkeypatch.setattr(engine,"snapshot_quotes",primary)
    engine.attempt_entry(order, ctx, object(), False, lambda:now, remaining_risk=100.)
    assert order["state"] == "OPEN" and order["entry_quote_source"] == "Webull"
    assert ctx.schwab_store.get.call_count == 1


def test_cold_alternate_finishes_during_primary_request_and_still_checks_ask(monkeypatch):
    now = START + timedelta(seconds=2)
    ctx = desk(now)
    for ask, state in [(2.40, "OPEN"), (2.50, "PENDING")]:
        order = dict(trade(), entry_audit=True)
        ctx.schwab_store = Mock(spec=FeedStore)
        row = dict(contract=CODE, bid=2.30, ask=ask, bid_size=1, ask_size=1, at=now)
        ctx.schwab_store.get.side_effect = [
            Feed(loading=True),
            Feed(Snapshot([row], {"source":"Schwab", "delay_minutes":0}, now)),
        ]

        def primary(*_):
            ctx.schwab_store.get.assert_called_once_with("paper_option_quotes", symbol=CODE)
            return {}

        monkeypatch.setattr(engine, "snapshot_quotes", primary)
        engine.attempt_entry(order, ctx, object(), False, lambda:now, remaining_risk=100.)
        assert order["state"] == state
        if state == "OPEN":
            assert order["entry_quote_source"] == "Schwab"


def test_all_loss_halts_read_together_and_refreshed_on_next_call(market):
    ledger = market.worker.ledger
    with ledger.journal.connection() as db:
        for key in engine.LOSS_KEYS.values():
            ledger.set_meta(db, key, str(START.date()))
        statements = []
        db.set_trace_callback(statements.append)
        halted = ledger.loss_halts(db, START.date())
        assert len(statements) == 1
        assert all(halted[track] for track in engine.LOSS_KEYS)
        assert not any(halted[track] for track in engine.PROFILE_BOOKS)
        ledger.set_meta(db, engine.LOSS_KEYS[engine.BASELINE], "older day")
        assert not ledger.loss_halts(db, START.date())[engine.BASELINE]

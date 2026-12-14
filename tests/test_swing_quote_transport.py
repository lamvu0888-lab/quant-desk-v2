"""Offline Swing transport checks with the worker's actual asynchronous store."""
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import paper_dashboard
from research_journal import Journal
from schwab_feed import SchwabMarketData, cadence
from swing_leaps import Worker, entry_quote_usable
from tradytics_feed import Feed, FeedStore, Snapshot

CODE = "NVDA270115C00095000"
NOW = datetime(2026, 12, 14, 15, 17, tzinfo=timezone.utc)


def book(**overrides):
    row = dict(contract=CODE, at=NOW, bid=9.2, ask=9.4, bid_size=2, ask_size=1)
    row.update(overrides)
    return Snapshot([row], dict(source="Schwab", delay_minutes=0), NOW)


def test_cold_book_recovers_on_the_same_swing_poll(tmp_path, monkeypatch):
    gate = Event()
    client = SchwabMarketData(None)
    store = FeedStore(client, cadence=cadence)
    read = store.get

    def provider(name, *, symbol):
        assert name == "paper_option_quotes" and symbol == CODE
        assert gate.wait(2)
        return book()

    def transport(name, *, symbol, paused=False):
        if paused:
            gate.set()
        return read(name, symbol=symbol, paused=paused)

    client.get = Mock(side_effect=provider)
    monkeypatch.setattr(store, "get", transport)
    quotes = paper_dashboard._swing_quote_reader(None, store, lambda: NOW)
    worker = Worker(Journal(path=tmp_path / "cold.db", dsn=""), None, lambda k, d="": d,
                    now_fn=lambda: NOW, entry_option_quotes=quotes, exit_option_quotes=quotes)
    plan = dict(session="2026-12-11", symbol="NVDA", mode="Swing", trigger=100, max_entry=102,
                stop=95, target=110, contracts={"call": dict(code=CODE, expiry="2027-01-15")})
    trigger = NOW - timedelta(minutes=17)
    try:
        result, trade = worker.fill(plan, "Baseline", (trigger, 100, 102, 99, 101),
                                    trigger, NOW, NOW.date(), [], {})
        assert result == "filled" and trade["option_entry"] == 9.4
        assert trade["entry_book"]["source"] == "Schwab"
        assert worker.book.items("OPEN") == [trade]
        client.get.assert_called_once_with("paper_option_quotes", symbol=CODE)
    finally:
        gate.set()
        store.close()


@pytest.mark.parametrize("bad", [
    {"at": NOW - timedelta(seconds=31)}, {"ask_size": 0}, {"bid_size": None},
    {"contract": "AMD270115C00095000"}, {"ask": 8.4},
])
def test_loaded_book_still_needs_valid_exact_quote(bad):
    store = Mock()
    store.get.side_effect = [Feed(loading=True), Feed(book(**bad))]
    quotes = paper_dashboard._swing_quote_reader(None, store, lambda: NOW)
    assert not quotes([CODE], lambda q: entry_quote_usable(q, NOW, NOW - timedelta(minutes=2)))
    assert store.get.call_args.kwargs["paused"] is True


def test_loading_timeout_cannot_reuse_previous_cached_quote(monkeypatch):
    store = Mock()
    store.get.return_value = Feed(book(), loading=True)
    monkeypatch.setattr(paper_dashboard, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 4])))
    quotes = paper_dashboard._swing_quote_reader(None, store, lambda: NOW)
    assert not quotes([CODE], lambda q: True)
    store.get.assert_called_once_with("paper_option_quotes", symbol=CODE)

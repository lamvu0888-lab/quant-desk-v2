"""A closing signal is durable. Only a later regular-session bid may fill it."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import swing_leaps as q
from market_session import calendar, rth_bounds
from research_journal import Journal
from swing_market_data import SwingMarketData
from tradytics_feed import FeedError, Snapshot


def setup_worker(tmp_path, session, final):
    opening, close = rth_bounds(session)
    now = [close + timedelta(minutes=17)]
    journal = Journal(path=tmp_path / "paper.db", dsn="")

    def history(name, *, symbol, session):
        start, end = rth_bounds(session)
        assert name == "history"
        candles = [dict(time_utc=(start + timedelta(minutes=i)).isoformat(), closed=True,
                        open=100, high=110, low=90, close=100, volume=1500)
                   for i in range((end - start) // timedelta(minutes=1))]
        candles[-1]["close"] = final
        return Snapshot({"candles": candles}, dict(source="Schwab", symbol=symbol, session=session), now[0])

    def exit_bid(codes, accept):
        quote = dict(at=now[0], received_at=now[0], bid=8.8, bid_size=2)
        return {code: quote for code in codes if accept(quote)}

    fetch, quotes = Mock(side_effect=history), Mock(side_effect=exit_bid)
    broker = SimpleNamespace(client=SimpleNamespace(get=fetch))
    source = SwingMarketData(None, broker, None, clock=lambda: now[0])
    worker = q.Worker(journal, source, lambda key, default="": default,
                      exit_option_quotes=quotes, now_fn=lambda: now[0])
    # Both books own AMD positions predating the new watchlist.
    for variant in ("Baseline", "News filtered"):
        trade = dict(state="OPEN", id=variant, symbol="AMD", mode="Swing", variant=variant,
                     instrument="option", option_entry=9, option_code="AMD270115C00095000",
                     stop=97, target=105, opened=(opening + timedelta(hours=1)).isoformat(),
                     deadline="2026-12-22")
        worker.book.put(variant, trade)
    return worker, now, fetch, quotes


@pytest.mark.parametrize("session,final,reason", [
    (date(2026, 12, 11), 96, "Invalidated"),
    (date(2026, 11, 27), 106, "Target"),  # Exchange half-day.
])
def test_final_close_persists_signal_but_only_next_regular_bid_fills(tmp_path, session, final, reason):
    worker, now, fetch, quotes = setup_worker(tmp_path, session, final)
    _, close = rth_bounds(session)
    worker.journal.insert("scan", "DESK", q.SCAN, str(session), now[0], {"candidates": []})
    now[0] = close - timedelta(seconds=1)
    worker.poll()
    assert all("exit_signal_at" not in p for p in worker.book.items("OPEN"))
    # Both variants use the same regular-session bid for the day's risk mark.
    assert quotes.call_count == 1
    assert all(p["risk_mark"]["bid"] == 8.8 for p in worker.book.items("OPEN"))
    quotes.reset_mock()
    fetch.reset_mock()
    now[0] = close + timedelta(minutes=17)
    worker.poll()
    now[0] += timedelta(hours=1)
    worker.poll()
    fetch.assert_called_once_with("history", symbol="AMD", session=str(session))
    quotes.assert_not_called()
    active = worker.book.items("OPEN")
    assert len(active) == 2
    assert all(p["exit_signal_at"] == close.isoformat() and p["exit_reason"] == reason
               and "option_exit" not in p for p in active)

    next_open, _ = rth_bounds(calendar().next_session(str(session)).date())
    now[0] = next_open + timedelta(minutes=16)
    worker.poll()
    closed = worker.book.items("CLOSED")
    assert len(closed) == 2
    assert all(p["exit_reason"] == reason and p["option_closed"] == now[0].isoformat()
               and p["option_exit"] == 8.8 for p in closed)


def test_missing_history_retries_independently_and_does_not_block_scan(tmp_path, monkeypatch):
    session = date(2026, 12, 11)
    worker, now, fetch, quotes = setup_worker(tmp_path, session, 100)
    history = fetch.side_effect
    fetch.side_effect = FeedError("UNAVAILABLE", "Calendar tail missing.")
    scan = Mock(return_value={"candidates": []})
    monkeypatch.setattr(q, "scan", scan)
    worker.poll()
    assert q.latest_scan(worker.journal, session) == {"candidates": []}
    now[0] += timedelta(minutes=5)
    worker.poll()
    assert fetch.call_count == 1
    fetch.side_effect = history
    now[0] += timedelta(minutes=15)
    worker.poll()
    now[0] += timedelta(hours=1)
    worker.poll()
    assert fetch.call_count == 2 and scan.call_count == 1
    quotes.assert_not_called()
    assert all("exit_signal_at" not in p for p in worker.book.items("OPEN"))


def test_premarket_recovery_preserves_pending_signal(tmp_path):
    session = date(2026, 12, 11)
    worker, now, fetch, quotes = setup_worker(tmp_path, session, 106)
    worker.journal.insert("scan", "DESK", q.SCAN, str(session), now[0], {"candidates": []})
    earlier = rth_bounds(session)[1] - timedelta(minutes=30)
    pending = worker.book.items("OPEN")[0]
    pending.update(exit_reason="Invalidated", exit_signal_at=earlier.isoformat())
    worker.book.put(pending["id"], pending, "OPEN")
    now[0] = rth_bounds("2026-12-14")[0] - timedelta(minutes=30)
    worker.poll()
    first, second = worker.book.items("OPEN")
    assert first == pending and second["exit_reason"] == "Target"
    fetch.assert_called_once_with("history", symbol="AMD", session=str(session))
    quotes.assert_not_called()

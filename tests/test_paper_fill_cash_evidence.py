from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import paper_engine
from paper_engine import Desk, attempt_entry
from tests.test_ranked_paper_path import START, snap, trade
from tradytics_feed import Feed, FeedError, Snapshot


def attempt(order, feed, now, monkeypatch):
    store = Mock()
    store.get.return_value = feed
    ctx = Desk(order["symbol"], now, None, False, False, None, True, "Schwab", schwab_store=store)
    monkeypatch.setattr(paper_engine, "snapshot_quotes", lambda *_: snap(now))
    attempt_entry(order, ctx, None, False, lambda: now, remaining_risk=100)
    store.get.assert_called_once_with("quote", symbol=order["symbol"], paused=False)


def cash(market, receipt):
    return Feed(Snapshot({"symbol":"SPY", "realtime":True, "price":675., "price_at":market.isoformat()},
                         {"symbol":"SPY", "source":"Schwab"}, receipt))


def test_cash_evidence_uses_actual_receipt_and_replaces_prior_attempt(monkeypatch):
    order = trade()
    order["plan"]["source"] = "Schwab"
    now = START + timedelta(seconds=2)
    pre_alert = START - timedelta(seconds=1)
    attempt(order, cash(pre_alert, now), now, monkeypatch)
    assert order["state"] == "PENDING"
    evidence = order["last_fill_cash"]
    assert evidence["gate"] == "before_required_time" and evidence["feed_issue"] is None
    assert evidence["market_at"] == paper_engine.stamp(pre_alert)
    assert evidence["received_at"] == paper_engine.stamp(now)
    now += timedelta(seconds=1)
    attempt(order, cash(now, now), now, monkeypatch)
    assert order["state"] == "OPEN"
    assert order["last_fill_cash"]["gate"] == "passed"
    assert order["last_fill_cash"]["market_at"] == order["last_fill_cash"]["received_at"] == paper_engine.stamp(now)
    assert order["last_fill_cash"]["required_from"] == paper_engine.stamp(START)


@pytest.mark.parametrize("fault,expected", [
    ("denied", "ACCESS DENIED"), ("stale", "STALE"), ("future receipt", "RECEIPT AFTER SCAN"),
])
def test_cash_failure_explains_verified_gate_without_publishing_raw_errors(monkeypatch, fault, expected):
    order = trade()
    order["plan"]["source"] = "Schwab"
    now = START + timedelta(seconds=3)
    feed = (Feed(error=FeedError("ACCESS DENIED", "secret value")) if fault == "denied" else
            cash(now-timedelta(seconds=31), now) if fault == "stale" else cash(now, now+timedelta(seconds=1)))
    attempt(order, feed, now, monkeypatch)
    evidence = order["last_fill_cash"]
    assert order["state"] == "PENDING" and evidence["gate"] == "no_verified_quote"
    assert evidence["feed_issue"] == expected and evidence["chart_price"] is None
    assert "secret" not in str(evidence)
    if fault == "denied":
        assert evidence["received_at"] is None and evidence["market_at"] is None
    # Terminal poll retains the latest receipt that was actually examined.
    attempt_entry(order, Desk("SPY", START+timedelta(seconds=90), None, False, False, None, True, "Schwab"),
                  None, False)
    assert order["state"] == "SKIPPED" and order["last_fill_cash"] == evidence


def test_other_books_keep_existing_output(monkeypatch):
    order = trade()
    order.update(track=paper_engine.SHADOW)
    order["plan"]["source"] = "Schwab"
    now = START + timedelta(seconds=1)
    attempt(order, cash(START-timedelta(seconds=2), now), now, monkeypatch)
    assert order["state"] == "PENDING" and "last_fill_cash" not in order


@pytest.mark.parametrize("source", ["Webull", "Tradytics"])
@pytest.mark.parametrize("age,delay,price,expected", [
    (133, 0, 675., "STALE"),
    (133, 15, 675., "DELAYED"),
    (None, 0, 675., "NO QUOTE"),
    (0, 0, None, "UNVERIFIED"),
    (41, 0, 675., None),
])
def test_provider_cash_rejections_use_market_time(source, age, delay, price, expected):
    order = trade()
    order["plan"]["source"] = source
    now = START + timedelta(seconds=3)
    market_at = now - timedelta(seconds=age) if age is not None else None
    clock = market_at.isoformat() if market_at else None
    meta = {"symbol": "SPY", "source": source}
    if source == "Webull":
        quote = {"ticker": "SPY", "price_time_utc": clock, "last_price": price, "delay_minutes": delay}
        feed = Feed(Snapshot(quote, meta, now))
        settings = SimpleNamespace(endpoint="api.webull.com", quote_max_age=40)
        ctx = Desk("SPY", now, None, False, False, None, True, source,
                   webull_store=SimpleNamespace(settings=settings), webull_prices={"quote": feed})
    else:
        quote = {"symbol": "SPY", "price_at": clock, "price": price, "delay_minutes": delay}
        store = Mock()
        store.get.return_value = Feed(Snapshot([quote], meta, now))
        ctx = Desk("SPY", now, store, False, False, None, True, source)
    attempt_entry(order, ctx, None, False)
    evidence = order["last_fill_cash"]
    if age == 41 and source == "Webull":
        expected = "STALE"
    assert evidence["feed_issue"] == expected
    assert evidence["market_at"] == (paper_engine.stamp(market_at) if market_at else None)
    assert evidence["received_at"] == paper_engine.stamp(now)
    assert evidence["gate"] == ("no_verified_quote" if expected else "before_required_time")
    assert order["state"] == "PENDING"
    if source == "Tradytics":
        store.get.assert_called_once_with("quotes", paused=False, symbol="SPY", limit=10)


@pytest.mark.parametrize("case,expected", [("fresh", "OPEN"), ("before alert", "PENDING"),
                                          ("invalidated cache", "PENDING"), ("old option", "PENDING")])
def test_spx_fill_poll_during_refresh_cooldown(monkeypatch, case, expected):
    order = trade()
    now = START + timedelta(seconds=2)
    event = START - timedelta(seconds=1) if case == "before alert" else now
    order["symbol"] = "SPX"
    order["plan"]["source"] = "Schwab"
    rank = order["plan"]["contract_recommendation"]
    code = "SPXW261116C00675000"
    rank["symbol"] = "SPX"
    rank["selected"].update(symbol="SPX", contract=code)
    row = dict(symbol="SPX", provider_symbol="$SPX", asset_type="INDEX", price=675.,
               price_at=event.isoformat(), realtime=True)
    feed = Feed(Snapshot(row, {"symbol":"SPX", "source":"Schwab"}, now),
                FeedError("COOLDOWN", "rate limited"), cooldown_after_success=case != "invalidated cache")
    store = Mock()
    store.get.return_value = feed
    ctx = Desk("SPX", now, None, False, False, None, True, "Schwab", schwab_store=store)
    option_at = START - timedelta(seconds=1) if case == "old option" else now
    book = next(iter(snap(option_at).values()))
    monkeypatch.setattr(paper_engine, "snapshot_quotes", lambda *_: {code:book})
    attempt_entry(order, ctx, None, False, lambda: now, remaining_risk=100)
    assert order["state"] == expected
    assert store.get.call_args_list[0].args == ("quote",)
    if case == "old option":
        assert store.get.call_args_list[-1].args == ("paper_option_quotes",)
    else:
        store.get.assert_called_once_with("quote", symbol="SPX", paused=False)
    if case == "fresh":
        assert order["contract"] == code and order["entry_ask"] == book["ask"]
        assert order["last_fill_cash"]["cooldown_cache_used"] is True

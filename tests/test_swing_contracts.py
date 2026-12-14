"""Closing research and next-session broker discovery without credentials or I/O."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from schwab_feed import SchwabMarketData
from swing_contracts import research_calls
from swing_leaps import option_ideas
from tradytics_feed import Feed, FeedError, Snapshot

DAY = date(2026, 12, 11)
CLOSE = datetime(2026, 12, 11, 21, tzinfo=timezone.utc)
NOW = CLOSE + timedelta(minutes=15)
SHORT, LONG = "2027-01-15", "2028-01-21"


def code(expiry):
    return "NVDA" + date.fromisoformat(expiry).strftime("%y%m%d") + "C00095000"


def broker(monkeypatch, **changes):
    # Exercise the same Schwab response normalizer as the worker.
    monkeypatch.setattr("contract_sources.datetime", SimpleNamespace(now=lambda tz: NOW))

    def read(path, params):
        assert params["symbol"] == "NVDA"
        if path == "/expirationchain":
            return {"symbol": "NVDA", "expirationList": [
                {"expirationDate": d} for d in ["2026-12-18", SHORT, LONG, "2029-06-15"]]}
        assert path == "/chains" and params["contractType"] == "CALL"
        expiry = params["fromDate"]
        assert params["toDate"] == expiry
        raw = dict(symbol=code(expiry), putCall="CALL", expirationDate=expiry, multiplier=100,
                   nonStandard=False, strikePrice=95, bid=8.8, ask=9, delta=.72,
                   openInterest=400, quoteTimeInLong=int(CLOSE.timestamp()*1000), volatility=35)
        raw.update(changes)
        return {"status": "SUCCESS", "symbol": "NVDA", "isDelayed": False,
                "callExpDateMap": {expiry + ":35": {"95": [raw]}}}

    client = SchwabMarketData(None)
    client._get = Mock(side_effect=read)
    return SimpleNamespace(client=client)


def webull(at=CLOSE, receipt=NOW, meta=None, **overrides):
    row = dict(contract=code(SHORT), type="call", expiry=SHORT, symbol="NVDA", standard=True,
               strike=95, multiplier=100, updated_at=at.isoformat(), bid=8.8, ask=9,
               open_interest=400, delta=.72, delay_minutes=0)
    row.update(overrides)
    info = dict(source="Webull", symbol="NVDA", expiry=SHORT, delay_minutes=0)
    return Feed(Snapshot([row], {**info, **(meta or {})}, receipt))


def listings(receipt=NOW):
    return SimpleNamespace(get=Mock(return_value=Snapshot([{"expiry": SHORT}], {"symbol": "NVDA"}, receipt)))


@pytest.mark.parametrize("mode,expiry", [("Swing", SHORT), ("LEAPS", LONG)])
def test_close_reads_listed_horizon_and_uses_existing_call_rules(monkeypatch, mode, expiry):
    store = broker(monkeypatch)
    rows = research_calls(store, None, "NVDA", DAY, 100., mode, now=lambda: NOW)
    assert store.client._get.call_count == 2
    assert len(rows) == 1 and rows[0]["source"] == "Schwab"
    assert rows[0]["received_at"] == NOW.isoformat()
    assert rows[0]["updated_at"] == CLOSE.isoformat()
    idea = option_ideas(rows, "NVDA", DAY, 100., mode)["call"]
    assert idea["code"] == code(expiry) and idea["iv"] == pytest.approx(.35)


def test_checked_webull_fallback_uses_shared_store_and_does_not_poll_provider(monkeypatch):
    store = broker(monkeypatch, nonStandard=True)
    alternate = SimpleNamespace(options=Mock(side_effect=[Feed(loading=True), webull()]))
    rows = research_calls(store, alternate, "NVDA", DAY, 100., "Swing", now=NOW)
    assert rows[0]["source"] == "Webull"
    assert alternate.options.call_count == 2
    assert alternate.options.call_args.kwargs["paused"] is True


def test_webull_only_uses_supported_date_lookup_and_intraday_clock():
    now = CLOSE - timedelta(hours=5)
    listing = listings(now)
    alternate = SimpleNamespace(options=Mock(return_value=webull(now, now)))
    rows = research_calls(None, alternate, "NVDA", DAY, 100., "Swing", now=now, listings=listing)
    listing.get.assert_called_once_with("expirations", symbol="NVDA")
    assert [row["contract"] for row in rows] == [code(SHORT)]


@pytest.mark.parametrize("changes", [
    {"contract": "AMD270115C00095000"}, {"contract": "NVDA270115P00095000"}, {"strike": 97},
    {"expiry": LONG}, {"symbol": "AAPL"}, {"type": "put"}, {"multiplier": 10}, {"adjusted": True},
    {"standard": False}, {"bid": 10}, {"updated_at": None}, {"source": "Schwab"}, {"delay_minutes": 5},
    {"meta": {"source": "Preview"}}, {"meta": {"delay_minutes": 15}}, {"meta": {"sandbox": True}},
    {"meta": {"delay_minutes": None}, "delay_minutes": None}, {"at": CLOSE - timedelta(days=1)},
    {"at": CLOSE - timedelta(minutes=3)}, {"at": NOW + timedelta(seconds=1)},
    {"receipt": NOW + timedelta(seconds=1)}, {"receipt": CLOSE - timedelta(seconds=1)},
])
def test_bad_series_or_quote_cannot_be_a_research_call(changes):
    alternate = SimpleNamespace(options=Mock(return_value=webull(**changes)))
    with pytest.raises(FeedError):
        research_calls(None, alternate, "NVDA", DAY, 100., "Swing", now=NOW, listings=listings())


@pytest.mark.parametrize("changes", [{"openInterest": 49}, {"delta": .3}, {"bid": 7}])
def test_existing_research_limits_still_apply(monkeypatch, changes):
    rows = research_calls(broker(monkeypatch, **changes), None, "NVDA", DAY, 100., "Swing", now=NOW)
    assert not option_ideas(rows, "NVDA", DAY, 100., "Swing")


def test_unsupported_symbol_or_missing_brokers_no_calls():
    client = Mock()
    with pytest.raises(FeedError):
        research_calls(None, None, "NVDA", DAY, 100., "Swing", now=NOW, listings=client)
    with pytest.raises(FeedError):
        research_calls(None, client, "/MES", DAY, 100., "Swing", now=NOW, listings=client)
    assert not client.mock_calls


@pytest.mark.parametrize("mode,expiry", [("Swing", SHORT), ("LEAPS", LONG)])
def test_research_to_temporary_ledger_requires_independent_next_day_book(tmp_path, monkeypatch, mode, expiry):
    from paper_engine import executable_quotes
    from research_journal import Journal
    from swing_leaps import Worker, option_research
    from swing_market_data import SwingMarketData

    source = broker(monkeypatch)
    client = SwingMarketData(Mock(), source, None, clock=lambda: NOW)
    ideas = option_research(client, "NVDA", DAY, 100., mode)
    assert ideas["call"]["ask"] == 9
    plan = dict(mode=mode, symbol="NVDA", session=str(DAY), contracts=ideas, contract_status="available",
                stop=95, target=110, trigger=100, max_entry=102)
    trigger = datetime(2026, 12, 14, 15, tzinfo=timezone.utc)
    moment = trigger + timedelta(minutes=17)
    entry = (trigger, 100, 102, 99.9, 101)
    source.get = Mock()
    worker = Worker(Journal(path=tmp_path/"ledger.db", dsn=""), client, lambda k, d="": d,
                    now_fn=lambda: moment,
                    entry_option_quotes=lambda codes, accept: executable_quotes(
                        None, source, codes, lambda: moment, accept=accept))

    def submit(quote_at):
        book = dict(contract=code(expiry), at=quote_at, bid=9.2, ask=9.4, bid_size=2, ask_size=1)
        source.get.return_value = Feed(Snapshot([book], dict(source="Schwab", delay_minutes=0), moment))
        return worker.fill(plan, "Baseline", entry, trigger, moment, moment.date(), [], {})

    assert submit(CLOSE)[1] is None and not worker.book.items("OPEN")
    assert submit(moment)[0] == "filled"
    trade, = worker.book.items("OPEN")
    assert trade["paper_only"] and trade["option_code"] == code(expiry)
    assert trade["option_entry"] == 9.4 and trade["option_debit"] == 940.65
    assert trade["option_opened"] == moment.isoformat()

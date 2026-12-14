from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import paper_abc_scheduler as scheduler
from data_utils import DataError
from market_session import rth_bounds
from paper_watchlist import PaperWatchlist
from research_journal import Journal
from schwab_feed import cadence
from settings import Settings
from terminal_views import Desk
from tradytics_feed import Feed, Snapshot
from webull_feed import WebullFeedStore

NOW = datetime(2026, 12, 8, 17, 0, 4, tzinfo=timezone.utc)
DAY = NOW.date().isoformat()


@pytest.mark.parametrize("symbol,root,spot", [("SPY", "SPY", 720), ("QQQ", "QQQ", 650), ("SPX", "SPXW", 7250)])
def test_discovery_scopes_every_page_to_exact_expiry(symbol, root, spot):
    code = f"{root}261208C{spot*1000:08d}"
    contract = dict(symbol=code, underlying_symbol=symbol, def_type="STANDARD", multiplier=100)
    calls = []
    def listing(label, method, **params):
        calls.append(params)
        # Simulate a server whose unbounded date filter overwhelms the four-page limit.
        if params.get("end_date") != DAY:
            return {"data":[dict(contract, symbol=code.replace("261208", "261211"))],
                    "pagination_key": str(len(calls))}
        if params["pagination_key"] is None:
            return {"data":[contract], "pagination_key":"next"}
        return {"data":[contract]}
    api = SimpleNamespace(data=SimpleNamespace(instrument=SimpleNamespace(list_option_contracts=object())))
    store = WebullFeedStore(Settings(), adapter_factory=lambda: api)
    store._option_request = listing
    try:
        found = store._discover((symbol,DAY),root,spot)
        assert list(found) == [code]
        assert len(calls) == 2
        assert all(call["start_date"] == call["end_date"] == DAY for call in calls)
        assert store._discover((symbol,DAY),root,spot) is found
        assert len(calls) == 2
    finally:
        store.close()


def test_schwab_history_refresh_tracks_close_and_retries_lag():
    def snapshot(seconds):
        at = NOW.replace(second=0)+timedelta(seconds=seconds)
        data = {"candles":[{"time_utc":(NOW.replace(second=0)-timedelta(minutes=1)).isoformat()}]}
        return Snapshot(data,{},at)
    assert cadence("history",snapshot(4)) == 57.5
    assert cadence("history",snapshot(59)) == 3
    assert cadence("history",snapshot(63)) == 3
    # Dated historical inputs keep their existing cache duration.
    dated = Snapshot(snapshot(4).data,{"session":DAY},NOW)
    assert cadence("history",dated) == 300
    assert cadence("quote",snapshot(4)) == 5


def watchlist(tmp_path, symbols=("SPX", "SPY", "QQQ")):
    journal = Journal(tmp_path/"permissions",dsn="")
    source = Mock()
    source.watchlist.return_value = ({"enabled":True, "symbols":list(symbols), "features":{s:["monitor","paper"] for s in symbols}}, "a"*40)
    watch = PaperWatchlist(journal, source)
    watch.refresh(lambda: NOW)
    assert watch.ready()
    return watch


def listing(symbol):
    return Feed(Snapshot([{"symbol":symbol, "expiry":day} for day in (DAY,"2026-12-09","2026-12-10")],
                         {"symbol":symbol}, NOW))


def test_warm_inputs_batch_quotes_bound_expiries_and_reuse_paused_listing(tmp_path, monkeypatch):
    watch = watchlist(tmp_path)
    webull, schwab, tradytics = Mock(), Mock(), Mock()
    webull.prices.return_value = {"SPY": {}, "QQQ": {}}
    schwab.get.side_effect = lambda name, **kw: listing(kw["symbol"]) if name == "option_expirations" else Feed()
    tradytics.get.side_effect = lambda name, **kw: listing(kw["symbol"])
    monkeypatch.setattr(scheduler, "Desk", lambda *a, **kw: SimpleNamespace(chart_quote={"price":100}))
    scheduler.warm_paper_inputs(watch,webull,schwab,tradytics,NOW)
    assert set(webull.prices.call_args.args[0]) == {"SPY","QQQ"}
    assert all(call.kwargs["paused"] is True for call in tradytics.get.call_args_list)
    chains = [call for call in schwab.get.call_args_list if call.args == ("option_chain",)]
    assert len(chains) == 12
    assert {call.kwargs["expiry"] for call in chains} == {DAY,"2026-12-09"}
    assert {call.kwargs["right"] for call in chains} == {"call","put"}
    assert webull.options.call_count == 6


def test_permission_revocation_stops_followup_cache_reads(tmp_path):
    watch = watchlist(tmp_path, ("SPY",))
    webull, schwab, tradytics = Mock(), Mock(), Mock()
    def revoked(*args, **kwargs):
        watch.snapshot = None
        return {"SPY":{}}
    webull.prices.side_effect = revoked
    scheduler.warm_paper_inputs(watch,webull,schwab,tradytics,NOW)
    schwab.get.assert_not_called()
    tradytics.get.assert_not_called()
    webull.options.assert_not_called()


def test_futures_stream_requires_current_spx_paper_grant_and_open_session(tmp_path):
    watch = watchlist(tmp_path, ("SPX",))
    schwab = Mock()
    schwab.paper_stream = Mock()
    schwab.get.return_value = Feed()
    scheduler.warm_paper_inputs(watch, None, schwab, None, rth_bounds(NOW.date())[1])
    schwab.paper_stream.start.assert_not_called()
    scheduler.warm_paper_inputs(watch, None, schwab, None, NOW)
    start = schwab.paper_stream.start
    start.assert_called_once()
    session, authorized = start.call_args.args
    assert str(session) == DAY and authorized()
    watch.snapshot = None
    assert not authorized()
    scheduler.warm_paper_inputs(watch, None, schwab, None, NOW)
    start.assert_called_once()


def test_provider_failure_keeps_other_broker_warm(tmp_path, monkeypatch):
    watch = watchlist(tmp_path, ("SPY",))
    webull, schwab = Mock(), Mock()
    webull.prices.side_effect = DataError("unavailable")
    schwab.get.side_effect = lambda name, **kw: listing(kw["symbol"]) if name == "option_expirations" else Feed()
    monkeypatch.setattr(scheduler, "Desk", lambda *a, **kw: SimpleNamespace(chart_quote=None))
    scheduler.warm_paper_inputs(watch,webull,schwab,None,NOW)
    assert any(c.args == ("history",) for c in schwab.get.call_args_list)
    assert len([c for c in schwab.get.call_args_list if c.args == ("option_chain",)]) == 4


def test_no_warm_requests_outside_session_or_without_paper_permission(tmp_path):
    watch = watchlist(tmp_path, ("SPY",))
    webull, schwab = Mock(), Mock()
    scheduler.warm_paper_inputs(watch,webull,schwab,None,rth_bounds(NOW.date())[1])
    webull.prices.assert_not_called()
    schwab.get.assert_not_called()
    watch.snapshot.grants["paper"] = []
    scheduler.warm_paper_inputs(watch,webull,schwab,None,NOW)
    webull.prices.assert_not_called()
    schwab.get.assert_not_called()


def test_valid_lagging_secondary_survives_invalid_preferred_cache(monkeypatch):
    webull = Mock()
    webull.prices.return_value = {"SPY":{}}
    ctx = Desk("SPY",NOW,None,False,False,0,True,"Webull",webull_store=webull,schwab_store=Mock())
    close = NOW.replace(second=0)-timedelta(minutes=1)
    monkeypatch.setattr(scheduler,"read_price",lambda ctx: {"minute_close":close})
    def gate(ctx, pair):
        return {"source":ctx.price_provider,
                "reasons":["Unverified cash quote"] if ctx.price_provider=="Webull" else [],
                "quote_state":"STALE" if ctx.price_provider=="Webull" else "READY",
                "candle_state":"READY" if ctx.price_provider=="Webull" else "LAGGING"}
    monkeypatch.setattr(scheduler,"_cash_gate",gate)
    selected, pair, attempts = scheduler._pick_pair(ctx,"Auto",lambda: NOW,pause=lambda delay: None)
    assert selected.price_provider == "Schwab"
    assert pair["minute_close"] == close

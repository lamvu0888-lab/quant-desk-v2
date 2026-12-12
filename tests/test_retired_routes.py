"""The live route catalog must never advertise or poll removed data products."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from contract_sources import contract_chain
from terminal_demo import DEMO_AT, DemoStore
from terminal_views import Desk, route_price
from tradytics_feed import ENDPOINTS, Feed, FeedError, FeedStore, Snapshot, TradyticsClient

RETIRED = {"quotes", "bars", "chain", "dark_prints"}


def desk(symbol="SPY"):
    # Check the dispatch boundary in addition to the HTTP boundary.
    source = SimpleNamespace(client=SimpleNamespace(endpoints=ENDPOINTS), get=Mock(return_value=Feed()))
    return Desk(symbol, DEMO_AT, source, False, False, 0, True)


def test_retired_endpoints_fail_locally_before_queue_or_transport():
    transport = Mock(side_effect=AssertionError("No HTTP calls allowed"))
    client = TradyticsClient("fake", transport=transport)
    store = FeedStore(client)
    try:
        for name in RETIRED:
            assert name not in ENDPOINTS
            with pytest.raises(FeedError):
                client.get(name)
            feed = store.get(name)
            assert feed.error and not feed.loading
        assert client.budget()["calls_last_minute"] == 0
        transport.assert_not_called()
    finally:
        store.close()


@pytest.mark.parametrize("symbol", ["SPY", "QQQ"])
def test_missing_cash_and_chain_fail_closed_without_retired_request(symbol):
    ctx = desk(symbol)
    assert not ctx.quote() and ctx.quote_feed().error
    assert not ctx.history()[0] and ctx.history()[1].error
    assert ctx.option_chain(ctx.expiry, provider="Tradytics")[0].error
    assert contract_chain(ctx, ctx.expiry, "call")[0].error
    primary = replace(ctx, price_provider="Webull")
    actual, prices = route_price(primary, "Auto")
    assert actual is primary and not prices["bars_ready"]
    ctx.store.get.assert_not_called()


def test_index_reference_without_cash_candles_is_not_an_executable_pair():
    ctx = desk("SPX")
    ctx.store.get.return_value = Feed(Snapshot([{"symbol": "SPX", "price": 7100,
        "price_at": ctx.now.isoformat()}], {}, ctx.now))
    assert ctx.quote()["price"] == 7100
    assert not route_price(ctx, "Auto")[1]["bars_ready"]
    ctx.store.get.assert_called_once_with("indices", paused=False)


def test_schwab_supplements_history_for_display_only():
    ctx = desk("SPX")
    ctx.price_provider = "Webull"
    candles = [{"time_utc": (ctx.now - timedelta(minutes=2)).isoformat()}]
    feed = Feed(Snapshot({"candles": candles}, {"source": "Schwab", "symbol": "SPY"}, ctx.now))
    ctx.schwab_store = Mock()
    ctx.schwab_store.get.return_value = feed
    assert ctx.history(symbol="SPY") == (candles, feed)
    ctx.schwab_store.get.assert_called_once_with("history", symbol="SPY", paused=False)
    assert not ctx.history()[0]
    ctx.schwab_store.get.reset_mock()
    ctx.history(daily=True)
    ctx.schwab_store.get.assert_called_once_with("daily", symbol="SPX", paused=False)
    ctx.store.get.assert_not_called()


def test_session_dark_flow_excludes_foreign_partial_duplicate_and_mixed_venue_rows():
    ctx = desk()
    now = ctx.now.replace(minute=16, second=0)
    def row(minute, **extra):
        return dict({"time": now.replace(minute=minute).isoformat(), "date": str(ctx.session),
                     "dark_prints": 9, "dark_notional_usd": 12_000_000, "net_notional_usd": -3_000_000}, **extra)
    data = [row(0), row(5), row(5), row(10), row(15), row(2), row(0, symbol="QQQ"),
            row(0, date="2026-11-05"), row(10, exchange_notional_usd=12345)]
    ctx.store.get.return_value = Feed(Snapshot(data, {"symbol": "SPY"}, now))
    flow = ctx.dark_flow()
    assert ENDPOINTS["dark_flow"].path == "/darkpool/flow"
    ctx.store.get.assert_called_once_with("dark_flow", symbol="SPY", date=str(ctx.session),
                                         interval="5m", venue="dark_pool", min_notional=1_000_000, paused=False)
    assert [r["time"] for r in flow.rows] == [row(0)["time"], row(10)["time"]]
    assert all(r["net_notional_usd"] == -3_000_000 for r in flow.rows)
    from terminal_data import status
    label, stamp = status("dark_flow", flow, ctx.now, ctx.ticker)
    assert label == "RECENT" and "12:15:00 PM" in stamp
    # A snapshot retrieved while the bin was forming cannot later complete itself.
    ctx.store.get.return_value = Feed(Snapshot([row(10)], {}, now - timedelta(minutes=2)))
    assert not ctx.dark_flow().rows
    for meta in [{"symbol": "QQQ"}, {"interval": "15m"}, {"venue": "all"},
                 {"delayed": True}, {"stale": True}, {"delay_minutes": 15}]:
        ctx.store.get.return_value = Feed(Snapshot([row(0)], meta, now))
        assert not ctx.dark_flow().rows
    ctx.store.get.return_value = Feed(Snapshot([row(0)], {}, ctx.now + timedelta(seconds=1)))
    assert not ctx.dark_flow().rows
    assert not desk("SPX").dark_flow().rows


def test_preview_preserves_illustrative_prices_and_uses_block_totals_only():
    ctx = Desk("SPY", DEMO_AT, DemoStore("SPY"), True, False, 0, False)
    assert ctx.quote() and ctx.history()[0] and ctx.option_chain(ctx.expiry)[0].rows
    rows = ctx.dark_flow().rows
    assert rows and all(r["dark_prints"] > 1 and not {"price","strike","size"}.intersection(r) for r in rows)


def test_live_dashboard_uses_aggregate_scope_and_preserves_http_clock(monkeypatch):
    from streamlit.testing.v1 import AppTest
    import terminal_views

    ctx = desk()
    ctx.store.client.budget = lambda: {"calls_last_minute": 1, "local_limit": 150, "cooldown_seconds": 0}
    def dispatch(name, **params):
        assert name not in RETIRED
        if name == "dark_flow":
            start = DEMO_AT.replace(minute=10, second=0)
            return Feed(Snapshot([dict(time=start.isoformat(), dark_prints=7, dark_notional_usd=54e6,
                                       exchange_notional_usd=0, net_notional_usd=-1e6)],
                                 {"http_ms": 118.3, "shared_hit": True}, DEMO_AT - timedelta(seconds=3)))
        return Feed()
    ctx.store.get.side_effect = dispatch
    monkeypatch.setattr(terminal_views, "route_fixture", ctx, raising=False)
    app = AppTest.from_string("""
from terminal_views import route_fixture, health_page, dark_pool
health_page(route_fixture)
dark_pool(route_fixture)
""", default_timeout=20).run()
    assert not app.exception
    health = next(d.value for d in app.dataframe if "Dataset" in d.value)
    row = health[health["Dataset"] == "Dark-pool aggregates"].iloc[0]
    assert row["HTTP (ms)"] == 118.3 and row["Shared hit"] and row["Source age (s)"] == 80
    blocks = next(d.value for d in app.dataframe if "Blocks" in d.value)
    assert blocks.iloc[0]["Blocks"] == 7 and blocks.iloc[0]["Inferred net"] == -1e6
    assert not {"Price", "Shares"}.intersection(blocks.columns)


def test_positioning_schwab_quote_uses_exact_scope_without_tradytics_or_preview(monkeypatch):
    from streamlit.testing.v1 import AppTest
    import terminal_views
    from tests.test_contract_sources import chain_feed, NOW, EXP

    ctx = desk("SPX")
    ctx.now = NOW
    ctx.schwab_store = Mock()
    ctx.schwab_store.get.return_value = chain_feed()
    monkeypatch.setattr(terminal_views, "route_fixture", ctx, raising=False)
    app = AppTest.from_string("""
from terminal_views import route_fixture, chain_panel
chain_panel(route_fixture)
""", default_timeout=20).run()
    assert not app.exception
    assert app.dataframe[0].value.iloc[0]["Contract"] == "SPXW261127C07000000"
    assert any("Schwab" in c.value for c in app.caption)
    ctx.schwab_store.get.assert_called_once_with("option_chain", symbol="SPX", expiry=EXP, right="call", paused=False)
    ctx.store.get.assert_not_called()


def test_single_strike_shows_book_age_spread_size_and_preserves_unknown_sizes():
    from contract_workspace import book_details
    row = {"updated_at": (DEMO_AT - timedelta(seconds=8)).isoformat(),
           "bid": 1.90, "ask": 2.10, "bid_size": 10, "ask_size": 0}
    assert book_details(row, DEMO_AT) == "Quote age 8s · Spread 10.0% · Bid size 10 · Ask size 0"
    unavailable = book_details({"bid_size": -2, "ask_size": 1.2}, DEMO_AT)
    assert unavailable == "Quote age — · Spread Unavailable · Bid size Unavailable · Ask size Unavailable"


def test_display_falls_back_to_an_on_time_schwab_book_only():
    from tests.test_contract_recommendation import NOW, quote_feed
    from decision_flow import schwab_review_chain
    ctx = replace(desk(), now=NOW, schwab_store=Mock())
    good = quote_feed(0, ctx, "put", source="Schwab")
    ctx.schwab_store.get.return_value = good
    assert schwab_review_chain(ctx, -1).snapshot == good.snapshot
    ctx.schwab_store.get.assert_called_once_with("option_chain", symbol="SPY", right="put",
                                               expiry=NOW.date().isoformat(), paused=False)
    for wrong in (replace(good.snapshot, received_at=NOW+timedelta(seconds=1)),
                  replace(good.snapshot, meta={**good.snapshot.meta,"source":"Webull"}),
                  replace(good.snapshot, meta={**good.snapshot.meta,"sandbox":True})):
        ctx.schwab_store.get.return_value = Feed(wrong)
        assert not schwab_review_chain(ctx, -1).rows

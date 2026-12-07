"""Offline provider-shaped fixtures for the cash observation and paper-fill boundary."""
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from cash_pair import first_cash_gap
from paper_abc_scheduler import _cash_gate
from paper_engine import attempt_entry
from schwab_feed import SchwabMarketData
from settings import Settings
from terminal_views import Desk, read_price, route_price
from tests.test_ranked_paper_path import START, desk, trade
from tests.test_spx_planner import MIN, RTH, Webull, pair
from tradytics_feed import Feed, FeedError, Snapshot
from webull_feed import WebullFeedStore, webull_price_quality

SECOND = timedelta(seconds=1)


def spx_desk(data, *, broker=None):
    web = Webull()
    web.prices = Mock(return_value={"SPX": data})
    return Desk("SPX", RTH, None, False, False, 0, True, "Schwab" if broker else "Webull",
                webull_store=web, schwab_store=broker, webull_prices=data)


def test_monitor_auto_routes_entire_cash_pair_when_quote_precedes_exact_close():
    # The stale-as-of-setup quote is fresh by the broker's wall-clock age test.
    at = RTH.replace(second=0) - SECOND
    schwab = Mock()
    schwab.get.side_effect = lambda name, **kw: (
        Feed(Snapshot({"symbol": "SPX", "realtime": True, "price_at": at.isoformat(), "price": 900},
                      {"source": "Schwab", "symbol": "SPX"}, RTH))
        if name == "quote" else pair(RTH)["history"])
    ctx = spx_desk(pair(RTH), broker=schwab)
    observed = _cash_gate(ctx, read_price(ctx))
    assert observed["quote_state"] == "QUOTE BEHIND SETUP"
    assert observed["setup_lag_seconds"] == 1 and observed["quote_at"] < observed["setup_close"]
    assert observed["quote_received_at"] == observed["observed_at"] == RTH.isoformat()
    assert observed["candle_state"] == "READY" and observed["reasons"]
    alternate, data = route_price(ctx, "Auto")
    assert alternate.price_provider == "Webull" and alternate.chart_quote["price"] == 101
    assert data["bars"] is alternate.webull_prices["history"] and not _cash_gate(alternate, data)["reasons"]


@pytest.mark.parametrize(("failure", "key", "state"), [
    ("gap", "candle_state", "BAR GAP"), ("stale", "quote_state", "STALE"),
    ("receipt", "quote_state", "RECEIPT AFTER SCAN"), ("skew", "quote_state", "CLOCK SKEW"),
    ("denied", "quote_state", "ACCESS DENIED"), ("auth", "quote_state", "AUTH REQUIRED"),
    ("contract", "candle_state", "SYMBOL MISMATCH"), ("proxy", "candle_state", "SOURCE MISMATCH"),
    ("no entitlement", "candle_state", "ENTITLEMENT UNKNOWN"),
])
def test_health_keeps_access_latency_missing_bars_and_source_separate(failure, key, state):
    data = pair(RTH, lag=40 if failure == "stale" else 0)
    q, h = data["quote"], data["history"]
    if failure == "gap":
        h.obj["candles"].pop(-3)
    elif failure in {"receipt", "skew"}:
        data["quote"] = Feed(Snapshot(q.obj, q.snapshot.meta, RTH + (SECOND if failure == "receipt" else -SECOND)))
    elif failure in {"denied", "auth"}:
        data["quote"] = Feed(q.snapshot, FeedError("WEBULL UNAVAILABLE",
                                  "Webull API HTTP 403 (MARKET_DATA_NOT_SUBSCRIBED)" if failure == "denied"
                                  else "Webull API token authorization is incomplete or expired"))
    elif failure == "contract":
        h.snapshot.meta["symbol"] = "ESZ6"
    elif failure == "proxy":
        h.snapshot.meta["source"] = "CME futures"
    elif failure == "no entitlement":
        h.obj["delay_minutes"] = None
    ctx = spx_desk(data)
    result = _cash_gate(ctx, read_price(ctx))
    assert result[key] == state and result["reasons"]
    if failure == "gap":
        assert result["contiguous_1m"] == 2
        assert result["latest_5m_close"] < result["expected_5m_close"]
    if failure in {"receipt", "skew"}:
        assert result["quote_received_at"] != result["observed_at"]
    if failure in {"denied", "auth"}:
        assert result["candle_state"] == "READY"


def test_tolerated_trailing_candle_lag_is_visible_without_becoming_an_interior_gap():
    data = pair(RTH)
    history = data["history"].obj
    history["candles"].pop()
    history["last_bar_utc"] = history["candles"][-1]["time_utc"]
    ctx = spx_desk(data)
    gate = _cash_gate(ctx, read_price(ctx))
    assert gate["expected_minute_close"] == RTH.replace(second=0).isoformat()
    assert gate["minute_close"] < gate["expected_minute_close"]
    assert gate["candle_state"] == "LAGGING" and not gate["reasons"]


def test_schwab_repairs_gap_and_excludes_bar_forming_at_request_start(monkeypatch):
    before = RTH.replace(second=59)
    received = before + 2*SECOND
    times = iter([before, received, before, received])
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(times)
    monkeypatch.setattr("schwab_feed.datetime", Clock)
    client = SchwabMarketData(None)
    latest = before.replace(second=0)
    opened = latest - 50*MIN
    missing = latest - 21*MIN
    def bar(at):
        return {"datetime": int(at.timestamp()*1000), "open": 100, "high": 101, "low": 99, "close": 100}
    stamps = [opened+i*MIN for i in range(51)]
    client._get = Mock(side_effect=[{"symbol": "$SPX", "candles": [bar(t) for t in stamps if t != missing]},
                                    {"symbol": "$SPX", "candles": [bar(missing), bar(latest)]}])
    first = client.get("history", symbol="SPX")
    assert first_cash_gap(first.data["candles"], opened, latest) == missing
    second = client.get("history", symbol="SPX")
    assert client._get.call_args.args[1]["startDate"] == int(missing.timestamp()*1000)
    assert first_cash_gap(second.data["candles"], opened, latest) is None
    assert second.received_at == received and second.data["candles"][-1]["time_utc"] == (latest-MIN).isoformat()


def test_webull_index_requires_identified_history_and_current_actual_index_price(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return RTH
    monkeypatch.setattr("webull_feed.datetime", Clock)
    client = Mock()
    client.history_batch.return_value = {"delay_minutes": 0, "result": [
        {"time": (RTH.replace(second=0)-MIN).isoformat(), "open": 100, "close": 100, "high": 101, "low": 99}]}
    store = WebullFeedStore(Settings(), adapter_factory=lambda: client)
    try:
        request = store._read_prices("history", "US_INDEX", {"SPX": {}})
        assert isinstance(request["SPX"], FeedError)
    finally:
        store.close()
    data = pair(RTH, lag=65)
    data["quote"].obj.update(midpoint=999, quote_time_utc=RTH.isoformat())
    quality = webull_price_quality(data["quote"], data["history"], Settings(), RTH, ticker="SPX")
    assert not quality["quote_ready"] and quality["price"] == 101


@pytest.mark.parametrize("fault", ["pre-alert", "different provider", "different ticker"])
def test_new_paper_position_needs_post_decision_cash_from_originating_source(monkeypatch, fault):
    now = START + 3*SECOND
    order = trade()
    order["plan"]["source"] = "Schwab"
    ctx = desk(now)
    ctx.price_provider = "Schwab"
    ctx.chart_quote["source"] = "Schwab"
    if fault == "pre-alert":
        ctx.chart_quote["at"] = START - SECOND
    elif fault == "different provider":
        ctx.chart_quote["source"] = "Webull"
    else:
        ctx.ticker = "ES"
    verify = Mock()
    monkeypatch.setattr("paper_engine.executable_quotes", verify)
    attempt_entry(order, ctx, None, False, lambda: now)
    assert order["state"] == "PENDING" and not order.get("contract")
    verify.assert_not_called()


def test_first_incomplete_five_minute_interval_preserves_real_kli_opening_requirements(monkeypatch):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "true")
    from cash_pair import cash_structure_issue
    from tests.test_kli_opening_worker import opening_inputs
    from tests.test_kli_engine import ZONE, TARGETS
    import kli_engine
    ctx, read, base = opening_inputs(4)
    # The exchange's first five-minute candle has not closed; no earlier bar is due.
    assert cash_structure_issue(None, None, read["minute_close"], ctx.now) is None
    monkeypatch.setattr("decision_flow.finalize_contract", lambda c,p,r,track: dict(p,contract_recommendation={
        "status":"qualified","selected":{"cost":250},"simulated":False,"daily_capacity_verified":True}))
    observed = kli_engine.evaluate(ctx, read, base, [ZONE,*TARGETS], minute_flow=Feed())
    assert observed["status"] == "ENTER LONG" and observed["opening_fallback"]
    base["movement_v3"]["quality"]["cvd"] = "Estimated from close"
    assert not kli_engine.evaluate(ctx, read, base, [ZONE,*TARGETS], minute_flow=Feed()).get("opening_fallback")


def test_pre_0935_uses_verified_alternate_1m_pair_without_releasing_abc_gate():
    from paper_abc_scheduler import _pick_pair
    from market_session import rth_bounds
    opened, _ = rth_bounds(RTH.date())
    now = opened + 4*MIN + SECOND
    fields = pair(now)
    bars = fields["history"].obj
    bars["candles"] = bars["candles"][-4:]
    schwab = Mock()
    schwab.get.return_value = Feed(error=FeedError("ACCESS DENIED", "Unavailable"))
    web = Webull()
    web.prices = lambda symbols: {"SPX": fields}
    ctx = Desk("SPX",now,None,False,False,0,True,"Schwab",webull_store=web,schwab_store=schwab)
    chosen, prices, attempts = _pick_pair(ctx,"Auto",lambda:now,pause=lambda _:None)
    assert chosen.price_provider == "Webull" and prices["bars_ready"]
    assert attempts[-1]["latest_5m_close"] is None and attempts[-1]["quote_state"] == "READY"
    assert all(check["reasons"] for check in attempts)

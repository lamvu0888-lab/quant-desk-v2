"""Exercise the Streamlit wiring using the application's offline preview."""
import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from terminal_views import Desk


def test_overview_reuses_chart_tape_without_additional_requests(monkeypatch):
    monkeypatch.setattr("dotenv.dotenv_values", lambda *a, **kw: {})
    for key in ("TRADYTICS_API_KEY", "WEBULL_APP_KEY", "WEBULL_APP_SECRET",
                "SCHWAB_CLIENT_ID", "SCHWAB_CLIENT_SECRET", "DEFAULT_TICKER"):
        monkeypatch.delenv(key, raising=False)

    reads = []
    fetch = Desk.get

    def record(ctx, name, **params):
        reads.append((name, params.get("symbol"), params.get("expiry")))
        return fetch(ctx, name, **params)

    monkeypatch.setattr(Desk, "get", record)
    original = Desk.tape
    calls = []

    def track(ctx, **params):
        calls.append((ctx.ticker, params))
        return original(ctx, **params)

    monkeypatch.setattr(Desk, "tape", track)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "terminal.py"), default_timeout=35)

    def board():
        app.run()
        assert not app.exception
        overview, chart = [node.proto for node in app.get("component_instance")
                           if node.proto.component_name.endswith((".market_board", ".market_price_viewport"))]
        assert overview.component_name.endswith(".market_board")
        assert chart.component_name.endswith(".market_price_viewport")
        return overview.id, json.loads(overview.json_args)["data"]

    identity, initial = board()
    assert initial["mode"] == "Preview" and initial["ticker"] == "SPY"
    assert initial["prints"] and initial["candles"] and initial["gamma"]
    assert calls == [("SPY", {"min_premium": 250000, "type": None})]
    assert initial["ordersEnabled"] and any(row["bubblePrice"] for row in initial["prints"])
    studies = ["Advanced chart & filters", "Gamma & levels", "Options flow", "Volume delta", "Session changes"]
    assert not set(studies).intersection(tab.label for tab in app.tabs)
    assert [item.label for item in app.expander if item.label in studies] == studies
    assert initial["nearestGamma"]["dte"] == 0 and initial["nearestGamma"]["rows"]
    assert initial["nearestGamma"]["rows"][0]["net"] != initial["gamma"][0]["net"]
    assert initial["delta"]["symbol"] == "SPY" and len(initial["delta"]["points"]) == 166
    assert initial["changes"] == []
    assert reads.count(("exposure", "SPY", initial["session"])) == 1
    assert [item.proto.expanded for item in app.expander if item.label in studies] == [
        False, True, True, True, True,
    ]
    app.number_input(key="price_min_SPY").set_value(500000)
    app.selectbox(key="price_order_type").set_value("Puts")
    refreshed_id, filtered = board()
    assert refreshed_id == identity
    assert len(calls) == 2 and calls[-1] == ("SPY", {"min_premium": 500000, "type": "put"})
    assert filtered["orderType"] == "Puts" and filtered["premium"] == 500000
    assert filtered["prints"] and all(
        row["type"] == "Put" and row["premium"] >= 500000 for row in filtered["prints"]
    )
    assert filtered["decision"] == initial["decision"]
    app.segmented_control(key="overview_timeframe").set_value("1D")
    _, daily = board()
    assert daily["prints"] == filtered["prints"] and daily["candles"] == initial["candles"]
    assert len(calls) == 3 and calls[-1] == calls[-2]
    assert not app.toggle(key="price_show_orders").disabled
    app.toggle(key="price_show_orders").set_value(False)
    _, hidden = board()
    assert len(calls) == 3 and hidden["prints"] == [] and hidden["candles"] == initial["candles"]
    assert not hidden["ordersEnabled"] and hidden["health"]["prints"]["state"] == "Disabled"
    app.segmented_control(key="overview_timeframe").set_value("5m")

    # The index defaults to a separately labeled live proxy. In Preview no
    # futures sample is available, and an explicit SPY comparison stays a proxy.
    app.button(key="watch_SPX").click()
    _, index = board()
    assert index["ticker"] == "SPX" and index["changes"] == []
    assert index["delta"]["symbol"] == "ES" and index["delta"]["points"] == []
    assert index["nearestGamma"]["rows"]
    reads.clear()
    app.selectbox(key="cvd_proxy_SPX").set_value("SPY")
    _, proxy = board()
    assert proxy["delta"]["symbol"] == "SPY" and proxy["delta"]["points"] == initial["delta"]["points"]
    assert reads.count(("bars", "SPY", None)) == 1
    assert proxy["candles"] == index["candles"] and proxy["decision"] == index["decision"]

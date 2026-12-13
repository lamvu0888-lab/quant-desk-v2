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
    assert [tab.label for tab in app.tabs][:5] == [
        "Detailed chart", "Gamma & levels", "Options flow", "Volume delta", "Session changes",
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
    app.toggle(key="price_show_orders").set_value(False)
    _, hidden = board()
    assert len(calls) == 2 and hidden["prints"] == [] and hidden["candles"] == initial["candles"]

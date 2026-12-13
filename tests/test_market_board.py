"""Exercise the Streamlit wiring using the application's offline preview."""
import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from terminal_views import Desk


def test_overview_reuses_chart_tape_without_additional_requests(monkeypatch, chart_change):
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

    def board(**changes):
        if changes:
            chart_change(app, **changes)
        else:
            app.run()
        assert not app.exception
        overview, = [node.proto for node in app.get("component_instance")
                           if node.proto.component_name.endswith((".market_board", ".market_price_viewport"))]
        assert overview.component_name.endswith(".market_board")
        return overview.id, json.loads(overview.json_args)["data"]

    identity, initial = board()
    assert initial["mode"] == "Preview" and initial["ticker"] == "SPY"
    assert initial["prints"] and initial["candles"] and initial["gamma"]
    assert calls == [("SPY", {"min_premium": 250000, "type": None})]
    assert initial["ordersEnabled"] and any(row["bubblePrice"] for row in initial["prints"])
    studies = ["Price chart filters", "Gamma & levels", "Options flow", "Volume delta", "Session changes"]
    assert not set(studies).intersection(tab.label for tab in app.tabs)
    removed = studies + ["Decision details", "Entry evidence and risk details", "Market internals",
                         "Quote details and index tape", "Chart sources, studies and candle download"]
    assert not set(removed).intersection(item.label for item in app.expander)
    assert not {"Open Trade Plan", "Open Movement Intelligence"}.intersection(b.label for b in app.button)
    controls = initial["chartControls"]
    assert controls["values"] == controls["defaults"]
    assert controls["values"]["premium"] == 250000 and "proxy" not in controls["choices"]
    assert "time_utc" in controls["csv"] and controls["fileName"].endswith("5m_candles.csv")
    assert initial["interval"] == "5m"
    assert initial["priceFigure"]["data"][0]["type"] == "candlestick"
    assert any(t.get("meta") == "large-orders" for t in initial["priceFigure"]["data"])
    assert initial["gammaFigure"]["data"][0]["type"] == "bar"
    assert not any("overview_0dte_gex_chart" in p.proto.id for p in app.get("plotly_chart"))
    assert initial["nearestGamma"]["dte"] == 0 and initial["nearestGamma"]["rows"]
    assert initial["nearestGamma"]["rows"][0]["net"] != initial["gamma"][0]["net"]
    assert initial["delta"]["symbol"] == "SPY" and len(initial["delta"]["points"]) == 166
    assert initial["changes"] == []
    assert reads.count(("exposure", "SPY", initial["session"])) == 1
    refreshed_id, filtered = board(premium=500000, price_order_type="Puts")
    assert refreshed_id == identity
    assert len(calls) == 2 and calls[-1] == ("SPY", {"min_premium": 500000, "type": "put"})
    assert filtered["orderType"] == "Puts" and filtered["premium"] == 500000
    assert filtered["prints"] and all(
        row["type"] == "Put" and row["premium"] >= 500000 for row in filtered["prints"]
    )
    assert filtered["decision"] == initial["decision"]
    from market_board import PROFILE_SWITCHES
    assert "profileStudy" not in initial and not any(controls["values"][k] for k in PROFILE_SWITCHES)
    reads.clear()
    _, overlay = board(**dict.fromkeys(PROFILE_SWITCHES, True))
    study = overlay["profileStudy"]
    assert study["current"]["minutes"] == 166 and study["prior"]["minutes"] == 390
    assert study["current"]["bins"] and study["events"]
    assert all(e["x"] in overlay["priceFigure"]["data"][0]["x"] for e in study["events"])
    assert overlay["decision"] == filtered["decision"] and overlay["prints"] == filtered["prints"]
    assert reads.count(("exposure", "SPY", initial["session"])) == 1
    assert len(calls) == 3 and calls[-1] == calls[-2]
    _, daily = board(interval="1D")
    assert "profileStudy" not in daily
    assert daily["interval"] == "1D"
    assert all(t.get("meta") != "large-orders" for t in daily["priceFigure"]["data"])
    assert all(row["printX"] is None for row in daily["prints"])
    assert daily["prints"] == [dict(row, printX=None) for row in filtered["prints"]]
    assert daily["candles"] == initial["candles"]
    assert len(calls) == 4 and calls[-1] == calls[-2]
    _, hidden = board(price_show_orders=False)
    assert len(calls) == 4 and hidden["prints"] == [] and hidden["candles"] == initial["candles"]
    assert not hidden["ordersEnabled"] and hidden["health"]["prints"]["state"] == "Disabled"
    board(interval="5m")

    # The index defaults to a separately labeled live proxy. In Preview no
    # futures sample is available, and an explicit SPY comparison stays a proxy.
    app.button(key="watch_SPX").click()
    _, index = board()
    assert index["ticker"] == "SPX" and index["changes"] == []
    assert index["delta"]["symbol"] == "ES" and index["delta"]["points"] == []
    assert index["nearestGamma"]["rows"]
    assert index["profileStudy"]["current"] is None and index["profileStudy"]["events"]
    reads.clear()
    _, proxy = board(proxy="SPY")
    assert proxy["delta"]["symbol"] == "SPY" and proxy["delta"]["points"] == initial["delta"]["points"]
    assert reads.count(("bars", "SPY", None)) == 1
    assert proxy["candles"] == index["candles"] and proxy["decision"] == index["decision"]


def test_board_sends_only_supported_timeframes_to_streamlit(monkeypatch):
    import market_board
    state = {"overview_timeframe": "5m"}
    monkeypatch.setattr(market_board.st, "session_state", state)
    for event in (None, {}, "1m", {"interval": "Invalid"}, {"interval": []}):
        state["overview_board"] = event
        market_board._chart_changed()
        assert state["overview_timeframe"] == "5m"
    state["overview_board"] = {"interval": "1h", "price_ema": True}
    market_board._chart_changed()
    assert state["overview_timeframe"] == "1h" and "price_ema" not in state

def test_chart_filters_validate_whole_form_and_ignore_stale_events():
    from market_board import apply_chart_change
    from chart_studies import MTF, BANDS

    state = {"desk_ticker": "SPY"}
    event = dict(ticker="SPY", interval="5m")
    for invalid in ({"profile_lvn": "yes"}, {"desk_mode": "Live"}, {"price_show_orders": 0}, {"premium": 0}, {"premium": 30001},
                    {"premium": 100025000}, {"proxy": "ES"}, {"studies": [MTF]}, {"studies": [[BANDS]]},
                    {"price_order_type": "All"}, {"chart_price_style": "unknown"}, {"chart_oscillator": []}):
        apply_chart_change(state, dict(event, filters={"price_ema": True, **invalid}))
        assert state == {"desk_ticker": "SPY"}
    for stale in ({"ticker": "QQQ"}, {"interval": "1D"}):
        apply_chart_change(state, dict(event, filters={"premium": 500000}, **stale))
        assert state == {"desk_ticker": "SPY"}
    apply_chart_change(state, dict(event, filters={"premium": 500000, "price_ema": True, "studies": [BANDS]}))
    assert state == {"desk_ticker": "SPY", "price_min_SPY": 500000, "price_ema": True,
                     "chart_session_studies": [BANDS]}

def test_board_cache_key_tracks_asset_contents(tmp_path, monkeypatch):
    import market_board
    script = tmp_path/"profile.js"
    monkeypatch.setattr(market_board, "_assets", lambda: [script])
    script.write_text("old")
    old = market_board._asset_revision()
    assert market_board._asset_revision() == old
    script.write_text("new")
    assert market_board._asset_revision() != old

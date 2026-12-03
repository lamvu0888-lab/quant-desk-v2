from pathlib import Path
from streamlit.testing.v1 import AppTest

from kli_views import _bounds, _reactions
from terminal_charts import price_figure
from tests.test_chart_studies import bars, OPEN


def test_zone_marker_belongs_to_current_snapshot_and_does_not_extend_into_prior_bars():
    zone = dict(price=102., low=101.8, high=102.2, strength=72, as_of=OPEN.isoformat(),
                sources=["Opening high"], explanation="Prior session reference")
    fig = price_figure(bars(4), "NVDA", "1m", kli_zones=[zone])
    marks = next(t for t in fig.data if t.name == "KLI zones")
    assert list(marks.y) == [102.] and list(marks.text) == ["102.00"]
    assert list(marks.x) == [fig.layout.meta["bars"][-1] + 2]
    assert "Opening high" in marks.customdata[0] and "Prior session reference" in marks.customdata[0]
    assert _bounds([zone], 103) == (zone, None)
    assert _bounds([zone], 102) == (None, None)
    assert _reactions([zone]) == []


def test_trade_plan_kli_panel_on_nonbenchmark_ticker_in_preview(monkeypatch):
    def forbid(*args, **kwargs):
        raise AssertionError("Preview must not invoke background advisory work")
    monkeypatch.setattr("kli_ai.assessment", forbid)
    monkeypatch.setattr("kli_ai.observe", forbid)
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "terminal.py", default_timeout=35)
    app.session_state["desk_mode"] = "Preview"
    app.session_state["desk_page"] = "Trade Plan"
    app.query_params["ticker"] = "AMD"
    app.run()
    assert not app.exception
    assert app.session_state["desk_ticker"] == "AMD"
    assert any(h.value == "Current Trade Plan" for h in app.subheader)
    assert not any(h.value == "Key Level Intelligence" for h in app.subheader)
    app.session_state["trade_strategy_details"] = True
    app.run()
    app.selectbox(key="trade_detail_selector").set_value("Key Level Intelligence").run()
    assert not app.exception
    assert any(h.value == "Key Level Intelligence" for h in app.subheader)
    assert any(e.label == "Key level reaction history" for e in app.expander)

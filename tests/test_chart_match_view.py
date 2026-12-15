from tests.chart_helpers import charts
from types import SimpleNamespace
from unittest.mock import Mock
import sys

import pytest
from streamlit.testing.v1 import AppTest

from chart_match_view import _comparison, _figure, _outcomes, _shape


DAY = "2026-12-14"


def _result(minute=246, interval=1, *, empty=False):
    n = 20 if interval == 1 else 10
    current = dict(minute=minute, day=DAY, path=list(range(n)), features={"ema": 1},
                   forward=[i * .1 for i in range(16)])
    matches = [dict(current, day=day, source="Schwab", score=90-i, corr=.95, shared=["ema"],
                    forward=[(-1)**i * j * .01 for j in range(16)], minute=minute+i*interval)
               for i, day in enumerate(["2026-12-11", "2026-12-10"])]
    return dict(available=not empty, current=current, matches=[] if empty else matches, eligible=4,
                baseline=[{"forward": [0.]*16}], note="Limited coverage", reason="")


def _screen(monkeypatch, *, mode="Replay", preview=False, paused=False, symbol="QQQ", empty=False):
    source = dict(mode=mode, day=DAY, days={DAY:390, "2026-11-27":210}, source="Schwab", minute=246,
                  symbol=symbol, reason="No verified candles")
    api = SimpleNamespace(prepare=Mock(return_value=source),
                          evaluate=Mock(side_effect=lambda _, d, m, i: _result(m, i, empty=empty)))
    monkeypatch.setitem(sys.modules, "chart_match_data", api)
    app = AppTest.from_string(f"""
from types import SimpleNamespace
from chart_match_view import render
ctx = SimpleNamespace(ticker={symbol!r}, preview={preview}, paused={paused})
render(ctx, {{}}, {{}})
""", default_timeout=20).run()
    assert not app.exception
    return app, api


def test_historical_and_live_outcomes_are_separate():
    r = _result(248, 3)
    args = (r["current"], r["matches"], r["matches"][0], 3)
    assert _shape(r["current"],3) == list(range(-29,0,3))
    assert _figure(*args).data[-1].name == "Reference"
    after = _figure(*args, after=True)
    assert [t.name for t in after.data] == ["2026-12-10","Median","2026-12-11"]
    assert after.data[1].y == (0.,)*16
    assert _figure(*args, after=True, reveal=True).data[-1].name == "Replay outcome"
    rows = _outcomes(r["matches"],r["baseline"])
    assert rows[0]["Higher"] == rows[0]["Lower"] == rows[1]["Flat"] == 1
    assert rows[3]["Median"] == "0.000%" and rows[2]["Low"] == "-0.150%"
    assert _outcomes(r["matches"],[])[1]["Median"] == "—"
    assert "only match finished lower, versus 0 of 1" in _comparison(r["matches"][1:],r["baseline"])
    assert "No prior day" in _comparison(r["matches"][:1],[])


@pytest.mark.parametrize("kwargs", [dict(preview=True), dict(paused=True), dict(symbol="NVDA")])
def test_no_journal_read_for_ineligible_view(monkeypatch, kwargs):
    app, api = _screen(monkeypatch, **kwargs)
    assert app.info and not api.prepare.called


def test_live_never_offers_target_outcome_or_replay_controls(monkeypatch):
    app, api = _screen(monkeypatch, mode="Live")
    assert api.evaluate.call_args.args[1:] == (DAY,246,1)
    assert not app.toggle and len(app.selectbox) == 1 and len(charts(app)) == 2
    assert any("Live" in c.value and "13:36 ET" in c.value for c in app.caption)
    assert app.dataframe[1].value.iloc[-1]["Reference"] == "Unavailable"


def test_replay_has_interval_date_time_and_opt_in_reveal(monkeypatch):
    app, api = _screen(monkeypatch)
    assert len(charts(app)) == 2 and not app.toggle[0].value
    app.toggle[0].set_value(True).run()
    assert any("Replay outcome" in c.value for c in app.caption)
    app.segmented_control(key="cm_interval").set_value("3m").run()
    assert not app.toggle[0].value and api.evaluate.call_args.args[1:] == (DAY,246,3)
    app.selectbox(key="cm_day_QQQ").set_value("2026-11-27").run()
    assert not app.exception and api.evaluate.call_args.args[1:] == ("2026-11-27",195,3)
    assert app.selectbox[1].options[-1] == "13:00"
    app.selectbox[1].set_value(121).run()
    assert api.evaluate.call_args.args[1:] == ("2026-11-27",121,3)
    assert any("candle closed at 11:30 ET" in c.value for c in app.caption)
    app.selectbox[2].set_value("2026-12-10").run()
    assert not app.exception and any("Selected · 2026-12-10" in c.value for c in app.caption)


def test_missing_data_or_no_matches(monkeypatch):
    app, api = _screen(monkeypatch, mode="Unavailable")
    assert app.info[0].value == "No verified candles" and not api.evaluate.called
    app, _ = _screen(monkeypatch, empty=True)
    assert "No earlier chart" in app.info[0].value and len(charts(app)) == 1

from datetime import timedelta
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

import chart_match_plan as plan
from tests.test_chart_match_data import DAY, PRIOR, CLOSE, live_inputs, store
from tests.test_chart_match_strategy import case


@pytest.mark.parametrize("symbol", ("SPX","SPY","QQQ"))
def test_both_intervals_live_and_no_ledger_write(tmp_path, symbol):
    ctx, read = live_inputs(tmp_path, symbol)
    ctx.journal.insert = Mock(side_effect=AssertionError("shadow never writes"))
    current = Mock(return_value=True)
    result = plan._read(ctx, read, {}, False, current)
    assert result["mode"] == "Live" and result["day"] == DAY and result["minute"] == 62
    assert result["counts"] == [1,1] and result["n"] == 1 and result["status"] == "WAIT"
    assert "reveal" not in result
    current.assert_called_once_with(ctx,read)
    ctx.journal.insert.assert_not_called()


@pytest.mark.parametrize("fault", ("demo","paused","preview","stale","quote","position"))
def test_plan_stops_before_lookup_if_unavailable(tmp_path, fault):
    ctx, read = live_inputs(tmp_path)
    if fault in ("preview","paused"):
        setattr(ctx,fault,True)
    if fault=="stale":
        read["bars_ready"] = False
    ctx.journal.records = Mock(side_effect=AssertionError("no historical access"))
    out = plan._read(ctx,read,{"demo":fault=="demo"},fault=="position",lambda *_:fault!="quote")
    assert out["status"]=="WAIT" and not out["direction"]
    ctx.journal.records.assert_not_called()


def test_visible_replay_defaults_and_date_switch(tmp_path):
    ctx, _ = live_inputs(tmp_path)
    store(ctx.journal,"QQQ",DAY)
    app = AppTest.from_string(f"""
from types import SimpleNamespace
from datetime import datetime
from chart_match_plan import panel
from research_journal import Journal
ctx=SimpleNamespace(ticker="QQQ", paused=False, preview=False,
    now=datetime.fromisoformat("{(CLOSE+timedelta(minutes=30)).isoformat()}"),
    journal=Journal({str(ctx.journal.path)!r},dsn=""),session="{DAY}")
import streamlit as st
if st.session_state.get("desk_page") == "Chart Matches":
    from chart_match_view import render
    render(ctx,{{}},{{}})
else:
    panel(ctx,{{}},{{}},managing=False,fresh_pair=None)
""", default_timeout=20).run()
    assert not app.exception and app.subheader[0].value=="Chart Match Breakout"
    assert any("REPLAY · WAIT" in x.value for x in app.markdown)
    assert not any("Underlying after" in x.value for x in app.markdown)
    app.toggle[0].set_value(True).run()
    assert any("Underlying after" in x.value for x in app.markdown)
    app.selectbox[0].set_value(PRIOR).run()
    assert not app.exception and not app.toggle[0].value
    app.selectbox[1].set_value(76).run()
    app.button(key="trade_open_chart_matches").click().run()
    assert not app.exception and app.selectbox[0].value==PRIOR and app.selectbox[1].value==76


def test_confirmed_shadow_cannot_override_main_plan_or_export(monkeypatch,tmp_path):
    import terminal_views
    from paper_engine import PaperLedger
    ctx, _ = live_inputs(tmp_path)
    PaperLedger(ctx.journal).start(ctx.now)
    prefix, one, three = case(-1)
    monkeypatch.setattr(terminal_views,"read_workspace", lambda ctx:{"bars_ready":True})
    monkeypatch.setattr(terminal_views,"_current_cash_pair",lambda *_:True)
    monkeypatch.setattr(terminal_views,"dashboard_decision",lambda *_a,**_k:({"status":"WAIT"},{}))
    monkeypatch.setattr("decision_ui.record_browser_transition",lambda *_:None)
    monkeypatch.setattr("kli_engine.build_kli",lambda *_:{})
    monkeypatch.setattr(plan,"prepare",lambda *_: dict(day=DAY,minute=60,mode="Live",rows=prefix))
    monkeypatch.setattr(plan,"evaluate",lambda *a:dict(one if a[-1]==1 else three,source="Schwab",note=""))
    app=AppTest.from_string(f"""
from datetime import datetime
from terminal_views import Desk,trade_plan
from research_journal import Journal
ctx=Desk("QQQ",datetime.fromisoformat("{ctx.now.isoformat()}"),None,False,False,0,False,
         "Schwab",journal=Journal({str(ctx.journal.path)!r},dsn=""))
trade_plan(ctx)
""",default_timeout=20).run()
    assert not app.exception
    messages=" ".join(x.value for x in app.markdown)
    assert "WAIT** · No strategy selected" in messages
    assert "CONFIRMED SHORT" in messages and "Invalidation" in messages
    assert not app.toggle and "ENTER SHORT" not in messages
    assert not ctx.journal.records("QQQ","candidate")
    assert any(x.label=="Open Chart Matches" for x in app.button)

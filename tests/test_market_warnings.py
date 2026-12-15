from tests.chart_helpers import charts
from datetime import timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from market_session import rth_bounds
from market_warnings import snapshot, record, project, blend, level
from research_journal import Journal
from terminal_data import time_or_none
from tests.test_standalone_fill_replay import BASELINE, replay
from tests.test_warning_context import inputs
from tests.test_warning_backtest import DAY, sample
from warning_history import archive, backtest, peers, recorded, summary


def test_evidence_is_grouped_and_does_not_create_extra_weight():
    base = dict(available=True, crash=58, rally=22)
    rows = [dict(family="pressure",value=-1.),dict(family="flow",value=-1.)]*10
    rows.append(dict(family="dealer",value=-1.))
    result = blend(base,rows)
    assert (result["crash"],result["rally"]) == (69,11)
    assert base["crash"] == 58 and level(result["crash"]) == "Developing"
    assert level(70) == "Warning" and level(85) == "Critical" and level(None) == "Waiting"


def test_invalid_or_old_data_is_not_a_warning():
    ctx, read, decision = inputs()
    signal, _ = snapshot(ctx,read,decision)
    assert signal["available"] and signal["mode"]=="Live"
    assert "flow" in signal["points"]
    assert record(ctx,read,decision,None,lambda:ctx.now+timedelta(minutes=1)) is None
    ctx.now += timedelta(minutes=2)
    assert not snapshot(ctx,read,decision)[0]["available"]
    ctx.paused=True
    assert not project(ctx,read,decision)[2]["available"]


@pytest.mark.parametrize("symbol",["SPY","SPX","QQQ"])
def test_real_paper_path_records_unchanged_entry(tmp_path,monkeypatch,symbol):
    trades,_,journal=replay(tmp_path,monkeypatch,symbol,BASELINE)
    assert len(trades)==1 and trades[0]["state"]=="OPEN"
    saved,=journal.records(symbol,"paper_scan_event")
    w=saved["payload"]["market_warning"]
    now=time_or_none(w["observed"])
    assert peers(journal,now) == recorded(journal,symbol,saved["scope"],now)
    assert peers(journal,now)[0]["Rally"] == w["rally"]
    assert not peers(journal,now+timedelta(minutes=1))
    assert not recorded(journal,symbol,saved["scope"],now-timedelta(seconds=1))


def test_paper_path_isolated_from_warning_errors(tmp_path,monkeypatch):
    def unavailable(*args):
        raise ValueError("bad observation")
    monkeypatch.setattr("market_warnings.record",unavailable)
    trades,_,journal=replay(tmp_path,monkeypatch,"SPY",BASELINE)
    assert len(trades)==1 and trades[0]["state"]=="OPEN"
    assert "market_warning" not in journal.records("SPY","paper_scan_event")[0]["payload"]


def _journal(tmp_path):
    journal=Journal(tmp_path/"warnings.sqlite",dsn="")
    now=rth_bounds(DAY)[1]+timedelta(minutes=16)
    for vendor in ("Webull","Schwab"):
        journal.insert(vendor,"SPY","paper_cash_history",DAY,now,dict(complete=True,label_only=True,
                       source=vendor,session=DAY,symbol="SPY",received_at=now.isoformat(),
                       bars=[dict(r,closed=True) for r in sample([-.1]*50)]))
    return journal,now


def test_archive_replay_deduplicates_sources_and_excludes_future(tmp_path):
    journal,now=_journal(tmp_path)
    assert not archive(journal,"SPY",now-timedelta(seconds=1))
    data=archive(journal,"SPY",now)
    assert len(data)==1 and data[DAY][0]=="Schwab"
    assert summary(backtest(data,70,False))[0]["Early"]==1
    assert summary(backtest(data,70,True))[0]["Sessions"]==1


def test_archive_tab(tmp_path):
    journal,now=_journal(tmp_path)
    app=AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from research_journal import Journal
from warning_view import _research
ctx=SimpleNamespace(ticker='SPY', preview=False,paused=False,session='2026-12-10',now=st.session_state['now'],
                    journal=Journal(st.session_state['db'],dsn=''))
_research(ctx)
""",default_timeout=20)
    app.session_state["now"]=now
    app.session_state["db"]=str(journal.path)
    app.run()
    assert not app.exception and app.dataframe[0].value.iloc[0]["Early"]==1
    aggregate = app.dataframe[0].value
    assert list(aggregate["Move"]) == ["2%","2%","1.75%","1.75%","1.5%","1.5%"]
    assert set(aggregate["Sessions"]) == {1}
    assert app.dataframe[1].value.iloc[0]["Event ET"] == "09:50"
    app.selectbox(key="mw_rule").set_value("2 of 3 minutes").run()
    assert not app.exception and app.dataframe[1].value.iloc[0]["Alert ET"]=="09:46"
    app.selectbox(key="mw_move").set_value(1.75).run()
    assert not app.exception and app.dataframe[1].value.iloc[0]["Event ET"] == "09:48"
    assert app.dataframe[1].value.iloc[0]["Alert ET"] == "09:46"
    assert any("first 1.75% event" in c.value for c in app.caption)


def test_workspace_preview_and_overview(overview_payload):
    app=AppTest.from_file(Path(__file__).resolve().parents[1]/"terminal.py",default_timeout=30)
    app.session_state["desk_mode"]="Preview"
    app.run()
    strip=overview_payload(app)["warningStrip"]
    assert strip["mode"]=="Preview" and strip["crash"]["window"]=="No estimate"
    assert type(strip["rally"]["score"])==int
    app.selectbox(key="desk_page").set_value("Market Warnings").run()
    assert not app.exception and len(app.dataframe)>=1
    app.segmented_control(key="mw_section").set_value("Intraday chart").run()
    assert not app.exception and charts(app)
    app.segmented_control(key="mw_section").set_value("Backtest").run()
    assert not app.exception and any("Preview never reads" in m.value for m in app.info)


def test_after_close_fallback_never_enters_live_or_paused(tmp_path):
    from types import SimpleNamespace
    journal,now=_journal(tmp_path)
    ctx=SimpleNamespace(ticker="SPY",session=DAY,now=now,journal=journal,preview=False,paused=False,
                        price_provider="Schwab",schwab_store=None)
    signal,rows,_=project(ctx,{}, {})
    assert signal["mode"]=="Historical · Schwab archive" and len(rows)==390
    ctx.paused=True
    assert not project(ctx,{}, {})[1]
    ctx.paused=False
    ctx.now=rth_bounds(DAY)[0]+timedelta(hours=2)
    assert not project(ctx,{}, {})[1]

"""Synthetic fixtures for point-in-time broker context; no retained market feed rows."""
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from data_utils import BudgetPause
from gemini_advisor import openai_schema
from gemini_sessions import (ETF_SYMBOLS, FIVE, MINUTE, etf_context, overnight_context, session_context,
                             timeframe_context)
from gemini_strategy import ScenarioMonitor
from market_session import ET, rth_bounds
from test_paper_abc_scheduler import fresh_watch
from paper_abc_scheduler import SYMBOLS, context_window, planning_window, scan_plans
from research_journal import Journal
from test_spx_planner import Webull


NOW = datetime(2026,12,3,14,20,tzinfo=timezone.utc)


def series(start, end, step, *, gap=(), window=None):
    return [dict(time=(start+i*step).isoformat(),open=110+i,high=113+i,low=109+i,close=111+i,
                 **({"trading_session":window} if window else {}))
            for i in range((end-start)//step+1) if i not in gap]


class Feed(Webull):
    def __init__(self, *, es_minute=None, es_all=False, delay=None, gaps=()):
        super().__init__()
        self.bad_es_m1,self.bad_es_all = es_minute,es_all
        self.delay,self.gaps = delay,gaps
    def _option_request(self, label, method, **p):
        if label not in ("ABC ETF minute context","ABC overnight futures"):
            return super()._option_request(label,method,**p)
        self.calls.append((label,p))
        start=datetime.fromtimestamp(p["start_time"]/1000,timezone.utc)
        end=datetime.fromtimestamp(p["end_time"]/1000,timezone.utc)
        step=MINUTE if p["timespan"]=="M1" else FIVE
        if label=="ABC overnight futures":
            sym=p["symbols"]
            delayed=(sym.startswith("ES") and (self.bad_es_all or self.bad_es_m1 and step==MINUTE))
            return [{"symbol":sym,"delay_minutes":15 if delayed else 0,
                     "result":series(start,end,step)}]
        assert p["category"]=="US_ETF" and p["timespan"]=="M1"
        return {"result":[dict(symbol=s,delay_minutes=15 if s==self.delay else 0,
                               result=series(start,end,step,gap=self.gaps if s=="SPY" else (),
                                             window=p["trading_sessions"]))
                           for s in p["symbols"]]}


def test_3m_5m_and_hour_require_whole_closed_contiguous_venue_buckets():
    start=NOW.replace(hour=9,minute=0) # 04:00 ET
    end=NOW
    data=series(start,end,MINUTE,gap=(17,28))
    data[30].update(open=9000,high=9002,low=8999,close=9001,forming=True)
    by= timeframe_context(data,start,end,MINUTE)
    assert by["source_bars"] == 317 and by["source_expected"] == 320
    assert by["frames"]["3m"]["expected"] == 106 and by["frames"]["3m"]["bars"] == 103
    assert by["frames"]["3m"]["last_close"] == end.replace(minute=18).isoformat()
    assert by["frames"]["5m"]["last_close"] == end.isoformat()
    assert by["frames"]["1h"]["expected"] == 5 and by["frames"]["1h"]["bars"] == 4
    assert by["frames"]["1h"]["last_close"] == end.replace(minute=0).isoformat()
    assert "9000" not in str(by) and "high" not in str(by)  # No new numerical prices persisted.


def test_latest_malformed_bar_is_unavailable_not_stamped_as_fresh():
    start=NOW.replace(hour=9,minute=0)
    data=series(start,NOW,MINUTE,gap=(317,319))
    frames=timeframe_context(data,start,NOW,MINUTE)["frames"]
    assert frames["3m"]["coverage"]=="partial" and "last_close" not in frames["3m"]
    assert frames["5m"]["coverage"]=="partial" and "last_close" not in frames["5m"]
    assert frames["1h"]["coverage"]=="complete" and "last_close" in frames["1h"]


def test_existing_m5_can_roll_up_an_hour_but_not_make_3m():
    start=NOW.replace(hour=9,minute=0)
    result=timeframe_context(series(start,NOW,FIVE),start,NOW,FIVE)
    assert result["frames"]["3m"]["coverage"]=="unsupported" and result["frames"]["3m"]["bars"]==0
    assert result["frames"]["5m"]["last_close"]==NOW.isoformat()
    assert result["frames"]["1h"]["bars"]==5 and result["input_granularity"]=="5m"


def test_etf_extended_hours_stay_separate_and_batch_once_per_window():
    api=Feed(delay="QQQ",gaps=(10,30))
    ref=etf_context(NOW,api)
    spy, qqq = (ref[s]["windows"] for s in ETF_SYMBOLS)
    assert [p["symbols"] for _,p in api.calls] == [["SPY","QQQ"],["SPY","QQQ"]]
    assert [p["trading_sessions"] for _,p in api.calls] == ["OVN","PRE"]
    assert spy["OVN"]["end"]==spy["PRE"]["start"]=="2026-12-03T04:00:00-05:00"
    assert spy["OVN"]["source_bars"]==478 and spy["PRE"]["source_bars"]==318
    assert spy["OVN"]["frames"]["1h"]["bars"]==7 and spy["PRE"]["frames"]["1h"]["bars"]==4
    assert "last_close" in spy["PRE"]["frames"]["3m"] and "frames" not in qqq["PRE"]
    carried={"SPY":spy["OVN"],"QQQ":qqq["OVN"]}
    api.calls.clear()
    ref2=etf_context(NOW+5*MINUTE,api,carried=carried)
    assert [p["trading_sessions"] for _,p in api.calls] == ["PRE"]
    assert ref2["SPY"]["windows"]["OVN"]==spy["OVN"]


@pytest.mark.parametrize(("es_minute","es_all","ticker","granularity"),[(None,False,"ESZ6","1m"),(True,False,"ESZ6","5m"),(True,True,"MESZ6","1m")])
def test_future_overnight_is_exact_6pm_and_falls_back_safely(es_minute,es_all,ticker,granularity):
    api=Feed(es_minute=es_minute,es_all=es_all)
    contracts={}
    result=overnight_context(NOW,api,contracts=contracts)
    assert result["ticker"]==ticker and result["coverage"]=="complete" and result["reference_only"]
    assert result["start"]=="2026-12-02T18:00:00-05:00" and result["bars"]==result["expected"]==184
    assert result["timeframes"]["input_granularity"]==granularity
    assert result["timeframes"]["frames"]["1h"]["bars"]==15
    assert result["timeframes"]["frames"]["3m"]["coverage"] == ("complete" if granularity=="1m" else "unsupported")
    api.calls.clear()
    overnight_context(NOW+5*MINUTE,api,contracts=contracts)
    assert not any("code" in p for _,p in api.calls)


def test_overnight_budget_pause_stops_additional_requests_and_labels_cash_attempts():
    api=Feed()
    api._option_request=Mock(side_effect=BudgetPause(20))
    ref=etf_context(NOW,api)
    assert api._option_request.call_count==1
    assert ref["SPY"]["windows"]["OVN"]["reason"]=="Provider request budget cooling down"
    assert "PRE" not in ref["SPY"]["windows"]
    api._option_request.reset_mock()
    context, levels=session_context("SPY",NOW,api,None)
    assert not levels and api._option_request.call_count==1
    assert context["PRE"]["attempts"]["Webull M5"]["status"]=="budget cooling down"


def test_prewarm_is_distinct_from_paid_window():
    opened=rth_bounds(NOW.date())[0]
    monitor=Mock()
    for lead,ref_warm,paid in ((36,False,None),(35,True,None),(31,True,None),(30,True,"PREMARKET"),(0,False,"OPEN")):
        check=opened-lead*MINUTE
        assert context_window(check) is ref_warm and planning_window(check)==paid
    scan_plans(monitor,None,None,None,now_fn=lambda:opened-35*MINUTE, watchlist=fresh_watch())
    monitor.prewarm.assert_called_once_with(SYMBOLS,opened-35*MINUTE)
    monitor.premarket.assert_not_called()
    monitor.daily.assert_not_called()
    assert not context_window(opened.replace(day=5))  # Saturday


def test_prewarm_and_later_context_do_not_delay_or_requeue_paid_plan(tmp_path,monkeypatch):
    opened=rth_bounds(NOW.date())[0]
    early=opened-35*MINUTE
    clock=[early]
    start,release=Event(),Event()
    journal=Journal(tmp_path/"isolated.db",dsn="")
    monitor=ScenarioMonitor(journal,clock=lambda:clock[0],webull=Feed())
    defi=etf_context
    def slow(now,provider,symbols,carried):
        start.set()
        assert release.wait(4)
        return defi(now,provider,symbols,carried=carried)
    monkeypatch.setattr("gemini_strategy.etf_context",slow)
    def anchored(symbol,now,*args):
        return {"RTH": {"source":"Webull"}},{"RTH open":100,"RTH high":104,"RTH low":95,"RTH close":101}
    monkeypatch.setattr("gemini_strategy.session_context",anchored)
    day=NOW.date().isoformat()
    try:
        scan_plans(monitor,None,None,None,now_fn=lambda:early, watchlist=fresh_watch())
        assert start.wait(1)
        clock[0]=opened-30*MINUTE
        scan_plans(monitor,None,None,None,now_fn=lambda:clock[0], watchlist=fresh_watch())
        # #134 holds the three chart-backed drafts until 09:20 ET.
        assert "SPY" not in monitor.pending
        clock[0]=opened-10*MINUTE
        scan_plans(monitor,None,None,None,now_fn=lambda:clock[0], watchlist=fresh_watch())
        job=monitor.pending["SPY"].result(timeout=1)
        assert job["state"]=="queued" and job["input"]["stage"]=="Premarket"
        data=job["input"]
        assert "Extended-hours ETF reference" not in data["sessions"]
        release.set()
        monitor._etf_task.result(timeout=2)
        memo={}
        monitor._attach_reference(memo,"SPY",day,clock[0]-MINUTE)
        assert not memo  # Prewarm data had not finished by that clock.
        monitor._attach_reference(memo,"SPY",day,clock[0])
        assert "Extended-hours ETF reference" in memo
        monitor.draft("SPY",day,clock[0]+MINUTE)
        with journal.connection() as db:
            same=monitor.jobs.session_plan(db,"SPY",day)
        assert same["id"]==job["id"] and same["input"]==data  # No paid revision or retroactive plan input.
        choices=openai_schema("plan",data)["properties"]["legs"]["properties"]["A"]["properties"]["trigger"]["enum"]
        assert set(choices)=={"none","RTH open","RTH high","RTH low","RTH close"}
    finally:
        release.set()
        monitor.close()
    view=AppTest.from_string("import streamlit as st\nfrom gemini_views import scenario_panel\nscenario_panel(st.session_state.ctx)")
    from types import SimpleNamespace
    view.session_state["ctx"]=SimpleNamespace(ticker="SPY",session=NOW.date(),now=NOW,preview=False,journal=journal)
    view.run()
    assert not view.exception
    labels=" ".join(x.value for x in view.caption)
    assert "broker context only" in labels and "from 1m data" in labels and "Overnight" in labels and "Premarket" in labels
    assert any("1h: up" in x.value and "3m: up" in x.value for x in view.caption)

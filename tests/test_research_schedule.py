"""Frozen exchange-clock tests: historical calculations never start while trading."""
from datetime import datetime, date, timezone
import sys
from zoneinfo import ZoneInfo

import pytest
import research_schedule as schedule

ET=ZoneInfo("America/New_York")


def at(day, hour, minute=0, second=0):
    return datetime(*day, hour, minute, second, tzinfo=ET)


@pytest.mark.parametrize("day",[(2026,12,29),(2026,7,6)])
def test_normal_globex_break_and_dst(day):
    assert not schedule.research_allowed(at(day,8))
    assert not schedule.research_allowed(at(day,10))
    assert not schedule.research_allowed(at(day,16,59,59))
    assert schedule.research_allowed(at(day,17))
    assert schedule.research_allowed(at(day,17,59,59))
    assert not schedule.research_allowed(at(day,18))


def test_early_close_and_weekend():
    # XNYS standard early close after Thanksgiving. CMES holiday hours
    # come from the repository calendar, not an assumed 17:00 close.
    from market_session import rth_bounds
    from futures_lab.sessions import bounds
    d=date(2026,11,27)
    cash_close=rth_bounds(d)[1]
    futures_close=bounds(d)[1]
    assert cash_close.astimezone(ET).hour==13
    assert not schedule.research_allowed(at((2026,11,27),10))
    assert schedule.research_allowed(max(cash_close, futures_close))
    assert schedule.research_allowed(at((2026,12,26),12))


def test_completed_dates_respect_actual_close_and_holidays():
    d="2026-12-29"
    assert not schedule.completed_date(d,at((2026,12,29),15,59,59))
    assert schedule.completed_date(d,at((2026,12,29),16))
    assert not schedule.completed_date(d,at((2026,12,29),16),futures=True)
    assert schedule.completed_date(d,at((2026,12,29),17),futures=True)
    assert not schedule.completed_date("2026-12-25",at((2026,12,29),17))
    assert not schedule.completed_date("broken",at((2026,12,29),17))
    assert not schedule.research_allowed(datetime(2026,12,29,17))


def test_calendar_failure_fails_closed(monkeypatch):
    def bad(*args):
        raise RuntimeError("calendar unavailable")
    monkeypatch.setattr(schedule,"session_state",bad)
    assert not schedule.research_allowed(at((2026,12,29),17))
    monkeypatch.setattr(schedule,"rth_bounds",bad)
    assert not schedule.completed_date("2026-12-29",at((2026,12,29),17))


class FakeStreamlit:
    def __init__(self):
        self.session_state={}
        self.captions=[]
        self.tables=[]
    def subheader(self,*args,**kwargs): pass
    def caption(self,value): self.captions.append(value)
    def dataframe(self,data,**kwargs): self.tables.append(data)
    def info(self,*args,**kwargs): pass


def test_futures_reports_skip_all_historical_io_and_use_saved_summary(monkeypatch):
    from futures_lab import time_view
    st=FakeStreamlit()
    monkeypatch.setitem(sys.modules,"streamlit",st)
    monkeypatch.setattr(schedule,"research_allowed",lambda now: False)
    def forbidden(*args,**kwargs):
        pytest.fail("historical query, ranking or analysis during market")
    monkeypatch.setattr(time_view,"_select",forbidden)
    monkeypatch.setattr(time_view,"windows",forbidden)
    time_view.paper_panel(forbidden, "MES")
    assert not st.tables
    assert any("No after-close calculation" in c for c in st.captions)
    recorded=[{"Symbol":"MES","Net P/L ($)":42.0}]
    schedule.save_summary(st,"futures_tod_paper_MES","MES · Dec 28",recorded,at((2026,12,28),17))
    schedule.save_summary(st,"futures_tod_learning","MES · Dec 28",recorded,at((2026,12,28),17))
    time_view.paper_panel(forbidden,"MES")
    time_view.learning_panel(forbidden)
    assert st.tables==[recorded,recorded]
    assert any("2026-12-28 17:00:00 ET" in c for c in st.captions)
    assert any("not refreshed during trading" in c for c in st.captions)


def test_after_close_research_can_start(monkeypatch):
    from futures_lab import time_view
    st=FakeStreamlit()
    monkeypatch.setitem(sys.modules,"streamlit",st)
    monkeypatch.setattr(schedule,"research_allowed",lambda now: True)
    calls=[]
    def select(*args):
        calls.append(args[-1])
    monkeypatch.setattr(time_view,"_select",select)
    time_view.paper_panel(object(),"MNQ")
    time_view.learning_panel(object())
    assert calls==["futures_tod_paper_MNQ","futures_tod_learning"]

def test_live_poll_does_not_read_or_decode_research_metadata():
    import sqlite3
    from paper_dashboard import _read_paper_meta
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE qd_paper_meta(key TEXT, body TEXT)")
    db.executemany("INSERT INTO qd_paper_meta VALUES (?,?)",[
        ("heartbeat",'"2026-12-29T15:00:00Z"'),
        ("review:2026-12-28",'{"day":"2026-12-28","pnl":10}'),
        ("unrelated", "not JSON"),
    ])
    reports, meta = _read_paper_meta(db)
    assert reports == [{"day":"2026-12-28","pnl":10}]
    assert meta == {"heartbeat":"2026-12-29T15:00:00Z"}
    db.execute("INSERT INTO qd_paper_meta VALUES (?,?)",("review:broken","not JSON"))
    reports, live_meta = _read_paper_meta(db,include_reports=False)
    assert reports == []
    assert live_meta == meta
    db.close()

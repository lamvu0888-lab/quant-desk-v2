"""Synthetic clock and market inputs only. No network clients or order calls."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
import json
from unittest.mock import Mock

import pytest

from futures_lab.engine import STRATEGIES, DAILY, research_signals, replay
from futures_lab.sessions import ET, bounds, phase, window
from futures_lab.worker import KIND, advance, blank, cycle, collect
from futures_proxy import activity
from research_journal import Journal
from schwab_stream import FuturesStream, CHART
from tests.test_schwab_stream import INFO, ms
from tests_futures_lab import series, signal, book
from webull_feed import WebullFeedStore
from tradytics_feed import Snapshot, Feed

M = timedelta(minutes=1)
DAY = date(2026,12,14)
OPEN,CLOSE = bounds(DAY)


def et(value):
    return datetime.fromisoformat(value).replace(tzinfo=ET).astimezone(timezone.utc)


@pytest.mark.parametrize("value",["2026-12-13 18:00","2026-12-13 23:59","2026-12-14 00:00",
                                  "2026-12-14 08:14","2026-12-14 09:30","2026-12-14 16:59"])
def test_one_trade_date(value):
    assert window(et(value))==(DAY,OPEN,CLOSE)
    assert CLOSE-OPEN==23*60*M


@pytest.mark.parametrize("value",["2026-12-11 18:00","2026-12-12 13:45","2026-12-13 17:59",
                                  "2026-12-14 17:00","2026-12-14 17:59","2026-12-24 14:00",
                                  "2026-12-24 18:00","2026-12-25 11:00","2027-01-01 10:00"])
def test_closed_no_reads(value,tmp_path,monkeypatch):
    now=et(value)
    assert phase(now)=="Closed"
    monkeypatch.setattr("futures_lab.worker.datetime",SimpleNamespace(now=lambda tz:now))
    api=Mock()
    cycle(Journal(tmp_path/"db",dsn=""),None,api,now)
    api.client._get.assert_not_called()


def test_dst_and_holiday():
    for day,hour in ((date(2026,3,9),22),(date(2026,11,2),23)):
        start,end=bounds(day)
        assert start.hour==hour and end-start==23*60*M
    assert bounds(date(2026,12,24))[1] <= et("2026-12-24 13:15")
    assert window(et("2026-12-14 18:00"))[0] == date(2026,12,15)
    with pytest.raises(ValueError): window(datetime(2026,12,14))


def test_midnight_guard_and_close():
    n=STRATEGIES[0]
    s=blank(str(DAY))
    at=et("2026-12-13 23:59:50")
    s["pending"][n]=signal(at)
    s["trades"][n]=[dict(pnl=-DAILY)]
    later=at+timedelta(seconds=15)
    advance("MES",s,[],book(later),later,OPEN,CLOSE)
    assert not s["positions"] and s["rejections"]["risk/price gate"]==1
    s=blank(str(DAY))
    s["pending"][n]=signal(CLOSE-7*M)
    at=CLOSE-7*M+timedelta(seconds=2)
    advance("MES",s,[],book(at),at,OPEN,CLOSE)
    assert n in s["positions"]
    advance("MES",s,[],None,CLOSE-4*M,OPEN,CLOSE)
    advance("MES",s,[],book(CLOSE),CLOSE,OPEN,CLOSE)
    assert n in s["positions"] and not s["trades"][n]


def bars_from(start,n):
    return [dict(b,time=(start+(i+1)*M).isoformat(),delta=None) for i,b in enumerate(series(n))]


def test_gaps_and_cash_anchor():
    bars=bars_from(OPEN,75)
    assert research_signals(bars,OPEN)[1:]==(75,True)
    assert research_signals(bars[:10]+bars[12:],OPEN)[1:]==(63,False)
    assert research_signals(bars[:40]+bars[60:],OPEN)[0]=={}
    cash=et("2026-12-14 09:30")
    assert research_signals(bars+bars_from(cash,23),OPEN,cash)[1:]==(23,True)
    # A complete overnight replay may trade on either side of midnight.
    result=replay("MES",bars_from(OPEN,1380),OPEN,CLOSE,cash)
    assert result["status"]=="complete" and not result["open_unresolved"]


def test_webull_rolling_history_and_proxy_isolation():
    now=OPEN+2*M
    raw={"symbol":"MESZ6","delay_minutes":0,"result":[dict(series(1)[0],time=OPEN.isoformat())]}
    assert not activity(raw,None,"MESZ6",now,DAY)
    points=activity(raw,None,"MESZ6",now,DAY,session_bounds=(OPEN,CLOSE))
    assert len(points)==1 and points[0]["delta"] is None
    def feed(points):
        return Feed(Snapshot(dict(contract="MESZ6",points=points),dict(symbol="MESZ6",globex=True,delay_minutes=0),now))
    assert WebullFeedStore._refresh_delay(None,"futures",feed(points).snapshot)<90
    s=blank(str(DAY))
    bars=bars_from(OPEN,480)
    for start,end in ((0,419),(61,480)):
        collect("MES",s,feed(bars[start:end]),[],None,OPEN,CLOSE,OPEN+end*M)
    assert len(s["bars"])==480
    with pytest.raises(ValueError,match="revised"):
        collect("MES",s,feed([dict(bars[-1],volume=0)]),[],None,OPEN,CLOSE,OPEN+480*M)


def test_overnight_socket_no_cash_stream(monkeypatch):
    f=FuturesStream(Mock())
    f.lab_bars(DAY,"MES","/MESZ26")
    frames=[{"response":[dict(requestid=i,service=k,content={"code":0})]} for i,k in enumerate(["ADMIN",CHART],1)]
    frames.append(dict(data=[dict(service=CHART,content=[{"key":"/MESZ26","1":ms(OPEN),"2":6000,"3":6001,"4":5999,"5":6000,"6":10}])]))
    monkeypatch.setattr("schwab_stream.clock",lambda:OPEN+M)
    ws=Mock()
    ws.recv.side_effect=lambda timeout:json.dumps(frames.pop(0))
    f._listen(ws,INFO,"fixture",DAY,lambda:bool(frames) or not f.lab_cache,(OPEN,CLOSE))
    sent=[json.loads(c.args[0])["requests"][0] for c in ws.send.call_args_list]
    assert [r["command"] for r in sent]==["LOGIN","SUBS"]
    assert sent[1]["parameters"]["keys"]=="/MESZ26"
    assert len(f.lab_bars(DAY,"MES","/MESZ26"))==1 and f.book is None


def test_worker_restart_at_midnight(tmp_path,monkeypatch):
    j=Journal(tmp_path/"db",dsn="")
    now=et("2026-12-13 23:59:50")
    monkeypatch.setattr("futures_lab.worker.datetime",SimpleNamespace(now=lambda tz:now))
    bars=bars_from(OPEN,359)
    f=FuturesStream(Mock())
    raw={}
    for root in ("MES","MNQ"):
        code="/"+root+"Z26"
        f.lab_bars(DAY,root,code)
        f.lab_cache[code]={b["time"]:b for b in bars}
        raw["/"+root]=dict(symbol="/"+root,assetMainType="FUTURE",realtime=True,
            reference=dict(futureIsActive=True,futureActiveSymbol=code),
            quote=dict(bidPrice=6000,askPrice=6000.25,bidSize=1,askSize=1,quoteTime=ms(now)))
    api=SimpleNamespace(client=SimpleNamespace(_get=lambda *a:raw),paper_stream=f)
    cycle(j,None,api,now)
    now+=timedelta(seconds=15)
    api.paper_stream=FuturesStream(Mock())
    for obj in raw.values(): obj["quote"]["quoteTime"]=ms(now)
    cycle(j,None,api,now)
    for root in ("MES","MNQ"):
        records=j.records(root,KIND)
        assert len(records)==1 and records[0]["scope"]==str(DAY)
        s=records[0]["payload"]
        assert s["quote_count"]==2 and len(s["bars"])==359 and s["real_trading"] is False


def test_read_only_drain_cannot_extend_fills(monkeypatch):
    from market_session import rth_bounds
    f=FuturesStream(Mock())
    f.lab_bars(DAY,"MES","/MESZ26")
    f._start=Mock()
    monkeypatch.setattr("schwab_stream.clock",lambda:OPEN+M)
    f.start_lab(DAY,OPEN,CLOSE,lambda:True)
    assert f._start.call_args.args[2]==rth_bounds(DAY)[0]+timedelta(seconds=10)
    monkeypatch.setattr("schwab_stream.clock",lambda:CLOSE-M)
    f.start_lab(DAY,OPEN,CLOSE,lambda:True)
    assert f._start.call_args.args[2]==CLOSE+M
    assert f._start.call_args.args[3]==(OPEN,CLOSE)
    s=blank(str(DAY))
    s["pending"][STRATEGIES[0]]=signal(CLOSE-M)
    advance("MES",s,[],book(CLOSE),CLOSE,OPEN,CLOSE)
    assert not s["positions"] and not s["pending"]


def test_live_lab_latest_and_history(tmp_path):
    from streamlit.testing.v1 import AppTest
    from futures_lab.worker import save
    path=tmp_path/"lab.db"
    j=Journal(path,dsn="")
    def add(day,n):
        s=blank(str(day))
        s["evaluations"][STRATEGIES[0]]=n
        save(j,"MES",str(day),bounds(day)[0],s)
    add(DAY,1)
    a=AppTest.from_string(f"""
import streamlit as st
from futures_lab.view import render
from research_journal import Journal
@st.fragment(run_every=15)
def panel():
    render(Journal({str(path)!r},dsn=""))
panel()
""",default_timeout=20).run()
    assert not a.exception and a.metric[0].value=="1"
    add(date(2026,12,15),2)
    a.run()
    assert not a.exception and a.metric[0].value=="2"
    a.selectbox(key="futures_lab_session_MES").set_value(str(DAY)).run()
    assert not a.exception and a.metric[0].value=="1"

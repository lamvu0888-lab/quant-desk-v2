"""Read-only market-data mocks and disposable paper journal only."""
from datetime import date, datetime, timedelta, timezone
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock
import time

import pytest

from futures_lab.engine import SPEC, STRATEGIES, time_of
from futures_lab.sessions import bounds
from futures_lab.worker import KIND, blank, save, cycle
from futures_lab.fast_execution import Coordinator, FastPaperExecution, check_pending, CHECK_SECONDS, QUOTE_SECONDS
from research_journal import Journal
from tests_futures_lab import signal

DAY="2026-12-21"
OPEN,CLOSE=bounds(date.fromisoformat(DAY))
AT=OPEN+timedelta(minutes=30)
A=STRATEGIES[0]

def raw(root,at,*,realtime=True,contract=None,ask=6000,**extra):
    return {"/"+root:dict(assetMainType="FUTURE",symbol="/"+root,realtime=realtime,
        reference=dict(futureIsActive=True,futureActiveSymbol=contract or "/"+root+"H27",futureMultiplier=SPEC[root]),
        quote=dict(bidPrice=ask-.25,askPrice=ask,bidSize=1,askSize=1,quoteTime=int(at.timestamp()*1000),**extra))}

def setup(tmp_path,root="MES",*,status="Schwab · verified bars and quote",at=AT):
    j=Journal(path=tmp_path/"paper.db",dsn="")
    c=Coordinator()
    s=blank(DAY)
    s.update(contract="/"+root+"H27",version="futures-paper.1-globex.1",status=status,bar_source="Schwab",
             bars=[dict(time=at.isoformat(),open=6000,high=6001,low=5999,close=6000,volume=10)],
             opened=OPEN.isoformat(),closed=CLOSE.isoformat(),last_bar=at.isoformat())
    s["pending"][A]=signal(at)
    save(j,root,DAY,at,s)
    c.observe(root,DAY,s)
    return j,c,s

def read(j,root="MES"):
    return j.records(root,KIND,scope=DAY,limit=1)[0]["payload"]

def check(j,c,raw_book,now,root="MES",received=None,stop=lambda:False,lock=lambda:None):
    return check_pending(j,c,root,DAY,OPEN,CLOSE,raw_book,received or now,lambda:now,lock,stop)

@pytest.mark.parametrize("root",["MES","MNQ"])
def test_fresh_paper_fill_once(tmp_path,root):
    j,c,s=setup(tmp_path,root)
    now=AT+timedelta(milliseconds=250)
    assert not check(j,c,raw(root,AT),now,root)
    assert check(j,c,raw(root,now),now,root)
    filled=read(j,root)
    p=filled["positions"][A]
    assert not filled["pending"] and p["fill"]==6000 and p["signal_to_decision_ms"]==250
    assert p["execution_path"]=="fast-250ms" and p["paper_decided_at"]==now.isoformat()
    assert filled["real_trading"] is False and filled["evaluations"][A]==0 and not filled["trades"][A]
    assert len(j.records(root,"futures_book_v1"))==1
    assert not check(j,c,raw(root,now),now,root)
    assert len(read(j,root)["decisions"])==1

@pytest.mark.parametrize("failure",["delayed","contract","stale","future","spread","size","blocked","stop","lock"])
def test_no_unverified_fill(tmp_path,failure):
    status="data blocked: stale bars" if failure=="blocked" else "Schwab · verified bars and quote"
    j,c,s=setup(tmp_path,status=status)
    now=AT+timedelta(seconds=7)
    obj=raw("MES",now)
    if failure=="delayed":obj=raw("MES",now,realtime=False)
    if failure=="contract":obj=raw("MES",now,contract="/MESM27")
    if failure=="stale":obj=raw("MES",AT+timedelta(seconds=1))
    if failure=="future":obj=raw("MES",now+timedelta(seconds=1))
    if failure=="spread":obj["/MES"]["quote"]["bidPrice"]=5998
    if failure=="size":obj["/MES"]["quote"]["askSize"]=0
    if failure=="lock":
        with pytest.raises(RuntimeError):
            check(j,c,obj,now,lock=lambda:(_ for _ in ()).throw(RuntimeError("lock lost")))
    else:
        assert not check(j,c,obj,now,stop=lambda:failure=="stop")
    assert read(j)["pending"] and not read(j)["positions"]

def test_expiry_and_session_cutoff(tmp_path):
    j,c,s=setup(tmp_path)
    now=AT+timedelta(seconds=66)
    assert check(j,c,{},now)
    assert read(j)["rejections"]["expired signal"]==1 and not read(j)["positions"]
    assert not check(j,c,raw("MES",CLOSE),CLOSE)

def test_new_quote_risk_gate(tmp_path):
    j,c,s=setup(tmp_path)
    now=AT+timedelta(seconds=1)
    assert check(j,c,raw("MES",now,ask=6002),now)
    assert not read(j)["positions"] and read(j)["rejections"]["risk/price gate"]==1

def test_scan_merge_does_not_lose_concurrent_fast_fill(tmp_path,monkeypatch):
    j,c,s=setup(tmp_path)
    now=AT+timedelta(seconds=1)
    monkeypatch.setattr("futures_lab.worker.datetime",SimpleNamespace(now=lambda tz:now))
    from futures_lab import worker
    collect=worker.collect
    def concurrent(root,staged,*args):
        if root=="MES":
            assert check(j,c,raw(root,now),now)
        return collect(root,staged,*args)
    monkeypatch.setattr(worker,"collect",concurrent)
    stream=SimpleNamespace(lab_bars=lambda day,root,code:s["bars"] if root=="MES" else [])
    api=SimpleNamespace(client=SimpleNamespace(_get=lambda *args:raw("MES",now)),paper_stream=stream)
    cycle(j,None,api,now,coordinator=c)
    latest=read(j)
    assert A in latest["positions"] and not latest["pending"] and len(latest["decisions"])==1
    assert latest["positions"][A]["execution_path"]=="fast-250ms"

def test_timer_independent_of_slow_scan_and_bounded_api(tmp_path,monkeypatch):
    j,c,s=setup(tmp_path)
    stop=Event()
    entered=Event()
    release=Event()
    start=time.monotonic()
    def clock():return AT+timedelta(seconds=time.monotonic()-start)
    def slow(*a,**kw):
        entered.set()
        assert release.wait(5)
    monkeypatch.setattr("futures_lab.fast_execution.cycle",slow)
    calls=[]
    def fetch(*a):
        calls.append(time.monotonic())
        return raw("MES",clock() if len(calls)>1 else AT)
    api=SimpleNamespace(client=SimpleNamespace(_get=fetch))
    service=FastPaperExecution(j,None,api,clock,lambda:None,stop)
    service.coord=c
    service.start()
    try:
        assert entered.wait(2)
        deadline=time.monotonic()+4
        while time.monotonic()<deadline and not read(j)["positions"]:
            time.sleep(.025)
        assert read(j)["positions"] and not release.is_set()
        assert len(calls)==2
        assert calls[1]-calls[0]>=QUOTE_SECONDS-.015
        assert CHECK_SECONDS==.25
    finally:
        stop.set();release.set();service.close()

def test_idle_execution_no_api(tmp_path):
    j=Journal(path=tmp_path/"db",dsn="")
    stop=Event();api=Mock()
    service=FastPaperExecution(j,None,api,lambda:AT,lambda:None,stop)
    t=Thread(target=service.execution_loop);t.start()
    try:time.sleep(.55)
    finally:stop.set();t.join(timeout=2)
    assert not t.is_alive()
    api.client._get.assert_not_called()

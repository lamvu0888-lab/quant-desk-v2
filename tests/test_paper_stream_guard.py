"""No external providers. Local journal, synthetic frames and completed minutes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import schwab_stream as stream
from futures_lab import engine, worker
from futures_lab.control import feed_caption
from paper_stream_guard import (BUSY, CONFLICT, KEY, UNKNOWN, UNAVAILABLE,
                                GuardError, Lease, disconnect)
from research_journal import Journal
from tests.test_globex import DAY, OPEN, CLOSE, M, bars_from
from tests.test_schwab_stream import INFO, ms


@pytest.fixture
def journal(tmp_path):
    j = Journal(tmp_path/"lease.db", dsn="")
    with j.connection() as db:
        db.execute("CREATE TABLE qd_paper_meta(key TEXT PRIMARY KEY, body TEXT NOT NULL)")
    return j


def seed(j, body):
    with j.connection() as db:
        db.execute("INSERT OR REPLACE INTO qd_paper_meta VALUES (?,?)", (KEY,json.dumps(body)))


def test_competing_claims_and_stale_release(journal):
    a,b = Lease(journal), Lease(Journal(journal.path, dsn=""))
    def claim(lease):
        try:
            lease.change("claim", DAY)
            return True
        except GuardError as exc:
            assert str(exc)==BUSY
            return False
    with ThreadPoolExecutor(2) as pool:
        wins = list(pool.map(claim, [a,b]))
    assert sum(wins)==1
    old,new = (a,b) if wins[0] else (b,a)
    old.change("renew",DAY)
    seed(journal,[old.worker,int(time.time())-1,""])
    new.change("claim",DAY)
    for op in ("release","renew"):
        with pytest.raises(GuardError,match=UNAVAILABLE):
            old.change(op,DAY)
    new.change("release",DAY)
    old.change("claim",DAY)


@pytest.mark.parametrize("reason",[CONFLICT,UNKNOWN])
def test_restart_pause_and_expiry(journal,reason):
    day = (datetime.now(timezone.utc)+timedelta(hours=24)).date()
    a = Lease(journal)
    a.change("claim",day)
    a.change("release",day,reason)
    b = Lease(Journal(journal.path, dsn=""))
    with pytest.raises(GuardError,match=reason):
        b.change("claim",day)
    seed(journal,["",int(time.time())-1,reason])
    b.change("claim",day)


@pytest.mark.parametrize("msg",["other connection settings invalid",
                                "another session may exist","duplicate subscription"])
def test_false_positive(msg):
    assert disconnect({"notify":[{"msg":msg}]}) == UNKNOWN
    assert disconnect({"response":[{"content":{"code":0,"msg":msg}}]}) is None
    assert disconnect({"notify":[{"heartbeat":"123"}]}) is None


def test_conflict_and_redaction(journal,monkeypatch,capsys):
    frames = [{"response":[{"service":"ADMIN","requestid":"1","content":{"code":0}}]},
              {"notify":[{"msg":"duplicate session","private":"SECRET"}]}]
    ws = Mock()
    ws.recv.side_effect=lambda timeout:json.dumps(frames.pop(0))
    connect=Mock()
    connect.return_value.__enter__=Mock(return_value=ws)
    def closing(*args):
        with pytest.raises(GuardError,match=CONFLICT):
            Lease(journal).change("claim",day)
        return False
    connect.return_value.__exit__=Mock(side_effect=closing)
    monkeypatch.setattr("websockets.sync.client.connect",connect)
    monkeypatch.setattr(stream,"preferences",lambda t:(INFO,"SECRET"))
    day=(datetime.now(timezone.utc)+timedelta(days=1)).date()
    for _ in range(2):
        f=stream.FuturesStream(None,journal=journal)
        f._run(day,lambda:True)
        assert f.reason==CONFLICT
    assert connect.call_count==1 and connect.return_value.__exit__.call_count==1
    requests=[json.loads(c.args[0])["requests"][0] for c in ws.send.call_args_list]
    assert [r["command"] for r in requests]==["LOGIN","SUBS","SUBS"]
    out=capsys.readouterr().out
    assert "SECRET" not in out and "age_s=" in out and "worker=" in out and CONFLICT in out
    assert disconnect({"response":[{"content":{"code":7,"msg":"duplicate login"}}]})==CONFLICT


@pytest.mark.parametrize("bad",[[],["",0,"bad"],["bad",0,""],["",9999999999,UNKNOWN]])
def test_invalid_state_fails_before_provider(journal,monkeypatch,bad):
    seed(journal,bad)
    prefs=Mock()
    monkeypatch.setattr(stream,"preferences",prefs)
    for j in (None,journal):
        f=stream.FuturesStream(None,journal=j)
        f._run(DAY,lambda:True)
        assert f.reason==UNAVAILABLE
    prefs.assert_not_called()


@pytest.mark.parametrize("root",["MES","MNQ"])
def test_fresh_quote_stale_bars_and_display(tmp_path,monkeypatch,root):
    j=Journal(tmp_path/"bars.db",dsn="")
    now=OPEN+3*M
    monkeypatch.setattr(worker,"datetime",SimpleNamespace(now=lambda tz:now))
    f=stream.FuturesStream(None)
    code="/"+root+"Z26"
    f.lab_bars(DAY,root,code)
    bars=bars_from(OPEN,3)
    f.lab_cache[code]={b["time"]:b for b in bars}
    f.reason=CONFLICT
    q=dict(bidPrice=6000,askPrice=6000.25,bidSize=1,askSize=1,quoteTime=ms(now))
    raw={"/"+root:dict(symbol="/"+root,assetMainType="FUTURE",realtime=True,
        reference=dict(futureIsActive=True,futureActiveSymbol=code),quote=q)}
    api=SimpleNamespace(client=SimpleNamespace(_get=lambda *a:raw),paper_stream=f)
    worker.cycle(j,None,api,now)
    now+=2*M
    q["quoteTime"]=ms(now)
    worker.cycle(j,None,api,now)
    s=j.records(root,worker.KIND)[0]["payload"]
    assert s["quote"] and s["status"]=="data blocked: stale bars"
    assert s["bars"]==bars and not s["pending"] and not s["positions"]
    assert s["mode"]=="PAPER_ONLY" and s["real_trading"] is False
    line=feed_caption(s)
    assert "provider session conflict" in line and "18:03:00 ET" in line and "stale bars" in line
    assert "none" in feed_caption(worker.blank(str(DAY)))
    s["real_trading"]=True
    with pytest.raises(ValueError,match="paper-only"):
        worker.advance(root,s,bars,None,now,OPEN,CLOSE)


def test_gap_warmup_and_anchor(monkeypatch):
    bars=bars_from(OPEN,30)
    tail=bars[:3]+bars[8:]
    assert engine.research_signals(tail[:-1],OPEN)==({},21,False)
    seen=[]
    actual=engine.evaluate
    def probe(window):
        seen.append(len(window))
        return actual(window)
    monkeypatch.setattr(engine,"evaluate",probe)
    assert engine.research_signals(tail,OPEN)[1:]==(22,False)
    assert seen==[22]
    monkeypatch.setattr(engine,"evaluate",lambda w:{"Breakout retest":1,"Session pattern":2})
    assert engine.research_signals(tail,OPEN)[0]=={"Breakout retest":1}
    assert engine.research_signals(bars,OPEN)[0]["Session pattern"]==2
    s=worker.blank(str(DAY))
    s.update(contract="/MESZ26",bars=tail,bar_source="Schwab")
    worker.collect("MES",s,None,bars,None,OPEN,CLOSE,OPEN+30*M)
    assert s["bars"]==tail


@pytest.mark.parametrize("root",["MES","MNQ"])
def test_exact_freshness_boundaries_and_first_resumed_signal(monkeypatch,root):
    code="/"+root+"Z26"
    bars=bars_from(OPEN,30)
    tail=bars[:3]+bars[8:]
    s=worker.blank(str(DAY))
    s.update(contract=code,bar_source="Schwab")
    now=OPEN+30*M
    q=dict(bidPrice=6000,askPrice=6000.25,bidSize=1,askSize=1,quoteTime=ms(now))
    raw={"/"+root:dict(symbol="/"+root,assetMainType="FUTURE",realtime=True,
        reference=dict(futureIsActive=True,futureActiveSymbol=code),quote=q)}
    assert worker.quote(root,raw,now+timedelta(seconds=5),code)
    assert worker.quote(root,raw,now+timedelta(seconds=5.001),code) is None
    worker.advance(root,s,tail[:-1],None,now-M,OPEN,CLOSE)
    assert s["continuous_minutes"]==21 and not s["pending"]
    from tests_futures_lab import signal
    candidate=dict(signal(now),reason="fixture")
    candidate.pop("seen_at")  # The worker stamps a newly observed signal.
    monkeypatch.setattr(engine,"evaluate",lambda window:{"Breakout retest":candidate})
    worker.advance(root,s,tail,None,now,OPEN,CLOSE)
    assert s["continuous_minutes"]==22 and not s["anchor_complete"]
    assert s["evaluations"]["Breakout retest"]==1 and not s["positions"]
    worker.advance(root,s,tail,None,now,OPEN,CLOSE)
    assert s["evaluations"]["Breakout retest"]==1



def test_socket_loses_lease_before_processing_frame(journal,monkeypatch):
    from contextlib import nullcontext
    ws = Mock()
    f = stream.FuturesStream(None,journal=journal)
    now = [0.]
    monkeypatch.setattr(stream,"time",SimpleNamespace(monotonic=lambda:now[0]))
    monkeypatch.setattr(stream,"preferences",lambda t:(INFO,"fixture"))
    monkeypatch.setattr("websockets.sync.client.connect",lambda *a,**kw:nullcontext(ws))
    def lose(timeout):
        now[0] += 26
        seed(journal,["a"*16,int(time.time())+80,""])
        return json.dumps({"response":[{"requestid":1,"service":"ADMIN","content":{"code":0}}]})
    ws.recv.side_effect=lose
    f._run(DAY,lambda:True)
    assert f.reason==UNAVAILABLE and ws.send.call_count==1 and f.book is None
    with pytest.raises(GuardError,match=BUSY):
        Lease(journal).change("claim",DAY)


def test_unrelated_notify_is_not_a_conflict():
    assert disconnect({"notify":[{"msg":"no other sessions active"}]}) is None
    assert disconnect({"notify":[{"msg":"service available","description":"duplicate session"}]}) is None
    assert disconnect({"notify":[{"msg":"session terminated"}]})==UNKNOWN
    assert disconnect({"response":[{"content":{"code":0,"msg":"duplicate session"}}]}) is None
    assert "PRIVATE" not in feed_caption({"status":"data blocked: PRIVATE","stream_reason":"PRIVATE"})


@pytest.mark.parametrize("root",["MES","MNQ"])
def test_public_stalled_panel(journal,root):
    from streamlit.testing.v1 import AppTest
    s=worker.blank(str(DAY))
    s.update(bars=bars_from(OPEN,3),bar_source="Schwab",stream_reason=CONFLICT,
             status="data blocked: stale bars",continuous_minutes=3,anchor_complete=False)
    worker.save(journal,root,str(DAY),OPEN+5*M,s)
    app=AppTest.from_string(f"""
import sqlite3
from futures_lab.control import public_book
public_book(lambda:sqlite3.connect({str(journal.path)!r}),{root!r})
""",default_timeout=20).run()
    assert not app.exception
    captions=" ".join(c.value for c in app.caption)
    assert "18:03:00 ET" in captions and "provider session conflict" in captions
    assert "stale bars" in captions and "Warming up" not in captions

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
import time

import paper_engine
import paper_push as push
from tests.test_ranked_paper_path import trade, START, CODE, snap, desk

NOW = START + timedelta(seconds=2)


def test_real_entry_path(monkeypatch):
    sender = push.Sender("x"*30, "y"*30)
    monkeypatch.setattr(time, "time", NOW.timestamp)
    row = dict(trade(), id="a")
    monkeypatch.setattr(paper_engine, "snapshot_quotes", lambda *a: snap(NOW))
    paper_engine.attempt_entry(row, desk(NOW), None, False, lambda: NOW,
                               remaining_risk=100, pending_alert=sender)
    assert row["state"]=="OPEN"
    sender.emit("FILLED", row)
    _, pending = sender.queue.get_nowait()
    _, fill = sender.queue.get_nowait()
    assert "SPY 675 CALL 11/16/26" in pending[1] and "Unfilled" in pending[2]
    assert pending[4] == START.timestamp()+30
    assert "Filled 2 @ $2.40" in fill[2]


def test_no_repeats_stale_or_mutation(monkeypatch):
    row = dict(trade(), id="a")
    copy = deepcopy(row)
    sender = push.Sender("x"*30, "y"*30)
    monkeypatch.setattr(time, "time", NOW.timestamp)
    sender.emit("PENDING",row)
    sender.emit("PENDING",row)
    assert row == copy and sender.queue.qsize()==1
    assert push.notice("PENDING",row,NOW.timestamp()+31) is None
    monkeypatch.setattr(time,"time",lambda: NOW.timestamp()+40)
    sender.http = None
    assert sender.send(*sender.queue.get_nowait()) is False


def test_exits_cancellation_swing():
    t = dict(trade(),reason="Expired")
    assert "No fill · Expired" in push.notice("CANCELLED",t,0)[2]
    t.update(contract=CODE,remaining=1,fills=[dict(at=NOW.isoformat(),bid=3.2,qty=1,reason="TP1")])
    assert push.notice("EXIT",t,0)[0]=="PARTIAL EXIT"
    assert push.notice("EXIT",dict(t,remaining=0),0)[0]=="FINAL EXIT"
    t.update(option_code=CODE, mode="Swing",variant="Baseline",option_entry=3.4,option_exit=4.5,
             option_opened=NOW.isoformat(), option_closed=NOW.isoformat())
    assert "$3.40" in push.notice("SWING_FILLED",t,0)[2]
    assert "$4.50" in push.notice("SWING_EXIT",t,0)[2]


def test_api_and_secret_boundaries(monkeypatch,capsys):
    monkeypatch.delenv("QD_PUSH_TOKEN",raising=False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL",raising=False)
    assert push.start() is None
    s = push.Sender("x"*30,"y"*30)
    posted = []
    def post(url,**kw):
        posted.append((url,kw))
        return SimpleNamespace(status_code=200,json=lambda:dict(status=1))
    s.http.post=post
    s.emit("TEST",{})
    assert s.send(*s.queue.get_nowait())
    assert posted[0][0]==push.URL and posted[0][1]["allow_redirects"] is False
    assert "Latency check only" in posted[0][1]["data"]["message"]
    s.http.post=lambda *a,**k: SimpleNamespace(status_code=400)
    s.emit("TEST",{})
    assert not s.send(*s.queue.get_nowait()) and s.disabled
    assert "x"*30 not in capsys.readouterr().out


def test_separate_destinations(monkeypatch):
    d = push.Discord("https://discord.com/api/webhooks/123/FAKE?thread_id=567")
    p = push.Sender("x"*30, "y"*30)
    push.Channels([d,p]).emit("TEST",{})
    assert d.queue is not p.queue and p.queue.qsize()==1
    def receive(url, **kw):
        assert kw["params"]=={"wait":"true","thread_id":"567"}
        assert not kw["json"]["allowed_mentions"]["parse"]
        assert "token" not in kw["json"] and "x"*30 not in str(kw)
        return SimpleNamespace(status_code=200,json=lambda:dict(id="fake"))
    monkeypatch.setattr(d.http, "post", receive)
    assert d.send(*d.queue.get_nowait())
    assert p.queue.qsize()==1

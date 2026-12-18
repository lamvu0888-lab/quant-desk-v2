import pytest,json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from tests.test_schwab_stream import DAY,OPEN,CLOSE,INFO,ms,M
from schwab_stream import CHART,LEVEL,FuturesStream
from futures_lab.stream_bars import ingest,history
from futures_lab.worker import cycle,KIND
from research_journal import Journal

def msg(code="/MESH27",offset=0):
    return {"service":CHART,"content":[{"key":code,"1":ms(OPEN+M*offset),"2":6000,"3":6001,"4":5999,"5":6000,"6":10}]}

def test_subscribe_isolated(monkeypatch):
    f=FuturesStream(Mock())
    f.lab_bars(DAY,"MES","/MESH27")
    f.lab_bars(DAY,"MNQ","/MNQH27")
    frames=[{"response":[dict(requestid=i,service=k,content={"code":0})]} for i,k in enumerate(["ADMIN",LEVEL,CHART,CHART],1)]
    frames.append(dict(data=[msg()]))
    monkeypatch.setattr("schwab_stream.clock",lambda:OPEN+M)
    ws=Mock()
    ws.recv.side_effect=lambda timeout:json.dumps(frames.pop(0))
    f._listen(ws,INFO,"fixture",DAY,lambda:bool(frames) or not f.lab_cache)
    sent=[json.loads(c.args[0])["requests"][0] for c in ws.send.call_args_list]
    assert [r["command"] for r in sent]==["LOGIN","SUBS","SUBS","ADD"]
    assert sent[3]["parameters"]["keys"]=="/MESH27,/MNQH27"
    assert f.lab_bars(DAY,"MES","/MESH27")[0]["close"]==6000
    with pytest.raises(ValueError): f.lab_bars(DAY,"MES","/MESZ26")

def test_reject_ambiguous():
    cache={}
    def push(row): ingest(cache,{"/MESH27"},row,OPEN+M,(OPEN,CLOSE))
    for item in [msg("/MES"),msg("/MESZ26"),msg(offset=1),dict(msg(),delayed=True)]:
        push(item)
    assert not cache
    push(msg())
    bad=msg();bad["content"][0]["5"]=6001
    push(bad)
    with pytest.raises(ValueError):history([],list(cache["/MESH27"].values()),OPEN,CLOSE,OPEN+M)

def test_live_cycle_no_webull(tmp_path,monkeypatch):
    now=OPEN+M+timedelta(seconds=2)
    monkeypatch.setattr("futures_lab.worker.datetime",SimpleNamespace(now=lambda tz:now))
    f=FuturesStream(Mock())
    raw={}
    for root in ("MES","MNQ"):
        code="/"+root+"H27"
        f.lab_bars(DAY,root,code)
        raw["/"+root]=dict(symbol="/"+root,assetMainType="FUTURE",realtime=True,
            reference=dict(futureIsActive=True,futureActiveSymbol=code),
            quote=dict(bidPrice=6000,askPrice=6000.25,bidSize=1,askSize=1,quoteTime=ms(now)))
    j=Journal(tmp_path/"f.db",dsn="")
    api=SimpleNamespace(client=SimpleNamespace(_get=lambda *a:raw),paper_stream=f)
    cycle(j,None,api,now)
    assert j.records("MES",KIND)[0]["payload"]["quote_count"]==1
    ingest(f.lab_cache,{"/MESH27"},msg(),now,(OPEN,CLOSE))
    cycle(j,None,api,now)
    s=j.records("MES",KIND)[0]["payload"]
    assert s["bar_source"]=="Schwab" and len(s["bars"])==1 and s["quote_count"]==1
    assert not j.records("MNQ",KIND)[0]["payload"]["bars"]
    with pytest.raises(ValueError): history([],s["bars"],OPEN,CLOSE,now+M*3)

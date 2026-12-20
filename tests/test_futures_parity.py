"""All tests use fixture quotes and temporary journals; no external orders or API."""
from datetime import timedelta
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from futures_lab import parity, parity_ai
from futures_lab.parity_flow import Sampler
from futures_lab.parity_view import history,early_comparison
from futures_lab.engine import SPEC,STRATEGIES,entry
from futures_lab.worker import execute_pending,execute_exits,save,advance,cycle
from futures_lab.fast_execution import Coordinator,check_pending
from test_futures_fast_execution import AT,OPEN,CLOSE,DAY,raw,setup,read,check,A
from tests_futures_lab import signal,series

def fixture_bars(n=30,delta=True):
    from tests_futures_lab import OPEN as fixture_open
    data=series(n)
    for b in data:
        from futures_lab.engine import time_of
        b["time"]=(OPEN+(time_of(b["time"])-fixture_open)).isoformat()
        if not delta:b["delta"]=None
    return data

def ctx():
    return dict(state="Observed",symbol="MES",regime="Trend",direction=1,velocity=2,
                high=6020,low=5980,bar=AT.isoformat(),cross_market={},profile=None,minutes_left=120)

@pytest.mark.parametrize("root",list(SPEC))
@pytest.mark.parametrize("direction",[1,-1])
def test_fast_exit_and_same_original_price(tmp_path,root,direction):
    j,c,s=setup(tmp_path,root);c.fast_exits=True
    if direction==-1:
        s["pending"][A]=dict(signal(AT),side=-1,stop=6002,target=5996)
        save(j,root,DAY,AT,s)
    now=AT+timedelta(seconds=1)
    assert check(j,c,raw(root,now),now,root);opened=read(j,root)
    assert c.targets(DAY)[root]==(None,True)
    t=now+timedelta(milliseconds=250); ask=6004.25 if direction==1 else 5996
    reference=deepcopy(opened);from futures_lab.worker import quote
    execute_exits(root,reference,quote(root,raw(root,t,ask=ask),t,opened["contract"]),t,OPEN,CLOSE)
    assert check(j,c,raw(root,t,ask=ask),t,root)
    actual=read(j,root)
    assert not actual["positions"] and len(actual["trades"][A])==1
    assert actual["trades"][A][0]["pnl"]==reference["trades"][A][0]["pnl"]
    assert actual["trades"][A][0]["exit_execution_path"]=="fast-250ms"
    assert actual["trades"][A][0]["exit_reason"]=="target"
    assert not check(j,c,raw(root,t,ask=ask),t,root)
    assert not c.targets(DAY)

@pytest.mark.parametrize("kind",["stale","wrong-contract","wide-spread","lock","feed-blocked","stop","cutoff"])
def test_fast_exit_integrity(tmp_path,kind):
    j,c,s=setup(tmp_path);c.fast_exits=True
    now=AT+timedelta(seconds=1)
    assert check(j,c,raw("MES",now),now);opened=read(j)
    t=now+timedelta(seconds=7)
    payload=raw("MES",t,ask=5997.75)
    if kind=="stale":payload=raw("MES",now,ask=5997.75)
    if kind=="wrong-contract":payload=raw("MES",t,ask=5997.75,contract="/MESM27")
    if kind=="wide-spread":payload["/MES"]["quote"]["askPrice"]=6001
    if kind=="feed-blocked":
        opened["status"]="data blocked: stale bars";save(j,"MES",DAY,now,opened)
        assert check(j,c,payload,t)
        assert read(j)["trades"][A][-1]["exit_reason"]=="stop";return
    if kind=="lock":
        with pytest.raises(RuntimeError):check(j,c,payload,t,lock=lambda:(_ for _ in ()).throw(RuntimeError("lost lock")))
    elif kind=="cutoff":
        assert not check(j,c,raw("MES",CLOSE,ask=5997.75),CLOSE)
    else:assert not check(j,c,payload,t,stop=lambda:kind=="stop")
    assert read(j)["positions"]

def test_context_no_fabricated_missing_inputs_and_profile():
    bars=fixture_bars(delta=False)
    c=parity.context("MES",bars,OPEN,None,AT+timedelta(seconds=1))
    assert c["state"]=="Observed" and c["cvd"] is None and c["dom_imbalance"] is None
    assert c["profile"]["method"]=="minute-bar approximation"
    assert c["profile"]["through"]==bars[-3]["time"]
    assert c["quality"]["Exact volume-at-price"]=="Unavailable"
    d=parity.context("MNQ",fixture_bars(),OPEN,None,AT+timedelta(seconds=1))
    assert d["cvd"] is not None and d["cvd"]["units"]=="contracts"
    assert parity.context("MES",bars,OPEN,None,AT+timedelta(seconds=90))["state"]=="Collecting evidence"
    assert parity.context("MES",bars[1:],OPEN,None,AT)["profile"] is None

def test_dynamic_target_only_research_no_stop_or_score_change():
    base=signal(AT); original=deepcopy(base)
    x,why=parity.variant(A,base,ctx())
    assert not why and base==original and x["target"]!=base["target"]
    assert x["stop"]==base["stop"] and x["score"]==base["score"] and entry("MES",x,x["entry"])["qty"]==1
    x,why=parity.variant(A,base,dict(ctx(),direction=-1))
    assert x is None and why=="opposing trend"
    x,why=parity.variant(A,base,dict(ctx(),high=6001))
    assert x is None and why=="insufficient target room"
    x,why=parity.variant(A,base,dict(ctx(),cross_market={"MNQ":{"side":-1},"SPX":{"side":-1}}))
    assert x is None and why=="aligned opposing cross-market evidence"

def test_research_variant_separate_and_post_observation_only(tmp_path,monkeypatch):
    j,c,s=setup(tmp_path); c.parity=True;c.fast_exits=True
    p=parity.blank(DAY,s["contract"],AT)
    monkeypatch.setattr(parity,"context",lambda *args:ctx())
    monkeypatch.setattr(parity,"research_signals",lambda *args:({A:signal(AT)},30,True))
    parity.advance("MES",p,fixture_bars(),None,AT,OPEN,CLOSE,None,{})
    p["status"]="Forward paper research";s["parity"]=p
    save(j,"MES",DAY,AT,s);c.observe("MES",DAY,s)
    t=AT+timedelta(seconds=1)
    assert not check(j,c,raw("MES",AT),t)
    assert check(j,c,raw("MES",t),t)
    state=read(j)
    assert A in state["positions"] and A in state["parity"]["positions"]
    assert state["positions"][A]["target"]!=state["parity"]["positions"][A]["target"]
    t+=timedelta(seconds=1)
    assert check(j,c,raw("MES",t,ask=6010),t)
    state=read(j)
    assert len(state["trades"][A])==len(state["parity"]["trades"][A])==1
    from futures_lab.performance import realized
    assert realized(state["trades"])==round(state["trades"][A][0]["pnl"]*100)

def test_existing_session_research_starts_next_bar(tmp_path,monkeypatch):
    j,c,s=setup(tmp_path);c.parity=True
    s["bars"][0]["delta"]=None;save(j,"MES",DAY,AT,s)
    from futures_lab import worker
    now=AT+timedelta(seconds=1)
    monkeypatch.setattr(worker,"datetime",SimpleNamespace(now=lambda tz:now))
    stream=SimpleNamespace(lab_bars=lambda day,root,code:s["bars"] if root=="MES" else [])
    api=SimpleNamespace(client=SimpleNamespace(_get=lambda *args:raw("MES",now)),paper_stream=stream)
    cycle(j,None,api,now,coordinator=c)
    latest=read(j)
    assert latest["parity"]["initial_bar"]==s["last_bar"]
    assert not latest["parity"]["pending"] and not latest["parity"]["positions"]

def test_provisional_real_quote_only(monkeypatch):
    p=parity.blank(DAY,"/MESH27",AT)
    monkeypatch.setattr(parity,"context",lambda *args:dict(ctx(),high=6000,low=5998))
    monkeypatch.setattr(parity,"research_signals",lambda *args:({},30,True))
    from futures_lab.worker import quote
    t=AT+timedelta(seconds=5)
    parity.advance("MES",p,fixture_bars(),quote("MES",raw("MES",t,ask=6000.5),t,"/MESH27"),t,OPEN,CLOSE,None,{})
    assert parity.EARLY in p["pending"] and not p["positions"]
    # Cannot fill from the same observation.
    execute_pending("MES",p,quote("MES",raw("MES",t,ask=6000.5),t,"/MESH27"),t,OPEN,CLOSE)
    assert not p["positions"]
    t+=timedelta(seconds=1)
    execute_pending("MES",p,quote("MES",raw("MES",t,ask=6000.5),t,"/MESH27"),t,OPEN,CLOSE)
    assert parity.EARLY in p["positions"]

def test_sampled_flow_missing_trade_fields_not_zero():
    s=Sampler();s.ingest(raw("MNQ",AT),AT)
    assert s.features("MNQ","/MNQH27",AT,AT) is None

def test_ai_schema_and_budgeted_request_dedup(tmp_path,monkeypatch):
    from gemini_advisor import OpenAIAdvisor
    answer={"summary":"Conditional", "A":"Wait for break above observed edge", "B":"Wait for break below observed edge",
            "C":"Range", "strategies":{n:{"minimum_r":1.35,"target_r":1.8,"reason":"Research only"} for n in STRATEGIES}}
    assert parity_ai.validated(answer)==answer
    bad=deepcopy(answer);bad["strategies"][A]["target_r"]=10
    with pytest.raises(ValueError):parity_ai.validated(bad)
    j,c,s=setup(tmp_path)
    p=parity.blank(DAY,s["contract"],AT);p.update(context=ctx(),status="Forward paper research",plan=[])
    s["parity"]=p
    client=object.__new__(OpenAIAdvisor);client.key="fixture";client.model="fixture";client.effort="low";client.get=lambda *a:None
    client.post=None;client.lookup=None
    calls=[]
    def structured(*a,**kw):calls.append(a);return answer,0
    monkeypatch.setattr("openai_intelligence.structured",structured)
    assert parity_ai.request(j,"MES",DAY,s,AT,client,lambda:None)
    assert not parity_ai.request(j,"MES",DAY,s,AT,client,lambda:None)
    assert len(calls)==1 and len(j.records("MES",parity_ai.RESULT))==1
    assert not s["parity"]["positions"] and not s["parity"]["pending"]

def test_history_missing_partial_not_zero():
    p=parity.blank(DAY,"/MESH27",AT)
    p.update(status="Closed",coverage_partial=True,first_valid_bar=AT.isoformat(),context=ctx())
    s={"mode":"PAPER_ONLY","real_trading":False,"status":"closed","positions":{},"trades":{k:[] for k in STRATEGIES},"parity":p}
    rows,partial=history([{"scope":DAY,"payload":s}])
    assert partial==1 and all(row["Research P/L"] is None for row in rows)

def test_sampled_flow_actual_last_print_classification_and_gap():
    s=Sampler()
    for i,sec in enumerate(range(1,60,8)):
        t=AT+timedelta(seconds=sec)
        obj=raw("MNQ",t,ask=6000+i*.25)
        obj["/MNQ"]["quote"].update(tradeTime=int(t.timestamp()*1000),lastPrice=6000+i*.25,lastSize=1,totalVolume=100+i)
        s.ingest(obj,t)
    end=AT+timedelta(minutes=1)
    x=s.features("MNQ","/MNQH27",end,end)
    assert x and x["cvd"]>0 and 0<x["coverage"]<=1
    assert s.features("MNQ","/MNQM27",end,end) is None
    assert s.features("MNQ","/MNQH27",end,end+timedelta(seconds=20)) is None

def test_paper_and_learning_panel_smoke():
    from streamlit.testing.v1 import AppTest
    app=AppTest.from_string("""
import streamlit as st
from futures_lab.parity import blank
from futures_lab.parity_view import panel, learning
from futures_lab.worker import blank as baseline
from datetime import datetime, timezone
s=baseline("2026-12-21")
p=blank("2026-12-21","/MESH27",datetime(2026,12,20,23,tzinfo=timezone.utc))
p["status"]="Forward paper research"
p["context"]={"state":"Observed","regime":"Range","quality":{"DOM":"Optional · unavailable"}}
s["parity"]=p
panel(st,s)
class Saved:
    def records(self,root,kind,**kw):
        return [{"scope":"2026-12-21","payload":s}] if kind=="futures_lab_session_v1" else []
learning(Saved())
""",default_timeout=20).run()
    assert not app.exception
    assert any("Enhanced futures research" in x.label for x in app.expander)
    assert any("Futures intelligence comparison" in x.value for x in app.subheader)

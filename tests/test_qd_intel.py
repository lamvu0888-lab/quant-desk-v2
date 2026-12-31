import csv
from datetime import datetime,timezone
import json
import sqlite3
import subprocess
import sys
from time import perf_counter
import numpy as np
import pytest

from market_session import rth_bounds
from qd_intel.__main__ import publish
from qd_intel.archive import reader,load_day
from qd_intel.models import (TRANSITION,regime,pressure,garch,volatility,option_tails,
                             stress_matrix,context,daily)
from qd_intel.report import report,summary,extras
from qd_intel.tail import drawdowns,quantiles
from qd_intel.evaluate import observations,trade_review,forecast
from qd_intel.view import parse


def iso(x):
    return datetime.fromtimestamp(x,timezone.utc).isoformat()


def fixture(day="2025-01-02",symbol="SPY",count=390):
    o,c = rth_bounds(day)
    t = o.timestamp()
    rng = np.random.default_rng(int(day.replace("-","")))
    p = 500*np.exp(np.cumsum(rng.normal(0,.0004,count)))
    bars = [dict(t=t+60*(i+1),open=v,low=v-.05,high=v+.05,close=v,volume=10) for i,v in enumerate(p.tolist())]
    return dict(day=day,start=t,end=c.timestamp(),bars=bars,symbol=symbol,source="Synthetic test")


def test_viewer_is_light():
    subprocess.run([sys.executable,"-c",
        "import sys,qd_intel.view; assert not set(sys.modules)&{'scipy','numpy','psycopg','qd_intel.models','torch','streamlit','requests'}"],check=True)


def test_regime_and_volatility():
    assert np.allclose(TRANSITION.sum(axis=1),1)
    r = np.diff(np.log([b["close"] for b in fixture()["bars"]]))
    a = regime(r)
    assert sum(a["filtered"].values())==pytest.approx(1)
    assert 0<=a["change_mass"]<=1
    assert set(volatility(r))=={"Rolling","HAR-RV","HAR + jump"}
    assert "GARCH" in garch(r)
    assert regime(r[:10])=={} and not garch(np.zeros(250))


def test_horizon_integrity():
    row = fixture()
    left = observations(row["bars"],row["end"])
    first = left[0]
    for b in row["bars"]:
        if b["t"]>first["t"]:
            b["close"]*=.8 if first["y"]==2 else 1.2
    right = observations(row["bars"],row["end"])
    assert first["x"]==right[0]["x"] and first["y"]!=right[0]["y"]
    row = fixture()
    del row["bars"][-4]
    s = summary(row)
    assert s["contiguous"]==3 and s["regime"]=={} and s["status"]=="Partial history"
    assert not any(x["h"]=="close" and "y" in x for x in observations(row["bars"],row["end"]))


def test_quotes():
    q = [[i,100,101,10+i,10,1] for i in range(31)]
    assert pressure(q,30)["sampled pressure 30s"]==30
    a = pressure(q,30,True)
    assert a["buy intensity/s"]>a["sell intensity/s"] and a["OFI 5s"]==5
    assert not pressure(q,40)
    with pytest.raises(ValueError):
        pressure(q[::-1],30,True)


def test_context():
    chain = {"spot":100,"discount":1,"calls":[[85,16],[90,12],[100,6],[110,2],[120,0]]}
    cdf = option_tails(chain)
    assert 0<cdf["-5%"]<cdf["+5%"]<1
    chain["calls"][2][1] = 14
    with pytest.raises(ValueError):
        option_tails(chain)
    d = dict(actual=2,consensus=1,surprise_sd=.5,matched=True,liquidity_usd=100,hedge_usd=-25,
             implied_var=.04,forecast_var=.03,vix1d=22,vix9d=20)
    assert context(d)["Signed hedge / liquidity"]==-.25 and context(d)["Release surprise (z)"]==2
    assert context({})=={}
    assert stress_matrix(np.tile(np.linspace(0,1,30)[:,None],(1,5)))==pytest.approx(100)
    r = fixture()
    at = r["start"]+60
    r["inputs"] = [dict(kind="intraday",at=iso(at),received=iso(at+1),source="Tradytics",data=d)]
    assert extras(r,at+2)=={}
    r["inputs"][0]["source"]="other"
    assert extras(r,at)=={} and extras(r,at+2) and extras(r,at+200)=={}


def test_daily():
    p = np.exp(np.cumsum(np.random.default_rng(20).normal(0,.02,6000)))
    assert daily(p) and drawdowns(p)[0]["windows"]>200
    assert drawdowns(p)[0]["estimate"]>=0
    assert "estimate" not in drawdowns(p)[2]


def test_real_adapter(tmp_path):
    path = tmp_path/"db"
    d = fixture(count=1)
    b = d["bars"][0]
    t = b["t"]
    sig = dict(symbol="SPY",session=d["day"],source="Webull",preview=False,price=b["close"],
               at=iso(t),processed=iso(t+2),quality={"price":"observed completed 1m"},version="3.0-shadow.3")
    with sqlite3.connect(path) as db:
        db.execute("create table qd25_observation(symbol,kind,scope,origin,payload)")
        for preview in (True,False):
            data = dict(signal=dict(sig,preview=preview),ohlcv=b,received=iso(t+1))
            db.execute("insert into qd25_observation values(?,?,?,?,?)",
                       ("SPY","v3_scan",d["day"],iso(t+3),json.dumps(data)))
        f = dict(session=d["day"],contract="/MESH25",mode="PAPER_ONLY",real_trading=False,
                 version="futures-paper.1-globex.1",trades={},bars=[dict(time=iso(t),open=5000,high=5002,
                 low=4999,close=5001,volume=5)])
        db.execute("insert into qd25_observation values(?,?,?,?,?)",
                   ("MES","futures_lab_session_v1",d["day"],iso(d["end"]),json.dumps(f)))
    with reader(path) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn[0].execute("delete from qd25_observation")
        a = load_day(conn,"SPY",d["day"],d["end"])
        assert len(a["bars"])==1 and a["rejected"]==1
        assert len(load_day(conn,"MES",d["day"],d["end"])["bars"])==1
        with pytest.raises(ValueError):
            load_day(conn,"SPY",d["day"],t)


def test_trade_and_snapshot(tmp_path):
    rows = [dict(day=f"2025-01-{i//4+1:02}",variant="ORB",symbol="SPY",minute=i%4,
                 side=1,entry=500,stop=499,target=502,R=2 if i%3 else -1,reason="closed") for i in range(60)]
    a = trade_review(rows)[0]
    assert a["pf"]==4 and a["test_n"]==16
    doc = report([fixture()],rows)
    publish(doc,tmp_path/"test.json")
    assert parse((tmp_path/"test.json").read_bytes())["mode"]=="SHADOW"
    with pytest.raises(ValueError):
        parse(b"x"*600000)
    with pytest.raises(ValueError):
        parse(json.dumps(dict(doc,mode="LIVE")).encode())


def test_walk_forward():
    days = [fixture(f"2025-01-{n:02}") for n in (2,3,6,7,8,10,13,14,15,16,17,21)]
    doc = report(days)
    scores = doc["symbols"]["SPY"]["forecasts"]
    assert len(scores)==5
    for s in scores:
        assert s["test_rows"]>100 and sum(s["last_down_range_up"])==pytest.approx(1)
        assert s["regression_quantiles_bp"]==sorted(s["regression_quantiles_bp"])
    assert parse(json.dumps(doc,allow_nan=False).encode())["mode"]=="SHADOW"


def test_forward_frozen_and_stale():
    from qd_intel.forward import Stream,freeze
    days = [fixture(f"2025-01-{n:02}") for n in (2,3,6,7,8,10,13,14,15,16,17,21)]
    model = freeze([observations(d["bars"],d["end"]) for d in days],days[-1]["day"])
    assert len(model)==5
    stream = Stream({"SPY":model})
    for day in ("2025-01-21","2025-01-22"):
        row = fixture(day)
        for b in row["bars"][:35]:
            msg = dict(symbol="SPY",source="synthetic",completed=True,bar=dict(b,end=iso(b["t"])),received=iso(b["t"]+1))
            result = stream.step(msg,b["t"]+2)
        assert bool(result["forecasts"])==(day>"2025-01-21")
    assert sum(result["forecasts"]["5"])==pytest.approx(1)
    with pytest.raises(ValueError):
        stream.step(msg,b["t"]+2)
    with pytest.raises(ValueError):
        Stream({}).step(msg,b["t"]+120)
    b = row["bars"][40]
    msg.update(bar=dict(b,end=iso(b["t"])),received=iso(b["t"]+1))
    assert stream.step(msg,b["t"]+2)["count"]==1


def test_contract_reset_and_bad_books():
    from qd_intel.forward import Stream
    s = Stream({})
    for i,b in enumerate(fixture(count=3)["bars"]):
        msg = dict(symbol="MES",source="synthetic",completed=True,contract="MESH25" if i<2 else "MESM25",
                   bar=dict(b,end=iso(b["t"])),received=iso(b["t"]))
        assert s.step(msg,b["t"])["count"]==[1,2,1][i]
    assert not pressure([[10,1,2,3,4],[11,1,2,3,4]],18)
    with pytest.raises(ValueError):
        pressure([[10,1,2,3,4],[11,2,1,3,4]],11)


def test_streamlit_empty_and_populated(tmp_path):
    from streamlit.testing.v1 import AppTest
    doc = report([fixture(),fixture(symbol="MES")])
    publish(doc,tmp_path/"research.json")
    app = AppTest.from_string("import streamlit as st\nfrom qd_intel.view import render\nrender(st)").run()
    assert not app.exception
    app = AppTest.from_string("import streamlit as st\nfrom qd_intel.view import show,parse\n"
             +f"show(st,parse(open({str(tmp_path/'research.json')!r},'rb').read()))").run()
    assert not app.exception
    app.selectbox[0].select("MES").run()
    assert not app.exception and len(app.metric)>=3


def test_depth_and_independent_context():
    from qd_intel.models import depth_events
    data = dict(depth=[[0,1,1,1,"add",3],[3,2,2,1,"cancel",4],[5,3,2,1,"add",2]])
    assert depth_events(data,5)["bid replenishment ratio"]==.5
    data["depth"][1][1]=4
    with pytest.raises(ValueError):
        depth_events(data,5)
    inputs = dict(low_unemployment=.1,cape=.9,core_inflation=.3,inverted_curve=.7,ism=.4,private_deficit=.6)
    assert context(inputs)["Fundamental vulnerability"]==pytest.approx(50)

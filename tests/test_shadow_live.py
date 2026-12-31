import json
from datetime import datetime,timezone,timedelta
import os
import pytest
from qd_intel import live as l

DAY="2025-01-21"
T=int(l.stamp(DAY+"T15:30:00+00:00"))
O=T-3600


def quotes(t=T,sym="MES"):
    for i in range(31):
        seen=t-i*60-10
        bid=5900+(i%7)*.25
        yield l.iso(seen),json.dumps(dict(observed=l.iso(seen),at=l.iso(seen-1),
             contract="/"+sym+"H25",source="Schwab",bid=bid,ask=bid+.25,bid_size=3,ask_size=2))


def test_stamp_book_forecasts_and_rejections():
    rows=list(quotes())
    pts=l.extract("MES",DAY,O,T,rows)
    r=l.forecast("MES",pts,T,T+5400)
    assert r["n"]==30 and r["context"]["imbalance"]==.2
    assert set(r["forecasts"])=={"5","15","30","60","close"}
    for f in r["forecasts"].values():
        assert abs(f["down"]+f["flat"]+f["up"]-1)<.00001
        assert 0<=f["loss_1pct"]<=1
    assert not l.extract("MNQ",DAY,O,T,rows)
    assert T not in l.extract("MES",DAY,O,T-20,rows)
    assert not l.forecast("MES",pts,T+60,T+5400)
    pts[T-60]=(5900,"/MESM25",{},l.iso(T-65))
    assert not l.forecast("MES",pts,T,T+5400)
    for bad in ({"preview":True},{"source":"demo"},{"ask":6100},{"at":l.iso(T-45)}):
        assert not l.point("MES",DAY,O,rows[0][0],dict(json.loads(rows[0][1]),**bad))


def test_cash_context_and_provider_change():
    def sample(t):
        return dict(received=l.iso(t+5),signal=dict(at=l.iso(t),processed=l.iso(t+9),
            price=600,source="Webull",version="3.0-shadow.3",session=DAY,symbol="SPY",
            preview=False,quality={"price":"observed completed 1m","gamma":"modeled","netflow":"observed"},
            features={"gex":77,"net_value":25},freshness={"gamma":l.iso(t),"netflow":l.iso(t)}),
            ohlcv=dict(open=601,high=602,low=599,close=600),context={"gex":77})
    for t,expected in [(O+600,False),(T,True)]:
        d=sample(t)
        assert bool(l.point("SPY",DAY,O,l.iso(t+10),d)[3])==expected
        d["signal"]["preview"]=True
        assert not l.point("SPY",DAY,O,l.iso(t+10),d)
    d=sample(T)
    d["signal"]["freshness"]["gamma"]=l.iso(T-600)
    assert "gex" not in l.point("SPY",DAY,O,l.iso(T+10),d)[3]
    pts={T-i*60:(600,"Schwab" if i==7 else "Webull",{},l.iso(T-i*60+10)) for i in range(31)}
    assert l.forecast("SPY",pts,T,T+5400)["n"]==28
    assert not l.forecast("SPY",{T:pts[T]},T,T+5400)["forecasts"]


class DB:
    def __init__(self):
        self.written=[]
        self.reads=[]
    def execute(self,sql,args):
        if sql==l.READ:
            self.reads.append(args)
        else:
            assert sql==l.SAVE and args[2]==l.KIND and len(args[-1])<=2048
            self.written.append(args)
        return self
    def fetchall(self):
        s=self.reads[-1][0]
        return list(quotes(T-7200,s)) if s in l.FUT else []


def test_premarket_never_reads_cash_or_backfills():
    db=DB()
    now=T-7200+47
    result=l.collect(db,now,{},lambda:now)
    assert set(result)==set(l.FUT) and len(db.reads)==len(db.written)==2
    assert all(x["session"]=="premarket" and x["forecasts"] for x in result.values())
    assert not l.collect(db,now,{},lambda:now+7)
    assert not l.collect(db,now+12,{},lambda:now+12)
    assert not l.collect(db,now-86400,{},lambda:now-86400)  # MLK holiday
    assert l.slot("MES",DAY,T)==l.slot("MES","2025-02-25",T+35*86400)


def test_no_start_when_disabled(monkeypatch):
    monkeypatch.setenv("QD_SHADOW_DISABLED","1")
    assert not l.launch("x")


def test_readout():
    from streamlit.testing.v1 import AppTest
    app=AppTest.from_string("""import streamlit as st
from qd_intel.panel import render
render(st,dict(rows={"SPY":dict(asof=1,session="cash",source="Webull",n=0,forecasts={})}))
""").run()
    assert not app.exception and app.warning


@pytest.mark.skipif(not os.getenv("QUANT_DESK_TEST_PG_DSN"),reason="requires disposable CI postgres")
def test_insert_once():
    import psycopg
    with psycopg.connect(os.environ["QUANT_DESK_TEST_PG_DSN"]) as db:
        db.execute("CREATE TEMP TABLE qd25_observation (id text primary key,symbol text,kind text,scope text,origin text,payload text)")
        for body in ("first","duplicate"):
            db.execute(l.SAVE,("test","MES",l.KIND,DAY,l.iso(T),body))
        assert db.execute("SELECT payload FROM qd25_observation").fetchone()==("first",)


def test_automatic_display_without_upload():
    from streamlit.testing.v1 import AppTest
    app=AppTest.from_string("""import streamlit as st
import time
from qd_intel.panel import render
from qd_intel import view
row=dict(asof=time.time(),session="premarket",source="/MESH27",n=30,
         forecasts={"15":dict(up=.4,flat=.2,down=.4,loss_1pct=.002)})
render(st,dict(rows={"MES":row}))
view.render(st)
""").run()
    assert not app.exception and len(app.table)==2
    assert not app.get("file_uploader") and not app.button and not app.code
    assert "MES" in app.table[0].value["Symbol"].tolist()

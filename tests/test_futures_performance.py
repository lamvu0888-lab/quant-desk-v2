import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from futures_lab.control import report
from futures_lab.engine import STRATEGIES
from futures_lab.performance import performance, prior_realized, cards
from futures_lab.worker import blank, KIND

NOW=datetime(2026,12,18,14,tzinfo=timezone.utc)
DAY="2026-12-18"
A,B=STRATEGIES[:2]


def session(root="MES"):
    s=blank(DAY)
    code=f"/{root}H27"
    s["contract"]=code
    s["trades"][A]=[dict(pnl=10.25),dict(pnl=-3.50)]
    s["positions"][A]=dict(qty=1,side=1,fill=6000.,contract=code,filled_at=(NOW-timedelta(minutes=1)).isoformat())
    s["quote"]=dict(source="Schwab",contract=code,at=NOW.isoformat(),observed=NOW.isoformat(),
                    bid=6001.,ask=6001.25,bid_size=3,ask_size=3)
    s["replay"]=dict(pnl=99999)
    s["pending"][B]=dict(pnl=99999)
    return s


@pytest.mark.parametrize("root,long,short",[("MES",250,-875),("MNQ",-50,-500)])
def test_bid_ask_and_commissions(root,long,short):
    s=session(root)
    perf=performance(root,s,NOW,100)
    assert (perf.session,perf.realized,perf.unrealized,perf.total)==(675,775,long,775+long)
    s["positions"][B]=dict(s["positions"][A],side=-1)
    perf=performance(root,s,NOW,100)
    assert perf.marks=={A:long,B:short}
    assert perf.total==775+long+short
    assert sum(row["Session P/L ($)"] for row in report(s,perf.marks))==(675+long+short)/100
    assert "Realized P/L" in cards(perf,cumulative=True)


@pytest.mark.parametrize("bad",[{"contract":"/MESM27"},{"bid_size":0},{"source":"demo"},{"ask":6000},
                                 {"ask":6002.5},{"ask":6001.15},{"bid":float("nan")},
                                 {"at":(NOW-timedelta(seconds=6)).isoformat()}])
def test_no_invented_marks(bad):
    s=session()
    s["quote"].update(bad)
    p=performance("MES",s,NOW)
    assert p.realized==675 and p.unrealized is None and p.total is None


def test_no_mark_no_position_and_unresolved():
    s=session()
    assert performance("MES",s,NOW+timedelta(seconds=46)).total is None
    s["quote"]=None
    assert performance("MES",s,NOW).total is None
    s["positions"]={}
    p=performance("MES",s,NOW)
    assert p.unrealized==0 and p.total==675
    s["status"]="prior session unresolved; entries blocked"
    assert performance("MES",s,NOW).total is None
    s["real_trading"]=True
    with pytest.raises(ValueError): performance("MES",s,NOW)


def test_history_scope_and_public_dashboard(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    path=tmp_path/"paper.sqlite"
    def connect(): return sqlite3.connect(path)
    with connect() as db:
        db.execute("create table qd25_observation(symbol,kind,scope,origin,payload)")
        for day,root,amount in [("2026-12-17","MES",10),("2026-12-17","MNQ",120),
                                (DAY,"MES",15.25),(DAY,"MNQ",-2)]:
            s=blank(day)
            s["trades"][A]=[dict(pnl=amount)]
            db.execute("insert into qd25_observation values(?,?,?,?,?)",(root,KIND,day,NOW.isoformat(),json.dumps(s)))
    assert prior_realized(connect,"MES",DAY)==1000
    assert prior_realized(connect,"MNQ",DAY)==12000
    monkeypatch.setenv("MONITOR_JOURNAL_PATH",str(path))
    monkeypatch.setenv("MONITOR_JOURNAL_DSN","")
    app=AppTest.from_file("../paper_dashboard.py",default_timeout=30).run()
    for root,total in [("MES","+$25.25"),("MNQ","+$118.00")]:
        app.segmented_control(key="paper_market").set_value(root).run()
        assert not app.exception
        assert any(total in x.proto.body and "Unrealized P/L" in x.proto.body for x in app.get("html"))
    with connect() as db:
        db.execute("update qd25_observation set payload=json_set(payload,'$.real_trading',1) where scope<?",(DAY,))
    with pytest.raises(ValueError): prior_realized(connect,"MES",DAY)

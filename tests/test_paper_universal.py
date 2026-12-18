import os
import sqlite3
import json
from pathlib import Path
import pytest
from futures_lab.control import latest, latency, report
from futures_lab.worker import KIND, blank
from futures_lab.engine import STRATEGIES
from futures_lab.evaluation import simulate, bootstrap
from streamlit.testing.v1 import AppTest

def test_reports(tmp_path,monkeypatch):
    p=tmp_path/"db"
    connect=lambda: sqlite3.connect(p)
    s=blank("2026-12-17")
    with connect() as db:
        db.execute("create table qd25_observation(symbol,kind,scope,origin,payload)")
        db.execute("insert into qd25_observation values(?,?,?,?,?)",("MES",KIND,s["session"],"2026-12-17T16:00:00Z",json.dumps(s)))
    assert latest(connect,"MNQ") is None
    assert latest(connect,"MES")[2]==s
    assert all(r["Net ($)"] is None for r in report(s))
    assert latency(s)["Samples"]==0
    s["trades"][STRATEGIES[0]].append(dict(pnl=10,filled_at="2026-12-17T16:00:00Z",seen_at="2026-12-17T15:59:59Z"))
    assert latency(s)["P95 ms"]==1000
    monkeypatch.setenv("MONITOR_JOURNAL_PATH",str(p))
    monkeypatch.setenv("MONITOR_JOURNAL_DSN","")
    a=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"paper_dashboard.py"),default_timeout=30).run()
    for root in ("MES","MNQ"):
        a.segmented_control(key="paper_market").set_value(root).run()
        assert not a.exception and any(x.value==root+" Paper Lab" for x in a.subheader)
        if root=="MES": assert len(a.metric)==3
        else: assert any("No recorded" in x.value for x in a.info)

def test_nav():
    a=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"terminal.py"),default_timeout=30).run()
    menu=a.selectbox(key="desk_page")
    assert [x for x in menu.options if "Lab" in x]==["Labs"]
    menu.set_value("Labs").run()
    for page in ["Futures Trading Lab","Universal Executor","Prop Firm Lab","Backtest Lab","Learning"]:
        a.radio(key="lab_choice").set_value(page).run()
        assert not a.exception and all(x.label!="Ticker" for x in a.text_input)
        if page=="Universal Executor":
            a.segmented_control(key="executor_view").set_value("Mock & costs").run()
            assert not a.exception and any(x.label=="Execution research" for x in a.radio)
    a.selectbox(key="learning_view").set_value("Strategy history").run()
    assert not a.exception and not any(x.label=="Learning market" for x in a.radio)
    a.selectbox(key="desk_page").set_value("Overview").run()
    a.selectbox(key="desk_page").set_value("Labs").run()
    assert not a.exception and a.radio(key="lab_choice").value=="Learning"

def test_limits():
    r=3000,2000,1000,1,None
    assert simulate([[-1000,5000]],*r)[0]=="incomplete"
    assert simulate([[500],[-2000]],*r)[0]=="drawdown"
    assert simulate([[3000]],*r)[0]=="target"
    assert simulate([[3000],[],[]],3000,2000,None,3,.5)[0]=="incomplete"
    assert bootstrap([[3000]],r) is None
    assert bootstrap([[100,100]]*60,r)["target %"]==100

def test_tradovate_reader():
    from playwright.sync_api import sync_playwright
    src=Path("executor-extension/tradovate.js").read_text().split("function bindTradovate")[0]
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.environ.get("QD_CHROMIUM_PATH"),args=["--no-sandbox"])
        page=browser.new_page()
        page.route("**/*",lambda r:r.fulfill(status=200,content_type="text/html",body="<body></body>"))
        for host in ["trader.tradovate.com","trader.tradovate.com.example.org"]:
            page.goto("https://"+host)
            for body,state in [("<input type=password>","login required"),("MESZ26 MNQZ26","multiple contracts"),
                ("MESZ26 disconnected","disconnected"),("Simulation MESZ26 <button>Buy</button>","visible symbol only"),
                ("<span hidden>MESZ26</span>","contract missing")]:
                page.set_content(body)
                before=page.content()
                r=page.evaluate("()=>{"+src+";return observeTradovate()}")
                assert page.content()==before and not r.get("authorized")
                assert r["status"]==(state if host.endswith(".com") else "wrong origin")
        browser.close()

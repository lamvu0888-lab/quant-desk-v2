from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import swing_leaps as q
from research_journal import Journal
from tradytics_feed import Snapshot

UTC=timezone.utc
DAY=date(2026,11,30)
CLOSE=datetime(2026,11,30,21,40,tzinfo=UTC)
OPEN=datetime(2026,12,1,14,30,tzinfo=UTC)
ENTRY=OPEN+timedelta(minutes=47)
CODE="NVDA280121C00095000"


def row(sym="NVDA"):
    return dict(symbol=sym,name=sym,kind="stock",sector="Technology",date=str(DAY),price=100,high=100.4,
        low=98,average_dollar_volume_usd=100_000_000,relative_volume=1.8,relative_strength=85,
        options_net_premium_5d_pct=7,dark_pool_relative=1.3,vs_sma_50_pct=5,vs_sma_200_pct=12,
        average_true_range=3,return_1m_pct=10,return_6m_pct=30,pe_ratio=20,operating_margin_pct=15,
        free_cash_flow_yield_pct=6,labels=["above_sma200"])


class Feed:
    def __init__(self):
        self.calls=[]
        self.news=[]
        self.earnings=[]
        self.candles=[]
        self.latest=CLOSE
    def get(self,name,**kw):
        self.calls.append((name,kw))
        sym=kw.get("symbol")
        if name=="screener":
            stocks=[row(),row("AMD"),{**row("SPY"),"return_1m_pct":5,"relative_strength":20}]
            data=[x for x in stocks if not sym or x["symbol"]==sym]
        elif name=="swing_news":
            data=self.news
        elif name=="signals":
            data=[dict(symbol="NVDA",date=str(DAY),fired_at=(CLOSE-timedelta(hours=2)).isoformat(),type="call",pattern="Repeat flow")]
        elif name=="chain":
            data=[dict(contract=CODE,expiry="2028-01-21",strike=95,delta=.74,bid=8.8,ask=9,iv=.31,open_interest=300)]
        elif name=="bars" and kw["timeframe"]=="1w":
            data=[dict(time=(datetime(2026,5,4,tzinfo=UTC)+timedelta(weeks=i)).isoformat(),close=70+i) for i in range(26)]
        elif name=="bars":
            data=self.candles
        else:
            assert name=="swing_earnings"
            data=self.earnings
        return Snapshot(data,{"symbol":sym} if sym else {},self.latest)


def bar(i,o,close):
    return dict(time=(OPEN+timedelta(minutes=15*i)).isoformat(),open=o,high=max(o,close)+1,low=min(o,close)-1,close=close)


def test_scan_and_paper_round_trip(tmp_path,monkeypatch):
    j=Journal(path=tmp_path/"journal.sqlite3",dsn="")
    feed=Feed()
    now=[CLOSE]
    ai=[]
    def provider(codes):
        return {CODE:dict(at=now[0],bid=8.8,ask=9)}
    monkeypatch.setattr(q,"structured",lambda *args,**kw:(ai.append(args[8]) or {"decision":"Watch","summary":"Test review."},.01))
    work=q.Worker(j,feed,lambda key,default="":{"OPENAI_API_KEY":"not-a-real-key","QD_SWING_AI_ENABLED":"true"}.get(key,default),
                  option_quotes=provider,now_fn=lambda:now[0])
    work.poll()
    work.poll()
    batch=q.latest_scan(j,DAY)
    assert len(batch["candidates"])==4
    assert {p["mode"] for p in batch["candidates"]}=={"Swing","LEAPS"}
    assert batch["candidates"][0]["symbol"]=="NVDA" and batch["candidates"][0]["signals"]
    assert batch["candidates"][0]["relative_to_spy"]==5
    assert len([1 for endpoint,kw in feed.calls if endpoint=="screener" and not kw.get("symbol")])==1
    assert len(ai)==1
    # An incomplete trigger bar and delayed feed cannot produce a fill.
    feed.news=[dict(time="2026-12-01T13:10:00Z",symbols=["NVDA"],title="NVDA issues earnings guidance",url="https://example.com/news")]
    feed.candles=[bar(0,100,101),bar(1,101,101.2),bar(2,101.2,101.3)]
    now[0]=OPEN+timedelta(minutes=32)
    work.poll()
    assert not work.book.items("OPEN")
    from swing_leaps_view import read_decisions
    checks=read_decisions("",j.path,str(DAY))
    assert {r["result"] for r in checks}=={"Waiting for entry bar"}
    now[0]=ENTRY
    work.poll()
    work.poll()
    active=work.book.items("OPEN")
    checks=read_decisions("",j.path,str(DAY))
    assert len(checks)==8
    assert sum(r["result"]=="Entered" for r in checks)==6
    assert {(r["symbol"],r["variant"],r["result"]) for r in checks if r["result"]!="Entered"}=={
        ("NVDA","News filtered","Skipped: news gate")}
    assert not read_decisions("",j.path,"2026-11-29")
    assert len(active)==6 # NVDA baseline only, AMD both rules, in both horizons
    assert len(ai)==2
    nvda=[p for p in active if p["symbol"]=="NVDA"]
    assert all(p["variant"]=="Baseline" for p in nvda)
    assert len([p for p in nvda if p.get("option_code")==CODE])==1
    assert all(p["confirmed_at"]==p["opened"] and p["paper_only"] for p in active)
    # Exit when invalidation is confirmed, at the next bar's open or a later verified bid.
    feed.candles+= [bar(3,101.3,91),bar(4,90,90)]
    now[0]=OPEN+timedelta(minutes=76)
    work.poll()
    assert len(work.book.items("CLOSED"))==6
    assert not work.book.items("OPEN")
    assert all(p["exit_reason"]=="Invalidated" for p in work.book.items("CLOSED"))
    assert sum(r["result"]=="Entered" for r in read_decisions("",j.path,str(DAY)))==6


def test_future_and_duplicate_news_and_exact_quotes():
    news=[dict(time=(CLOSE+timedelta(minutes=i)).isoformat(),symbols=["NVDA"],title="FDA approves product") for i in (-2,-1,1)]
    assert len(q.news_for(news,"NVDA",CLOSE-timedelta(hours=2),CLOSE))==1
    assert not q.news_for(news,"QQQ",CLOSE-timedelta(hours=2),CLOSE)
    assert not q.can_fill_option(dict(at=ENTRY-timedelta(seconds=31),bid=7,ask=7.2),ENTRY,OPEN)
    assert not q.can_fill_option(dict(at=ENTRY,bid=7,ask=9),ENTRY,OPEN)
    assert q.can_fill_option(dict(at=ENTRY,bid=7,ask=7.5),ENTRY,OPEN)
    assert not q.eligible_earnings(q.candidate(row(),"Swing",DAY),{"NVDA":ENTRY.date()},True,ENTRY.date())
    assert not q.eligible_earnings(q.candidate(row(),"Swing",DAY),{},False,ENTRY.date())
    assert q.eligible_earnings(q.candidate(row(),"Swing",DAY),{},True,ENTRY.date())


def test_screener_does_not_accept_previous_session_or_cold_missing_samples():
    assert q.candidate(row(),"Swing",date(2026,12,1)) is None
    assert q.candidate({**row(),"average_dollar_volume_usd":1000},"Swing",DAY) is None
    assert q.after_close(CLOSE)==DAY
    assert q.after_close(OPEN)==DAY
    assert q.completed_15m([bar(0,100,101),bar(0,100,101)],OPEN,OPEN+timedelta(hours=6),ENTRY)==[]
    assert q.confirmed(q.candidate(row(),"Swing",DAY),
        q.completed_15m([bar(0,100,101),bar(2,100,101)],OPEN,OPEN+timedelta(hours=6),ENTRY)) is None


def test_ui_two_pages_preview(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.delenv("TRADYTICS_API_KEY",raising=False)
    root=Path(__file__).resolve().parents[1]
    app=AppTest.from_file(str(root/"terminal.py"),default_timeout=30).run()
    assert not app.exception
    app.selectbox(key="desk_page").select("Swing & LEAPS").run()
    assert not app.exception
    assert any("Synthetic sample" in x.value or "Screener session: Preview" in x.value for x in app.caption)
    assert "Paper Trading" not in app.selectbox(key="desk_page").options
    app=AppTest.from_file(str(root/"paper_dashboard.py"),default_timeout=30).run()
    assert not app.exception
    assert any(x.label=="Swing & LEAPS paper experiments" for x in app.expander)


def test_saved_research_owner_gate(tmp_path):
    import hashlib
    from streamlit.testing.v1 import AppTest
    from swing_leaps_view import demo

    j=Journal(path=tmp_path/"private.sqlite3",dsn="")
    book=q.Book(j)
    book.start()
    scan={**demo(),"session":str(DAY)}
    j.insert("owner-only","DESK",q.SCAN,str(DAY),CLOSE,scan)
    record=dict(symbol="DEMO",mode="Swing",variant="Baseline",session="2026-12-01",
                evaluated=ENTRY.isoformat(),result="Entered",reason="Confirmed test fill",share_entry=102)
    book.write_decisions([("owner-only",str(DAY),record)])

    code="test-code-not-used-in-production-0123456789"
    digest=hashlib.sha256(code.encode()).hexdigest()
    app=AppTest.from_string("from swing_leaps_view import workspace\n"
        +f"workspace('DEMO',False,False,None,'',{str(j.path)!r},saved_only=True,owner_digest={digest!r})").run()
    assert not app.exception
    assert not app.dataframe and not app.subheader
    app.text_input[0].set_value("wrong")
    app.button[0].click().run()
    assert app.error and not app.dataframe
    app.text_input[0].set_value(code)
    app.button[0].click().run()
    assert not app.exception
    assert any("Paper entry decisions" in heading.value for heading in app.subheader)
    assert any("Decision" in table.value and "Entered" in table.value["Decision"].values for table in app.dataframe)
    assert not app.radio
    app.button(key="swing_lock").click().run()
    assert not app.exception and not app.dataframe and app.text_input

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
SWING_CODE="NVDA270115C00095000"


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
            expiry,root=("2028-01-21","280121") if kw["min_dte"]>=365 else ("2027-01-15","270115")
            data=[dict(contract=sym+root+"C00095000",expiry=expiry,strike=95,delta=.74,bid=8.8,ask=9,iv=.31,open_interest=300)]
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
        return {code:dict(at=now[0],bid=8.8,ask=None) for code in codes}
    def entry_provider(codes, accept):
        # The exit feed has only bids. A separate entry read must have both sides.
        assert not accept(next(iter(provider(codes).values())))
        offers = {code:dict(at=now[0],bid=8.8,ask=9) for code in codes}
        return {code: row for code, row in offers.items() if accept(row)}
    monkeypatch.setattr(q,"structured",lambda *args,**kw:(ai.append(args[8]) or {"decision":"Watch","summary":"Test review."},.01))
    work=q.Worker(j,feed,lambda key,default="":{"OPENAI_API_KEY":"not-a-real-key","QD_SWING_AI_ENABLED":"true"}.get(key,default),
                  option_quotes=provider,now_fn=lambda:now[0],entry_option_quotes=entry_provider)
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
    assert {p["option_code"] for p in nvda}=={CODE,SWING_CODE}
    assert all(p["option_opened"]==p["opened"] and p["paper_only"] and "share_entry" not in p
               and p["instrument"]=="option" for p in active)
    # Exit when invalidation is confirmed, at the next bar's open or a later verified bid.
    feed.candles+= [bar(3,101.3,91),bar(4,90,90)]
    now[0]=OPEN+timedelta(minutes=76)
    work.poll()
    assert len(work.book.items("CLOSED"))==6
    assert not work.book.items("OPEN")
    assert all(p["exit_reason"]=="Invalidated" and "option_pnl" in p and "share_exit" not in p
               for p in work.book.items("CLOSED"))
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


def test_public_saved_research_without_unlock_or_vendor_payload(tmp_path):
    from streamlit.testing.v1 import AppTest
    from swing_leaps_view import demo

    j=Journal(path=tmp_path/"private.sqlite3",dsn="")
    book=q.Book(j)
    book.start()
    scan={**demo(),"session":str(DAY),"created":CLOSE.isoformat()}
    scan["candidates"][0].update(news=[dict(title="Do not republish vendor headline", category="Regulatory/legal")],
                                signals=[dict(label="Do not republish vendor signal")])
    j.insert("published-summary","DESK",q.SCAN,str(DAY),CLOSE,scan)
    record=dict(symbol="DEMO",mode="Swing",variant="Baseline",session="2026-12-01",
                evaluated=ENTRY.isoformat(),result="Entered",reason="Confirmed test fill",share_entry=102)
    book.write_decisions([("published-summary",str(DAY),record)])

    app=AppTest.from_string("from swing_leaps_view import workspace\n"
        +f"workspace('DEMO',False,False,None,'',{str(j.path)!r},public_saved=True,private_live=True)").run()
    assert not app.exception
    assert any("Paper entry decisions" in heading.value for heading in app.subheader)
    assert any("Decision" in table.value and "Entered" in table.value["Decision"].values for table in app.dataframe)
    assert any("Regulatory/legal" in caption.value for caption in app.caption)
    assert not any("Do not republish" in table.value.to_string() for table in app.dataframe)
    assert not app.radio and not app.text_input and not app.button
    assert any("Saved scan time (ET): 2026-11-30 04:40:00 PM EST" in c.value for c in app.caption)
    decisions=next(table.value for table in app.dataframe if "Decision" in table.value)
    assert decisions.iloc[0]["Last change (ET)"]=="2026-12-01 10:17:00 AM EST"


def test_eastern_time_handles_dst_and_missing_values():
    from swing_leaps_view import eastern_time
    assert eastern_time("2026-07-01T02:30:05Z")=="2026-06-30 10:30:05 PM EDT"
    assert eastern_time("2026-12-01T14:35:05+00:00")=="2026-12-01 09:35:05 AM EST"
    assert eastern_time("2026-11-01T05:30:00Z")=="2026-11-01 01:30:00 AM EDT"
    assert eastern_time("2026-11-01T06:30:00Z")=="2026-11-01 01:30:00 AM EST"
    assert eastern_time(None)==""


def test_paper_view_separates_share_bar_from_exact_option_fill_time(tmp_path):
    from streamlit.testing.v1 import AppTest

    j=Journal(path=tmp_path/"paper.sqlite3",dsn="")
    book=q.Book(j)
    book.start()
    book.put("fill",dict(symbol="DEMO",mode="LEAPS",variant="Baseline",state="OPEN",opened=OPEN.isoformat(),
                         share_entry=100,option_code=CODE,option_opened=ENTRY.isoformat()))
    app=AppTest.from_string("import sqlite3\nfrom swing_leaps_view import paper_view\n"
        +f"paper_view(lambda: sqlite3.connect({str(j.path)!r}))").run()
    assert not app.exception
    row=app.dataframe[0].value.iloc[0]
    assert row["Share entry time (ET)"]=="2026-12-01 09:30:00 AM EST"
    assert row["Option entry time (ET)"]=="2026-12-01 10:17:00 AM EST"
    assert row["Option exit time (ET)"]==""


def test_eastern_display_is_a_presentation_copy():
    from terminal_data import eastern_display
    raw={"Last quote (UTC)":"2026-07-03T00:30:01.028Z","nested":[{"filled_at_utc":"2026-11-01T06:30:00Z"}],
         "session":"2026-07-02","duration":30,"note":"Vendor UTC session"}
    assert eastern_display(raw)=={"Last quote (ET)":"2026-07-02 08:30:01 PM EDT",
         "nested":[{"filled_at_et":"2026-11-01 01:30:00 AM EST"}],
         "session":"2026-07-02","duration":30,"note":"Vendor UTC session"}
    assert raw["nested"][0]["filled_at_utc"].endswith("Z")


def test_option_budget_and_no_share_fallback(tmp_path):
    j=Journal(path=tmp_path/"budget.sqlite3",dsn="")
    now=[ENTRY]
    w=q.Worker(j,Feed(),lambda key,default="":default,
               option_quotes=lambda codes:{c:dict(at=now[0],bid=14.9,ask=15) for c in codes},
               now_fn=lambda:now[0])
    plan=q.candidate(row(),"Swing",DAY)
    plan.update(contracts={"call":{"code":SWING_CODE,"expiry":"2027-01-15"}},contract_status="available")
    trigger=OPEN+timedelta(minutes=30)
    entry=(trigger,101.2,102,100,101.3)
    status,fill=w.fill(plan,"Baseline",entry,trigger,ENTRY,ENTRY.date(),[],{})
    assert "fallback" in status and not fill and not w.book.items("OPEN")
    ident=f"swing-ai:{DAY}:close"
    j.insert(ident,"DESK",q.AI,str(DAY),CLOSE,{"slot":"close"})
    j.settle(ident,{"status":"ready","loss_budgets":[dict(symbol="NVDA",mode="Swing",loss_budget_usd=1800,reason="Fixture")]})
    # Existing open LEAPS debit counts toward the same combined book cap,
    # but does not consume capacity in the independent news-filtered book.
    active=[dict(state="OPEN",mode="LEAPS",variant="Baseline",symbol="SPY",
                 option_code="SPY280121C00500000",option_entry=190,
                 risk_mark=dict(at=ENTRY.isoformat(),pnl=-10,basis=0))]
    status,fill=w.fill(plan,"Baseline",entry,trigger,ENTRY,ENTRY.date(),active,{})
    assert "$20,000" in status and not fill and not w.book.items("OPEN")
    status,fill=w.fill(plan,"News filtered",entry,trigger,ENTRY,ENTRY.date(),active,{})
    assert status=="filled" and fill["loss_budget_usd"]==1800 and fill["option_debit"]==1500.65
    assert not any(key.startswith("share_") for key in fill)
    assert q.open_option_debit(active,"Baseline")==19000.65


def test_swing_entry_uses_eligible_alternate_without_changing_exit_marks(monkeypatch):
    from types import SimpleNamespace
    import paper_engine

    now = ENTRY
    after = now - timedelta(seconds=10)
    primary = {
        CODE: dict(at=now, bid=8.8, ask=None),
        SWING_CODE: dict(at=now - timedelta(seconds=15), bid=8.8, ask=9),
    }
    monkeypatch.setattr(paper_engine, "snapshot_quotes",
                        lambda _broker, codes, _clock: {c: primary[c] for c in codes})
    calls = []

    class Alternate:
        def get(self, endpoint, *, symbol):
            calls.append((endpoint, symbol))
            return SimpleNamespace(error=None, snapshot=SimpleNamespace(meta={"delay_minutes": 0}),
                rows=[dict(contract=c, at=now, bid=8.8, ask=9) for c in symbol.split(",")])

    codes = [CODE, SWING_CODE]
    marks = paper_engine.executable_quotes(object(), Alternate(), codes, lambda: now)
    assert marks[CODE]["ask"] is None and not calls
    entries = paper_engine.executable_quotes(object(), Alternate(), codes, lambda: now,
        accept=lambda row: q.can_fill_option(row, now, after))
    assert set(entries) == set(codes)
    assert all(row["source"] == "Schwab" for row in entries.values())
    assert calls == [("paper_option_quotes", ",".join(sorted(codes)))]


def test_expired_swing_window_keeps_the_actual_option_blocker(tmp_path):
    j = Journal(path=tmp_path / "journal.sqlite3", dsn="")
    book = q.Book(j)
    book.start()
    initial = dict(result="Skipped: option execution", reason="Exact contract lacked a usable quote.")
    expired = dict(result="Skipped: entry window", reason="The entry bar was outside the allowed window.")
    book.write_decisions([("fixture", str(DAY), initial)])
    book.write_decisions([("fixture", str(DAY), expired)])
    from swing_leaps_view import read_decisions
    assert read_decisions("", j.path, str(DAY)) == [initial]

from datetime import timedelta
from types import SimpleNamespace

import pytest

import kli_engine
import paper_engine as pe
from kli_worker import record_scan
from research_journal import Journal
from tests.test_paper_dashboard import PLAN, START, qualified


def workspace():
    ctx = SimpleNamespace(now=START, session=START.date(), ticker="SPY", scope="0DTE", price_provider="Webull")
    return ctx, {"minute_close":START}, dict(PLAN, status="WAIT", quote_at=START.isoformat())


def test_kli_scan_freezes_rejects_and_one_idempotent_entry(tmp_path, monkeypatch):
    journal = Journal(tmp_path/"desk.sqlite", dsn="")
    book = pe.PaperLedger(journal)
    book.start(START)
    plan = qualified(dict(PLAN, symbol="SPY", strategy_family="KLI", spot=675, reasons=[]), START, 676)
    monkeypatch.setattr(kli_engine, "build_kli", lambda *_: plan)
    ctx, read, original = workspace()
    flags = {"monitor","history","paper"}
    book_flags = {"paper":["SPY"]}
    journal.insert("perm", "DESK", "watch_permissions", "watchlist", START, book_flags)
    for status in ("GET READY","ENTER LONG","ENTER LONG"):
        plan["status"] = status
        record_scan(journal, ctx, read, original, flags, get_now=lambda:START)
    scans = journal.records("SPY","kli_scan")
    assert {r["payload"]["status"] for r in scans} == {"GET READY","ENTER LONG"}
    assert all(r["payload"]["original_status"]=="WAIT" and r["payload"]["abc_status"] is None for r in scans)
    with journal.connection() as db:
        book.ingest(db)
        book.ingest(db)
        row, = book.rows(db)
        assert row["state"] == "PENDING" and row["track"] == pe.KLI
        assert row["plan"]["kli_scan_id"] in {r["id"] for r in scans}

    # A KLI intent already in the journal and a concurrent Original setup on the same name
    # can materialize at most one active-account position. Whichever is filled sees real shared capacity.
    journal.record_candidate("second","SPY","0DTE",START,{"plan":dict(PLAN), "decision_status":"ENTER LONG",
                             "paper_only":True},alert_id="zz-original",cooldown=timedelta(minutes=10))
    now = START + timedelta(seconds=3)
    def enter(trade, ctx, webull, stop, get_now, **budgets):
        assert trade["track"] == pe.KLI and not stop
        assert budgets["available_debit"] == 5000
        trade.update(state="OPEN",remaining=1,qty=1,opened=pe.stamp(now), entry_ask=2.,mark_bid=1.96,
                     mark_at=pe.stamp(now),contract="SPY261113C00676000",current_stop=674,estimated_risk=90,
                     deadline=pe.stamp(now+timedelta(minutes=6)))
    monkeypatch.setattr(pe,"Desk", lambda *args, **kwargs:None)
    monkeypatch.setattr(pe,"attempt_entry",enter)
    pe.PaperWorker(book,None,None,lambda:now).poll()
    with journal.connection() as db:
        rows = book.rows(db)
        assert [(r["track"], r["state"]) for r in rows] == [(pe.KLI,"OPEN"),(pe.BASELINE,"SKIPPED")]
        assert "already holds" in rows[1]["reason"]


@pytest.mark.parametrize("settings",[None,{},{"paper":[]},{"paper":["NVDA"]},{"paper":"SPY"}])
def test_kli_pending_fill_requires_current_permission(tmp_path, monkeypatch, settings):
    j=Journal(tmp_path/"desk",dsn="")
    book=pe.PaperLedger(j)
    book.start(START)
    j.insert("entry","SPY","kli_paper_entry",str(START.date()),START,
             {"plan":dict(PLAN,monitor_features=["paper","monitor"])})
    if settings is not None:
        j.insert("flags","DESK","watch_permissions","watchlist",START,settings)
    monkeypatch.setattr(pe,"attempt_entry",lambda *_a, **_k:pytest.fail("revoked paper permission"))
    pe.PaperWorker(book,None,None,lambda:START).poll()
    with j.connection() as db:
        row,=book.rows(db)
    assert row["state"]=="SKIPPED" and "disabled" in row["reason"]


def test_kli_shares_bid_marks_contract_cap_and_daily_pnl():
    r=pe.SessionRisk()
    halted=dict.fromkeys(pe.LOSS_KEYS,False)
    r.debit[pe.KLI]=2500
    r.debit[pe.EARLY]=1200
    r.contracts[pe.KLI]=1
    assert r.buying_power(pe.KLI)==(1300,1)
    assert r.buying_power(pe.BASELINE)==(1300,1)
    r.contracts[pe.BASELINE]=1
    assert r.remaining(pe.KLI,halted)[0]==0
    r.contracts[pe.BASELINE]=0
    r.unmarked.add(pe.KLI)
    assert r.remaining(pe.BASELINE,halted)[0] is None
    r.unmarked.clear()
    r.pnl[pe.KLI],r.pnl[pe.BASELINE]=-350,-650
    for name in pe.ACTIVE_BOOKS:
        assert r.remaining(name,halted)==(0.,"Daily paper loss stop")
    assert r.remaining(pe.SHADOW,halted)[0]==1000


def test_kli_runner_up_marks_use_shared_history_poll_without_training_incumbent(tmp_path,monkeypatch):
    from rank_research import KLI_ORIGIN, KIND, end_of_day, record_kli_rank, record_rank_scan
    from tests.test_rank_research import ctx, plan, DAY, FIRST, SECOND, NOW
    from tradytics_feed import Feed, Snapshot

    monkeypatch.setenv("QD_V3_RECORD","0")
    j=Journal(tmp_path/"quotes",dsn="")
    record_kli_rank(j,ctx(NOW),plan(),"opportunity-1")
    at=NOW+timedelta(minutes=2,seconds=10)
    feed=Feed(Snapshot([dict(contract=code,type="call",symbol="SPY",expiry=DAY,updated_at=at.isoformat(),
                             bid=bid,ask=bid+.05,bid_size=2) for code,bid in [(FIRST,1.60),(SECOND,1.45)]],
                       {"source":"Webull","delay_minutes":0},at))
    record_rank_scan(j,ctx(at,feed),{})
    assert not j.records("SPY",KLI_ORIGIN)[0]["outcome"]
    record_rank_scan(j,ctx(at,feed),{},collect_kli=True)
    stats=end_of_day(j,"SPY",DAY,at)
    assert stats["key_level_intelligence"]["paired_origins"]==1
    assert stats["key_level_intelligence"]["median_selected_minus_median_alternative_usd"]==pytest.approx(15.)
    assert not j.records("SPY",KIND) and not j.records("SPY","contract_rank_training_day")


def test_pause_blocks_new_kli_intents_while_open_stop_still_executes(tmp_path, monkeypatch):
    j=Journal(tmp_path/"running",dsn="")
    book=pe.PaperLedger(j)
    book.start(START)
    plan=qualified(dict(PLAN,symbol="SPY",strategy_family="KLI",monitor_features=["monitor","paper"]),START,676)
    j.insert("perm","DESK","watch_permissions","watchlist",START,{"paper":["SPY"]})
    j.insert("first","SPY","kli_paper_entry",str(START.date()),START,{"plan":plan})
    now=START+timedelta(seconds=3)
    spot=675.
    mark=2.30
    monkeypatch.setattr(pe,"Desk",lambda *a,**k:SimpleNamespace(now=now,chart_quote={"at":now,"price":spot}))
    monkeypatch.setattr(pe,"read_price",lambda _:{"bars_usable":False,"candles":[]})
    monkeypatch.setattr(pe,"executable_quotes",lambda w,s,codes,clock:{
        c:dict(bid=mark,ask=2.40,at=now,ask_size=2,bid_size=2) for c in codes})
    worker=pe.PaperWorker(book,None,None,lambda:now)
    worker.poll()
    with j.connection() as db:
        row,=book.rows(db)
        assert row["state"]=="OPEN" and row["qty"]==2
    monkeypatch.setenv("QD_KLI_NEW_ENTRIES","false")
    now, spot, mark=START+timedelta(seconds=12),673.,1.75
    j.insert("next","SPY","kli_paper_entry",str(START.date()),now,{"plan":plan})
    worker.poll()
    with j.connection() as db:
        previous,pending=book.rows(db)
        assert previous["state"]=="CLOSED" and previous["fills"][-1]["reason"]=="STOP"
        assert pending["state"]=="SKIPPED" and "paused" in pending["reason"]


def test_saved_research_and_ai_ticker_scopes_are_independent(tmp_path):
    from paper_abc_scheduler import permitted_symbols
    j=Journal(tmp_path/"universe",dsn="")
    assert not permitted_symbols(j,"history")
    j.insert("flags","DESK","watch_permissions","watchlist",START,{"ai":["AMD","AMD"],"history":["NVDA","TSLA"]})
    assert permitted_symbols(j,"history")==("NVDA","TSLA")
    assert permitted_symbols(j,"ai")==("AMD",)

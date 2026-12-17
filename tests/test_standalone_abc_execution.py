"""Exercise the paper worker from a published plan through a quoted exit, without paid services."""
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

import contract_recommendation as rank
import paper_abc_scheduler as scheduler
import paper_engine as pe
from gemini_strategy import ScenarioMonitor
from paper_watchlist import HEALTH_KIND, PaperWatchlist
from research_journal import Journal
from tests.test_gemini_paper import OK_MODEL, daily_plan, inputs
from tests.test_paper_abc_scheduler import fresh_watch
from tests.test_openai_postgres import worker_journals
from tradytics_feed import Feed, Snapshot
from v3_options import YEAR, contract_spec, value


@pytest.fixture
def market(monkeypatch, tmp_path, request):
    plan, read, now = inputs()
    day = plan["session"]
    plan.update(rank_contracts=True, option_quote={"ready": False, "status": "Stale quote"})
    journal = (request.getfixturevalue("worker_journals")[0] if getattr(request, "param", None) == "postgres"
               else Journal(tmp_path / "comparison.sqlite", dsn=""))
    m = SimpleNamespace(plan=plan, now=now, journal=journal, ready=Event(), stale=False,
                        authorized=True, enabled=True, day=day, ask_size=2)
    scenarios = ScenarioMonitor(journal, clock=lambda: m.now)
    m.book = pe.PaperLedger(journal, comparison_advisor=scenarios.jobs)
    m.book.start(now-timedelta(minutes=3))
    m.watch = fresh_watch(monitor=("SPY",), paper=("SPY",), ai=("SPY",))
    journal.insert("allow", "DESK", "watch_permissions", "watchlist", now,
                   {f: ["SPY"] for f in ("monitor", "paper", "ai")})
    published = daily_plan(plan, read, now, "A")
    anchor = now-timedelta(minutes=2)
    published["input"].update(as_of=anchor.isoformat(), stage="Opening range")
    with journal.connection() as db:
        m.book.set_meta(db, "heartbeat", pe.stamp(now))
        scenarios.jobs.enqueue(db, "ready", "plan", "SPY", day, anchor, published["input"])
        scenarios.jobs.run(db, "UPDATE qd_gemini_job SET state='ready',updated=?,result=? WHERE id='ready'",
                           published["at"].timestamp(), pe.dump(published["legs"]))
    # Positive controlled market paths, with the real option fit, sizing and ranking.
    def paths(candles, now, plan, spot, horizon, opened):
        prices = spot + np.tile(np.linspace(0., .85, horizon + 1), (100, 1))
        return dict(close=prices, low=prices[:, :-1], high=prices[:, 1:]), 1000, 5

    def desk(symbol, *args, **kwargs):
        feed = Feed(Snapshot({"symbol": symbol}, {"source": "Webull"}, m.now))
        return SimpleNamespace(ticker=symbol, now=m.now, session=now.date(), preview=False, paused=False,
                               scope="0DTE", expiry=day, dte=0, price_provider="Webull", option_max_age=15,
                               chart_quote={"at":m.now, "price":plan["price"]}, webull_store=None,
                               webull_prices={"quote":feed}, journal=journal)

    row = dict(contract=f"SPY{now:%y%m%d}C00105000", type="call", strike=105, symbol="SPY", standard=True,
               multiplier=100, expiry=day, bid_size=2, ask_size=2, delay_minutes=0, iv=.23)
    spec = contract_spec(row, "SPY")
    premium = float(value(spec, plan["price"], (spec.expires-now).total_seconds()/YEAR, .23, .04, 0))
    row.update(ask=premium+.005, bid=premium-.005)
    def chain(ctx, expiry, side, **kwargs):
        quote = dict(row, updated_at=pe.stamp(now-timedelta(seconds=31 if m.stale else 0)))
        return Feed(Snapshot([quote], {"symbol":"SPY","expiry":day,"source":"Webull","delay_minutes":0}, now)), "Webull"

    def quotes(*args):
        return {row["contract"]:dict(at=m.now, received_at=m.now, ask=row["ask"], bid=row["bid"],
                                     bid_size=2, ask_size=m.ask_size)}

    monkeypatch.setattr(rank, "contract_expirations", lambda _:Feed(Snapshot([{"symbol":"SPY","expiry":day}], {"symbol":"SPY"}, now)))
    monkeypatch.setattr(rank, "contract_chain", chain)
    monkeypatch.setattr(rank, "_market_paths", paths)
    monkeypatch.setattr("gemini_strategy.model_summary", lambda *args:OK_MODEL)
    monkeypatch.setattr(scheduler, "Desk", desk)
    monkeypatch.setattr(scheduler, "monitor_dte", lambda *args:0)
    monkeypatch.setattr(scheduler, "_pick_pair", lambda ctx,*args:(ctx,{},[{"source":"Webull","reasons":[]}]))
    monkeypatch.setattr(scheduler, "read_workspace", lambda *args,**kwargs:read)
    monkeypatch.setattr(scheduler, "build_decision", lambda *args,**kwargs:(plan, {}))
    monkeypatch.setattr("monitor_engine.process_paper_scan", lambda *args,**kwargs:None)
    monkeypatch.setattr("kli_worker.record_scan", lambda *args,**kwargs:None)
    monkeypatch.setattr(pe, "Desk", desk)
    monkeypatch.setattr(pe, "snapshot_quotes", quotes)
    monkeypatch.setattr(pe, "read_price", lambda ctx:dict(bars_usable=True,candles=getattr(m, "exit_bars", [])))
    monkeypatch.setenv("QD_PAPER_TRADE_RISK", "200")
    m.worker = pe.PaperWorker(m.book, None, None, lambda:m.now, permission_check=lambda s,f:m.authorized)
    def scan():
        scheduler.scan_plans(scenarios, None, None, None, now_fn=lambda:m.now,
                             review_journal=journal, watchlist=m.watch, comparison_entries=m.enabled, entry_ready=m.ready)
        return journal.records("SPY", "paper_scan_event")[0]["payload"]["abc_comparison_status"]
    def rows():
        with journal.connection() as db:
            return m.book.rows(db)
    m.scan, m.rows, m.scenarios = scan, rows, scenarios
    try:
        yield m
    finally:
        scenarios.close()


@pytest.mark.parametrize("market", ["sqlite", "postgres"], indirect=True)
def test_standalone_published_plan_reranks_fills_and_exits_locally(market):
    m = market
    assert m.scan() == "candidate queued", m.journal.records("SPY", "gemini_scan")
    assert m.ready.is_set()
    # Duplicate observation of the same completed candle cannot create a second entry.
    m.scan()
    event, = m.journal.records("SPY", "gemini_entry")
    plan = event["payload"]["plan"]
    rec = plan["contract_recommendation"]
    assert plan["standalone_abc"] and plan["paper_producer"] == "standalone"
    assert rec["capacity_track"] == pe.SHADOW and rec["mode"] == "risk_adjusted"
    assert rec["daily_capacity_verified"] and rec["daily_capacity"] is None
    assert rec["available_debit"] is None and rec["available_contracts"] == 2
    assert rec["selected"]["contract"] == plan["option_quote"]["contract"]
    assert m.plan["option_quote"]["status"] == "Stale quote"  # unmodified baseline
    audit, = m.journal.records("SPY", "paper_rank_attempt")
    assert audit["payload"]["attempts"][pe.SHADOW]["status"] == "qualified"
    m.worker.poll()
    assert m.rows()[0]["state"] == "PENDING"  # no simultaneous quotes
    m.now += timedelta(seconds=2)
    m.ask_size = None
    m.worker.poll()
    assert m.rows()[0]["state"] == "PENDING"
    m.ask_size = 2
    m.now += timedelta(seconds=1)
    m.worker.poll()
    trade, = m.rows()
    assert trade["state"] == "OPEN" and trade["track"] == pe.SHADOW
    assert trade["entry_audit"] and trade["qty"] == 2 and trade["contract"] == rec["selected"]["contract"]
    assert trade["premium_stop_bid"] == pe.stop_bid(trade["entry_ask"])
    assert pe.ranking_capacity(m.journal, m.now, pe.BASELINE)[2] == (None,2)
    assert pe.ranking_capacity(m.journal, m.now, pe.SHADOW)[2][1] == 0
    assert {e["payload"]["stage"] for e in m.journal.records("SPY", "paper_entry_event")} == {
        "reserved", "first_book", "qualified_book", "opened"}
    # Pausing entries must not block closing the position on an invalidating close.
    m.book.comparison_advisor = None
    m.authorized = False
    close = plan["invalidation"] - .01
    m.exit_bars = [dict(time_utc=trade["next_bar"], closed=True, low=close, high=plan["entry"],
                        open=plan["entry"], close=close, volume=10)]
    m.now += timedelta(minutes=2)
    m.worker.poll()
    closed, = m.rows()
    assert closed["state"] == "CLOSED" and closed["fills"][0]["reason"] == "INVALIDATED"
    assert not m.journal.records("SPY", "paper_management")
    with m.journal.connection() as db:
        from paper_evidence import session_report
        report = session_report(db, m.journal.sql, "SPY", m.day)
        intent, = report["intents"]
        assert intent["family"] == "A/B/C paper" and intent["ledger"] == "CLOSED"
        assert intent["first_book_gate"] == "missing_size" and intent["first_passing_book_et"]
        assert intent["net_pnl"] == pe.realized(closed)
        assert report["rankings"][0]["family"] == "A/B/C paper"
        assert not report["comparison"]
        assert not db.execute("SELECT 1 FROM qd25_delivery").fetchall()
        assert not db.execute("SELECT 1 FROM qd_gemini_job WHERE kind='review'").fetchall()


@pytest.mark.parametrize("case,expected", [("off","disabled"), ("revoked","not authorized"), ("one_bar", "waiting"),
                                           ("stale","waiting"), ("halted","candidate queued"), ("exception","evaluation error")])
def test_standalone_never_queues_without_authorization_or_qualified_fresh_rank(market, case, expected):
    m = market
    if case == "off":
        m.enabled = False
    if case == "revoked":
        m.watch = fresh_watch(monitor=("SPY",), paper=("SPY",), ai=())
    if case == "one_bar":
        m.plan["movement"].update(price_confirmed=False, closed_bars=1)
        m.plan["score"] -= 15
        assert m.plan["score"] >= 60
    if case == "stale":
        m.stale = True
    if case == "halted":
        with m.journal.connection() as db:
            m.book.set_meta(db, pe.LOSS_KEYS[pe.SHADOW], m.day)
    if case == "exception":
        m.scenarios.record = Mock(side_effect=RuntimeError("private details"))
    assert m.scan() == expected
    if case == "halted":
        assert m.ready.is_set() and m.journal.records("SPY", "gemini_entry")
        return
    if case == "one_bar":
        assert "two completed 5m price bars" in " ".join(m.journal.records("SPY", "gemini_scan")[0]["payload"]["reasons"])
    assert not m.ready.is_set() and not m.journal.records("SPY", "gemini_entry")
    event = m.journal.records("SPY", "paper_scan_event")[0]["payload"]
    assert event["phase"] == "evaluated" and "private details" not in str(event)


def test_watchlist_reports_effective_comparison_grants_even_after_hours(tmp_path):
    journal = Journal(tmp_path / "watch.sqlite", dsn="")
    source = Mock(token="hidden")
    source.watchlist.return_value = (dict(enabled=True, symbols=["SPY","SPX"],
                                         features={"SPY":["monitor","ai","paper"], "SPX":["monitor","paper"]}), "a"*40)
    elapsed = [0]
    watch = PaperWatchlist(journal, source, ticking=lambda:elapsed[0])
    after = pe.datetime(2026,12,15,22,0,tzinfo=pe.UTC)
    for scheduler_on, enabled, expected in ((True,False,[]), (True,True,["SPY"]), (False,True,[])):
        watch.abc_scheduler, watch.abc_comparison_entries = scheduler_on, enabled
        assert watch.refresh(lambda:after+timedelta(seconds=elapsed[0]))
        row, = journal.records("DESK", HEALTH_KIND)
        status = row["payload"]
        assert status["abc_scheduler"] == scheduler_on
        assert status["abc_comparison_entries"] == bool(scheduler_on and enabled)
        assert status["abc_comparison_symbols"] == expected and "hidden" not in str(status)
        elapsed[0] += 30

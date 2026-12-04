from datetime import datetime, timezone
from unittest.mock import ANY, Mock

import pytest
import paper_abc_scheduler as schedule


def fresh_watch(*, monitor=("SPY","SPX","QQQ"), ai=("SPY","SPX","QQQ"), paper=(), history=(), ready=True):
    from paper_watchlist import PaperWatchlist, VerifiedWatchlist
    watch = PaperWatchlist(None, None, ticking=lambda:0)
    watch.snapshot = (VerifiedWatchlist(0, {"monitor": monitor, "ai": ai, "paper": paper, "history": history}, "a" * 40, object())
                      if ready else None)
    return watch


def at(hour, minute):
    return datetime(2026, 11, 30, hour, minute, tzinfo=timezone.utc)


@pytest.mark.parametrize("hour,minute,expected", [(13, 59, None), (14, 0, "PREMARKET"),
                                                   (14, 30, "OPEN"), (20, 55, None), (21, 0, None)])
def test_scheduling_window(hour, minute, expected):
    assert schedule.planning_window(at(hour, minute)) == expected


def test_premarket_queues_only_requested_tickers():
    scenarios = Mock()
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda: at(14, 5), watchlist=fresh_watch())
    scenarios.premarket.assert_called_once_with(("SPY", "SPX", "QQQ"), at(14, 5))
    assert not scenarios.record.called
    assert not scenarios.daily.called


def test_open_queues_fresh_exact_symbols_without_creating_paper_entries(monkeypatch):
    scenarios = Mock()
    desk = lambda symbol, *args, **kwargs: Mock(ticker=symbol,now=args[0])
    monkeypatch.setattr(schedule, "Desk", desk)
    monkeypatch.setattr(schedule, "monitor_dte", lambda *args: 0)
    monkeypatch.setattr(schedule, "_pick_pair", lambda ctx, preference, now_fn: (ctx, {}, [{"source":"fixture","reasons":[]}]))
    monkeypatch.setattr(schedule, "read_workspace", lambda *args, **kwargs: {})
    def decision(ctx, read, **kwargs):
        if ctx.ticker == "SPX":
            raise RuntimeError("one feed unavailable")
        return (dict(symbol=ctx.ticker, price_context_ready=ctx.ticker == "QQQ"),)
    monkeypatch.setattr(schedule, "build_decision", decision)
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda: at(16, 0), watchlist=fresh_watch())
    scenarios.daily.assert_called_once_with(dict(symbol="QQQ", price_context_ready=True), {}, at(16, 0), still_allowed=ANY)
    assert not scenarios.record.called
    assert not scenarios.submit.called




def test_paid_queue_does_not_claim_old_reviews_or_other_tickers(tmp_path):
    from gemini_advisor import AdvisorQueue
    from research_journal import Journal
    journal = Journal(path=str(tmp_path / "plans.sqlite"))
    queue = AdvisorQueue(journal)
    queue.start()
    now = at(16, 0)
    with journal.connection() as db:
        queue.enqueue(db, "other", "plan", "NVDA", "2026-11-30", now, {})
        queue.enqueue(db, "old-review", "review", "SPY", "2026-11-30", now, {})
    client = Mock()
    assert not queue.process_one(client, lambda: now, plan_symbols=schedule.SYMBOLS)
    client.generate.assert_not_called()
    with journal.connection() as db:
        rows = queue.run(db, "SELECT DISTINCT state FROM qd_gemini_job").fetchall()
    assert rows == [("queued",)]




def test_primary_webull_route_receives_quote_and_history_snapshots(monkeypatch):
    feed = Mock()
    snapshots = {"quote": object(), "history": object()}
    feed.prices.side_effect = lambda symbols: {symbols[0]: snapshots}
    monkeypatch.setattr(schedule, "price_source", lambda *args: "Webull" if args[0] != "SPX" else "Schwab")
    monkeypatch.setattr(schedule, "monitor_dte", lambda *args: 0)
    contexts = []
    def read(ctx):
        contexts.append(ctx)
        return {"bars_ready": True}
    monkeypatch.setattr(schedule, "read_price", read)
    monkeypatch.setattr(schedule, "_cash_gate", lambda ctx, prices: {"source":ctx.price_provider,"reasons":[]})
    monkeypatch.setattr(schedule, "read_workspace", lambda *a, **kw: {})
    monkeypatch.setattr(schedule, "build_decision", lambda ctx,*a,**kw: ({"symbol":ctx.ticker},))
    schedule.scan_plans(Mock(), None, feed, None, now_fn=lambda: at(16, 0), watchlist=fresh_watch())
    assert [(ctx.ticker, ctx.webull_prices) for ctx in contexts] == [
        ("SPY", snapshots), ("SPX", None), ("QQQ", snapshots)]
    assert [args[0][0] for args in feed.prices.call_args_list] == [["SPY"], ["QQQ"]]


def test_paper_review_records_wait_without_queuing_closeout_plan(monkeypatch):
    scenarios, journal, recorder = Mock(), Mock(), Mock()
    journal.records.return_value = [{"payload":{"history":["SPY"]}}]
    monkeypatch.setattr(schedule, "Desk", lambda symbol, *args, **kwargs: Mock(ticker=symbol,now=args[0]))
    monkeypatch.setattr(schedule, "monitor_dte", lambda *args: 0)
    monkeypatch.setattr(schedule, "_pick_pair", lambda ctx, preference, now_fn: (ctx, {}, [{"source":"fixture","reasons":[]}]))
    monkeypatch.setattr(schedule, "read_workspace", lambda *args, **kwargs: {"test": True})
    monkeypatch.setattr(schedule, "build_decision", lambda ctx, *a, **k: (
        {"symbol":ctx.ticker, "price_context_ready":False, "status":"WAIT", "missing":["Flow unavailable"]},))
    monkeypatch.setattr("v3_movement.record", recorder)
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda:at(20, 56), review_journal=journal,
                        watchlist=fresh_watch(monitor=("SPY",),history=("SPY",),ai=()))
    recorder.assert_called_once()
    assert recorder.call_args.args[1].ticker == "SPY"
    assert recorder.call_args.args[3]["status"] == "WAIT"
    assert recorder.call_args.kwargs == {"paper_review": True}
    scenarios.daily.assert_not_called()


@pytest.mark.parametrize("watch", [None, fresh_watch(ready=False)])
def test_missing_authority_prevents_premarket_and_rth_provider_work(monkeypatch, watch):
    scenarios, fetch = Mock(), Mock(side_effect=AssertionError("unauthorized read"))
    monkeypatch.setattr(schedule, "monitor_dte", fetch)
    for now in (at(14, 0), at(16, 0)):
        schedule.scan_plans(scenarios, None, None, None, now_fn=lambda:now, watchlist=watch)
    fetch.assert_not_called()
    scenarios.premarket.assert_not_called()
    scenarios.daily.assert_not_called()


def test_claim_filter_applies_to_all_paid_job_types(tmp_path):
    from gemini_advisor import AdvisorQueue, OpenAIAdvisor
    from research_journal import Journal
    journal = Journal(tmp_path/"billing.sqlite", dsn="")
    queue = AdvisorQueue(journal)
    queue.start()
    now = at(16, 0)
    journal.insert("saved", "DESK", "watch_permissions", "watchlist", now, {"ai":["SPY"]})
    with journal.connection() as db:
        for kind in ("review", "kli", "plan"):
            queue.enqueue(db, kind, kind, "SPY", "2026-11-30", now, {})
    client = OpenAIAdvisor(journal, "test", {}.get)
    client.run_job = Mock(side_effect=AssertionError("unauthorized inference"))
    assert not queue.process_one(client, lambda:now, allowed_symbols=())
    assert not queue.process_one(client, lambda:now, allowed_symbols=("IWM",))
    client.run_job.assert_not_called()


@pytest.mark.parametrize("variant, expect_entry", [("published",True),("queued",False),("other_source",False),
                                                   ("unpublished_clock",False),("superseded",False),("revoked",False)])
def test_standalone_abc_requires_current_publication_and_never_delivers(tmp_path, monkeypatch,variant,expect_entry):
    from datetime import timedelta
    from types import SimpleNamespace
    from copy import deepcopy
    from research_journal import Journal
    from gemini_strategy import ScenarioMonitor
    from test_gemini_paper import inputs, daily_plan, OK_MODEL
    plan, read, now = inputs()
    plan.update(rank_contracts=True)
    day = plan["session"]
    journal = Journal(tmp_path/"scenario.sqlite",dsn="")
    scenarios = ScenarioMonitor(journal,clock=lambda:now)
    published = daily_plan(plan,read,now,"A")
    published["input"]["as_of"] = (now-timedelta(minutes=2)).isoformat()
    if variant == "queued":
        published["state"] = "queued"
    if variant == "other_source":
        published["input"]["source"] = "Different broker"
    if variant == "unpublished_clock":
        published["input"]["as_of"] = (now+timedelta(seconds=30)).isoformat()
    stored = deepcopy(published)
    if variant == "superseded":
        stored["id"] = "new"
    monkeypatch.setattr(scenarios.jobs,"session_plan",lambda *args: stored)
    monkeypatch.setattr("gemini_strategy.model_summary",lambda *args: OK_MODEL)
    from test_paper_dashboard import qualified
    def rank(ctx, candidate, read, **kwargs):
        ranked = qualified(candidate, now, 105)
        ranked["contract_recommendation"]["daily_capacity_verified"] = True
        return ranked
    monkeypatch.setattr("decision_flow.finalize_contract", rank)
    allowed = iter((True, variant != "revoked"))
    try:
        scenarios.record(plan,read,now,SimpleNamespace(scope="0DTE"),published=published,
                         still_allowed=lambda:next(allowed))
        entries = journal.records("SPY","gemini_entry",scope=day)
        assert bool(entries) is expect_entry
        if entries:
            assert entries[0]["payload"]["plan"]["standalone_abc"] is True
            assert entries[0]["payload"]["plan"]["gemini"]["plan_id"] == "frozen"
        with journal.connection() as db:
            assert db.execute("SELECT count(*) FROM qd25_delivery").fetchone()[0] == 0
    finally:
        scenarios.close()


def test_spx_worker_distinguishes_absent_reader_from_explicit_provider_preference():
    webull = {"source": "Webull", "reasons": ["Waiting for a cash quote."]}
    tradytics = {"source": "Tradytics", "reasons": ["Cash quote behind setup."]}
    attempts = [webull, tradytics]
    result = schedule._worker_routes("SPX", "Auto", None, attempts)
    assert result[0]["cash_codes"] == ["worker_source_unconfigured"]
    assert result[0]["quote_state"] == "NOT CONFIGURED" and result[0]["reasons"]
    assert result[1:] == attempts and len(attempts) == 2
    excluded = schedule._worker_routes("SPX", "Webull", object(), [webull])
    assert excluded[-1]["cash_codes"] == ["worker_source_not_selected"] and excluded[-1]["reasons"]
    failed = {"source":"Schwab","reasons":["AUTH REQUIRED"]}
    assert schedule._worker_routes("SPX", "Auto", object(), [failed, webull]) == [failed, webull]
    assert schedule._worker_routes("SPY", "Auto", None, attempts) == attempts

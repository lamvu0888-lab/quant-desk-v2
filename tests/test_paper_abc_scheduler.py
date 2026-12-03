from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
import paper_abc_scheduler as schedule


def at(hour, minute):
    return datetime(2026, 11, 30, hour, minute, tzinfo=timezone.utc)


@pytest.mark.parametrize("hour,minute,expected", [(13, 59, None), (14, 0, "PREMARKET"),
                                                   (14, 30, "OPEN"), (20, 55, None), (21, 0, None)])
def test_scheduling_window(hour, minute, expected):
    assert schedule.planning_window(at(hour, minute)) == expected


def test_premarket_queues_only_requested_tickers():
    scenarios = Mock()
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda: at(14, 5))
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
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda: at(16, 0))
    scenarios.daily.assert_called_once_with(dict(symbol="QQQ", price_context_ready=True), {}, at(16, 0))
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
    schedule.scan_plans(Mock(), None, feed, None, now_fn=lambda: at(16, 0))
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
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda:at(20, 56), review_journal=journal)
    recorder.assert_called_once()
    assert recorder.call_args.args[1].ticker == "SPY"
    assert recorder.call_args.args[3]["status"] == "WAIT"
    assert recorder.call_args.kwargs == {"paper_review": True}
    scenarios.daily.assert_not_called()


def test_saved_permissions_drive_background_jobs_without_default_paid_symbols():
    journal, scenarios = Mock(), Mock()
    journal.records.return_value = [{"payload": {"ai": ["NVDA"], "history": ["AMD"]}}]
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda: at(14, 5), review_journal=journal)
    scenarios.premarket.assert_called_once_with(("NVDA",), at(14, 5))
    scenarios.reset_mock()
    journal.records.return_value = []
    schedule.scan_plans(scenarios, None, None, None, now_fn=lambda: at(14, 5), review_journal=journal)
    scenarios.premarket.assert_not_called()

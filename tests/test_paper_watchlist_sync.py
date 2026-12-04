from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import paper_abc_scheduler as scheduler
from instrument_universe import FEATURES
from paper_watchlist import PaperWatchlist, watchlist_source
from research_journal import Journal


OPEN = datetime(2026, 12, 3, 14, 30, tzinfo=timezone.utc)
NOW = OPEN + timedelta(minutes=40)


def config(values):
    return lambda key, default="": values.get(key, default)


def latest(journal):
    return scheduler.watch_permissions(journal)


def test_legacy_watchlist_cannot_grant_new_capabilities_and_removals_persist(tmp_path):
    journal = Journal(tmp_path / "legacy.sqlite", dsn="")
    journal.insert("before", "DESK", "watch_permissions", "watchlist", NOW,
                   {k: ["QQQ", "SPY"] for k in FEATURES})
    source = Mock()
    source.watchlist.return_value = ({"enabled": True, "symbols": ["SPY", "IWM"]}, "real-sha")
    times = [0]
    watch = PaperWatchlist(journal, source, ticking=lambda:times[0])
    assert watch.refresh(lambda: NOW + timedelta(seconds=1))
    assert watch.ready() and latest(journal) == {k: ["SPY"] for k in FEATURES}
    assert watch.allows("SPY") and not watch.allows("IWM")
    assert watch.refresh(lambda: NOW + timedelta(seconds=2))
    assert len(journal.records("DESK", "watch_permissions")) == 2
    times[0] += 30
    source.watchlist.return_value = ({"enabled": False, "symbols": ["SPY", "IWM"]}, "new-sha")
    assert watch.refresh(lambda: NOW + timedelta(seconds=3))
    assert not latest(journal)["paper"]


def test_explicit_ticker_permissions_and_failed_refresh_expiry(tmp_path):
    journal = Journal(tmp_path / "explicit.sqlite", dsn="")
    source = Mock()
    source.watchlist.return_value = ({"enabled": True, "symbols": ["IWM", "AAPL"],
                                      "features": {"IWM": ["monitor", "paper", "discord"]}}, "revision")
    times = [1]
    watch = PaperWatchlist(journal, source, ticking=lambda: times[0])
    assert watch.refresh(lambda: NOW)
    assert latest(journal)["monitor"] == ["AAPL", "IWM"]
    assert latest(journal)["paper"] == latest(journal)["discord"] == ["IWM"]
    source.watchlist.side_effect = TimeoutError
    times[0] += 30
    assert not watch.refresh(lambda: NOW)
    times[0] = 91
    assert watch.ready()
    times[0] = 92
    assert not watch.ready() and not watch.allows("IWM")
    assert latest(journal)["paper"] == ["IWM"]


def test_repo_fallback_does_not_forward_an_unscoped_token():
    shared = watchlist_source(config({"RENDER_GIT_REPO_SLUG": "example/project", "RENDER_GIT_BRANCH": "release",
                                      "MONITOR_GITHUB_TOKEN": "unscoped-test"}))
    assert shared.configured and shared.repo == "example/project" and shared.branch == "release"
    assert "Authorization" not in shared._headers()
    explicit = watchlist_source(config({"RENDER_GIT_REPO_SLUG": "other/project", "MONITOR_GITHUB_REPO": "owner/repo",
                                        "MONITOR_GITHUB_BRANCH": "main", "MONITOR_GITHUB_TOKEN": "test"}))
    assert explicit.repo == "owner/repo" and explicit._headers()["Authorization"].endswith("test")
    assert watchlist_source(config({})) is None


def test_original_early_scan_respects_monitor_and_paper_and_leaves_abc_unchanged(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "desk.sqlite", dsn="")
    journal.insert("permissions", "DESK", "watch_permissions", "watchlist", NOW, {
        "monitor": ["SPY", "QQQ"], "paper": ["SPY", "IWM"], "ai": ["SPY"],
        "discord": ["SPY"], "history": ["QQQ"],
    })
    main_scan = Mock()
    kli_scan = Mock()
    v3_scan = Mock()
    monkeypatch.setattr("monitor_engine.process_paper_scan", main_scan)
    monkeypatch.setattr("kli_worker.record_scan", kli_scan)
    monkeypatch.setattr("v3_movement.record", v3_scan)
    monkeypatch.setattr(scheduler, "monitor_dte", lambda *_: 0)
    monkeypatch.setattr(scheduler, "_pick_pair", lambda ctx, *_: (replace(ctx), {"price": True}, [{"reasons": []}]))
    monkeypatch.setattr(scheduler, "read_workspace", lambda ctx, **kw: {})
    monkeypatch.setattr(scheduler, "build_decision",
                        lambda ctx, *a, **k: ({"symbol": ctx.ticker, "price_context_ready": True},))
    advisor = Mock()
    from test_paper_abc_scheduler import fresh_watch
    watch = fresh_watch(monitor=("SPY","QQQ"), ai=("SPY",), paper=("SPY",), history=("QQQ",))
    scheduler.scan_plans(advisor, None, None, None, now_fn=lambda: NOW, review_journal=journal, watchlist=watch)
    main_scan.assert_called_once()
    assert main_scan.call_args.args[1].ticker == "SPY" and main_scan.call_args.args[1].journal is journal
    assert set(main_scan.call_args.kwargs["flags"]) == {"monitor", "paper", "ai"}
    assert {call.args[1].ticker for call in kli_scan.call_args_list} == {"SPY", "QQQ"}
    advisor.daily.assert_called_once()
    advisor.submit.assert_not_called()
    main_scan.reset_mock()
    scheduler.scan_plans(advisor, None, None, None, now_fn=lambda: NOW, review_journal=journal)
    main_scan.assert_not_called()


def test_rth_closeout_never_uses_premarket_or_weekends():
    assert not scheduler.paper_closeout(NOW)
    assert scheduler.paper_closeout(OPEN + timedelta(hours=6, minutes=31))
    assert not scheduler.paper_closeout(OPEN + timedelta(hours=6, minutes=51))
    assert not scheduler.paper_closeout(OPEN + timedelta(days=2, hours=6, minutes=31))

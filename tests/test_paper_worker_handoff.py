"""A rolling replacement must own the same session lock before doing any work."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event
import time
from unittest.mock import Mock

import pytest

import paper_dashboard as dashboard
from paper_engine import PaperLedger
from research_journal import Journal
from tests.test_openai_postgres import worker_journals


class StandbyStop(Event):
    def __init__(self):
        super().__init__()
        self.waiting = Event()

    def wait(self, timeout=None):
        self.waiting.set()
        return super().wait(timeout)


def test_pg_rolling_replacement_waits_through_incumbent_cleanup(worker_journals, monkeypatch):
    journal, observer = worker_journals[:2]
    stopping = StandbyStop()
    active, draining, drained = Event(), Event(), Event()
    initialize = Mock(wraps=journal.initialize)
    monkeypatch.setattr(journal, "initialize", initialize)
    monkeypatch.setattr(dashboard, "Journal", lambda **kw: journal if kw["initialize"] is False else None)

    def serve(owned, ledger, assert_lock, once, stop):
        assert owned is journal and not once
        assert_lock()
        active.set()
        try:
            assert stop.wait(8)
        finally:
            draining.set()
            assert drained.wait(8)

    monkeypatch.setattr(dashboard, "_run_active_worker", serve)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with PaperLedger(observer).lock() as incumbent:
                replacement = pool.submit(dashboard._serve_worker, False, stopping)
                assert stopping.waiting.wait(5)
                incumbent()
                assert not replacement.done() and not active.is_set()
                initialize.assert_not_called()
                # Command-line one-shot remains a useful immediately failing probe.
                with pytest.raises(RuntimeError, match="Another paper worker"):
                    dashboard._serve_worker(True, Event())
                initialize.assert_not_called()
            assert active.wait(5)
            initialize.assert_called_once()
            stopping.set()
            assert draining.wait(5)
            with pytest.raises(RuntimeError, match="Another paper worker"):
                with PaperLedger(observer).lock():
                    pytest.fail("Acquired ownership while the previous worker was draining")
            drained.set()
            replacement.result(timeout=5)
            with PaperLedger(observer).lock() as acquired:
                acquired()
        finally:
            stopping.set()
            drained.set()


@pytest.mark.skipif(sys.platform == "win32", reason="Render delivers POSIX SIGTERM")
@pytest.mark.parametrize("incumbent", [False, True], ids=["standby", "active"])
def test_sigterm_wakes_sleeping_worker_and_exits_cleanly(tmp_path, incumbent):
    # Exercise actual signal registration and PG-independent shutdown without network or paid work.
    code = """
import sys
from unittest.mock import Mock
import paper_dashboard as d
settings = dict(MONITOR_JOURNAL_PATH=sys.argv[1], TRADYTICS_API_KEY="test", WEBULL_APP_KEY="test", WEBULL_APP_SECRET="test")
d.config = lambda key, default="": settings.get(key, default)
d.Settings.load = lambda *_: Mock(endpoint="api.webull.com")
d.make_schwab_store = lambda *_: None
d.WebullFeedStore = d.FeedStore = d.TradyticsClient = lambda *args: Mock()
d.configured_advisor = lambda *_: None
d.PaperWorker.poll = lambda *_: print("fixture active poll", flush=True)
settings.update(QD_PAPER_ABC_SCHEDULER="", QD_PAPER_ABC_COMPARISON_ENTRIES="", MONITOR_JOURNAL_DSN="")
d.run_worker()
"""
    journal = Journal(path=tmp_path / "ledger.sqlite", dsn="", initialize=False)
    outer = nullcontext() if incumbent else PaperLedger(journal).lock()
    with outer, (tmp_path/"subprocess.log").open("w+") as log:
        with subprocess.Popen([sys.executable, "-u", "-c", code, str(journal.path)],
                              cwd=Path(dashboard.__file__).parent, stdout=log, stderr=subprocess.STDOUT) as process:
            try:
                marker = "fixture active poll" if incumbent else "Paper worker on standby"
                deadline = time.monotonic() + 12
                while True:
                    output = (tmp_path/"subprocess.log").read_text()
                    if marker in output:
                        break
                    assert process.poll() is None and time.monotonic() < deadline, output
                    time.sleep(.03)
                process.send_signal(signal.SIGTERM)
                assert process.wait(timeout=4) == 0
                assert journal.path.exists() == incumbent
            finally:
                if process.poll() is None:
                    process.kill()


def test_shutdown_during_price_read_leaves_following_tickers_for_replacement(tmp_path, monkeypatch):
    import paper_abc_scheduler as schedule
    from tests.test_paper_abc_scheduler import at, fresh_watch

    stopped, symbols = Event(), []
    journal = Journal(tmp_path / "scan.sqlite", dsn="")
    watch = fresh_watch(paper=("SPY", "SPX", "QQQ"))
    monkeypatch.setattr(schedule, "monitor_dte", lambda *args:0)

    def stop_during_read(ctx, *args):
        symbols.append(ctx.ticker)
        stopped.set()
        return ctx, {}, []

    monkeypatch.setattr(schedule, "_pick_pair", stop_during_read)
    decision = Mock(side_effect=AssertionError("New evaluation began while draining"))
    monkeypatch.setattr(schedule, "build_decision", decision)
    schedule.scan_plans(None, None, None, None, now_fn=lambda:at(16, 0),
                        review_journal=journal, watchlist=watch, stopping=stopped)
    assert symbols == ["SPY"]
    decision.assert_not_called()
    assert not journal.records("SPY", "paper_scan_health")

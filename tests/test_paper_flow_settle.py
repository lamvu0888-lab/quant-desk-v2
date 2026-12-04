from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event
from time import monotonic, sleep

import pytest

from flow_diagnostics import flow_health
from paper_abc_scheduler import _settle_paper_flow
from terminal_views import Desk
from tradytics_feed import FeedStore, Snapshot


PRIOR_RECEIPT = datetime(2026, 12, 4, 16, 21, 48, tzinfo=timezone.utc)
START = datetime(2026, 12, 4, 16, 22, 51, tzinfo=timezone.utc)
INTERVALS = ("5m", "1m")


class TimelineClient:
    """Native data with distinct quote/HTTP clocks and a controlled in-flight refresh."""
    configured = True

    def __init__(self, receipt):
        self.calls = Counter()
        self.started = {interval: Event() for interval in INTERVALS}
        self.resume = Event()
        self.receipt = receipt

    def refresh_delay(self, delay):
        return 0  # A new scan is due. Any accidental unpaused retry launches another provider read.

    def get(self, name, *, symbol, dte, interval):
        assert (name, symbol, dte) == ("timeline", "SPX", 0)
        self.calls[interval] += 1
        received = PRIOR_RECEIPT
        if self.calls[interval] > 1:
            self.started[interval].set()
            if not self.resume.wait(4):
                raise TimeoutError("Fixture never released the refresh")
            received = self.receipt
        minutes = int(interval[:-1])
        completed = received.replace(second=0, microsecond=0, minute=received.minute // minutes * minutes)
        rows = [{"time": (completed - timedelta(minutes=i * minutes)).isoformat(),
                 "net_premium_usd": 200} for i in (3, 2, 1, 0)]
        return Snapshot(rows, {"interval": interval, "symbol": symbol}, received)


def await_cache(store):
    deadline = monotonic() + 4
    for interval in INTERVALS:
        while store.get("timeline", paused=True, symbol="SPX", dte=0, interval=interval).loading:
            assert monotonic() < deadline, "Fixture refresh did not finish"
            sleep(.001)


@pytest.mark.parametrize("condition", ["refreshed", "timeout", "future_receipt"])
def test_a_due_native_refresh_is_shared_and_bounded(condition):
    later = START + timedelta(seconds=8 if condition == "future_receipt" else .08)
    client = TimelineClient(later)
    store = FeedStore(client)
    now = START
    pauses = []
    ctx = Desk("SPX", START, store, False, False, 0, True)

    def pause(delay):
        nonlocal now
        now += timedelta(seconds=delay)
        pauses.append(delay)
        assert all(event.wait(4) for event in client.started.values())
        if condition != "timeout":
            client.resume.set()
            await_cache(store)

    try:
        # Populate a real FeedStore with the previous scan's 11:21:48 receipts.
        for interval in INTERVALS:
            store.get("timeline", symbol="SPX", dte=0, interval=interval)
        await_cache(store)
        flows = _settle_paper_flow(ctx, lambda: now, pause=pause)
        decision = replace(ctx, now=now)
        minute = flow_health(flows["1m"], decision, 1, START.replace(second=0), 1, 100, 3)
        five = flow_health(flows["5m"], decision, 5, START.replace(minute=20, second=0), 1, 100, 2)
        if condition == "refreshed":
            assert (minute["status"], minute["confirmation"]) == ("fresh", "confirmed")
            assert minute["received_at"] == later.isoformat() and minute["latest_close"] == START.replace(second=0).isoformat()
            assert five["status"] == "fresh" and five["received_at"] == later.isoformat()
        elif condition == "timeout":
            assert sum(pauses) == 1
            assert minute["status"] == "late" and minute["received_at"] == PRIOR_RECEIPT.isoformat()
            assert five["status"] == "fresh"  # The five-minute boundary hasn't advanced.
        else:
            assert later > decision.now
            assert all(f.error.status == "WAITING" and not f.rows for f in flows.values())
        assert client.calls == {"1m": 2, "5m": 2}
    finally:
        client.resume.set()
        store.close()


def test_complete_kli_scan_consumes_the_preselected_flow_pair_once(tmp_path, monkeypatch):
    from paper_engine import KLI
    from tests.test_standalone_fill_replay import replay

    reads = []
    positions, _, _ = replay(tmp_path, monkeypatch, "SPX", KLI, native_reads=reads)
    assert any(row["state"] == "OPEN" and row["track"] == KLI for row in positions)
    assert reads == [("5m", False), ("1m", False), ("5m", True), ("1m", True)]

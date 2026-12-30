from threading import Event
from time import monotonic

from overview_reads import Reads, warming


def test_no_wait_single_flight_and_backpressure():
    release = Event()
    started = Event()
    calls = []
    def slow():
        calls.append(1)
        started.set()
        release.wait(5)
        return ["SPY"]
    reads = Reads(workers=1, capacity=1)
    try:
        assert reads.poll("SPY", slow, 60) == (None, True)
        assert started.wait(2)
        before = monotonic()
        for _ in range(100):
            assert reads.poll("SPY", slow, 60) == (None, True)
            assert reads.poll("QQQ", slow, 60) == (None, True)
        assert monotonic() - before < 1
        assert calls == [1]
        release.set()
        reads.entries["SPY"][1].result(timeout=2)
        assert reads.poll("SPY", slow, 60) == (["SPY"], False)
        assert reads.poll("QQQ", slow, 60) == (None, True)
    finally:
        release.set()
        reads.pool.shutdown()


def test_markers_expire_even_during_outage():
    release = Event()
    now = [1]
    reads = Reads(workers=1, clock=lambda: now[0])
    def load():
        return ["marker"]
    try:
        reads.poll("a", load, 2, 3)
        reads.entries["a"][1].result(timeout=2)
        now[0] = 3
        assert reads.poll("a", lambda: release.wait(5), 2, 3) == (["marker"], True)
        now[0] = 6
        assert reads.poll("a", load, 2, 3) == (None, True)
    finally:
        release.set()
        reads.pool.shutdown()


def test_cold_polling_is_bounded_and_restarts_on_symbol_change():
    state = {}
    assert warming(state, "SPY", 1)
    assert warming(state, "SPY", 12)
    assert not warming(state, "SPY", 13)
    assert warming(state, "SPX", 13)


def test_chart_levels_have_no_future_or_cross_ticker_leakage(monkeypatch):
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace
    import overview_reads
    import kli_levels
    now = datetime(2026,12,30,15,tzinfo=timezone.utc)
    reads = Reads()
    monkeypatch.setattr(overview_reads, "overlays", reads)
    def load(request, cutoff):
        assert not hasattr(request, "webull_store")
        return [SimpleNamespace(at=cutoff, label=request.ticker)]
    monkeypatch.setattr(kli_levels, "_sessions", load)
    ctx = SimpleNamespace(journal=SimpleNamespace(dsn="test"), ticker="SPY", session=now.date())
    try:
        assert not overview_reads.session_levels(ctx, now)
        next(iter(reads.entries.values()))[1].result(timeout=2)
        assert overview_reads.session_levels(ctx, now)[0].label == "SPY"
        assert not overview_reads.session_levels(ctx, now-timedelta(seconds=1))
        ctx.ticker="QQQ"
        assert not overview_reads.session_levels(ctx, now)
    finally:
        reads.pool.shutdown()

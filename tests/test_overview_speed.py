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

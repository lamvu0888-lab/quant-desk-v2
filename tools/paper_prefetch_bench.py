"""Paired controlled paper-entry benchmark. Synthetic latency, no network or database."""

from datetime import timedelta
from statistics import median
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch

from paper_engine import attempt_entry
from tests.test_ranked_paper_path import START, CODE, desk, trade, snap
from tests.test_paper_tape import build


def trial(parallel, seconds):
    signal = trade()
    start = monotonic()

    def now():
        return START + timedelta(seconds=monotonic() - start)

    def read(client, codes, get_now):
        if client is None:
            return {}
        sleep(seconds)
        tick = get_now()
        return {CODE: dict(snap(tick)[CODE], received_at=tick)}

    tape = build(now=now)
    tape.webull = object()
    tape.ready = Event()
    with (
        patch("paper_tape.snapshot_quotes", read),
        patch("paper_engine.snapshot_quotes", read),
    ):
        if parallel:
            tape.reserve([signal], [], now())
            thread = Thread(target=tape.run, args=("pending",), daemon=True)
            thread.start()
        try:
            sleep(seconds)  # Cash becomes available.
            ctx = desk(now())
            if parallel:
                ctx.paper_tape = tape
            attempt_entry(signal, ctx, tape.webull, False, now)
            if parallel and signal["state"] == "PENDING":
                assert tape.ready.wait(1)
                attempt_entry(signal, ctx, tape.webull, False, now)
            elapsed = (monotonic() - start) * 1000
            assert signal["state"] == "OPEN" and signal["contract"] == CODE
            assert signal["entry_ask"] == 2.40 and signal["premium_stop_bid"] == 1.68
            assert signal["entry_path"] == ("prefetched" if parallel else "lookup")
            return elapsed
        finally:
            if parallel:
                tape.stop.set()
                tape.refresh.set()
                thread.join(2)


if __name__ == "__main__":
    from market_session import session_state

    session_state(START)
    results = {True: [], False: []}
    for i in range(30):
        for parallel in (bool(i % 2), not i % 2):
            results[parallel].append(trial(parallel, 0.08))
    for parallel, times in results.items():
        print(
            "prefetch" if parallel else "sequential",
            len(times),
            "fixtures with 80 ms per read, median ms",
            round(median(times), 2),
        )

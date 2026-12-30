"""Bound background I/O for optional Overview overlays only.

Never send a Streamlit session, a broker client or a transaction to the pool.
Consumers only receive completed snapshots. Position and warning results
never feed entry decisions or contract ranking.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from threading import Lock
from time import monotonic
from types import SimpleNamespace


class Reads:
    def __init__(self, workers=2, capacity=12, clock=monotonic):
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="overview")
        self.clock = clock
        self.capacity = capacity
        self.lock = Lock()
        self.entries = {}

    def poll(self, key, load, ttl, grace=0):
        """Return (value, pending). Expire from start to bound stale display."""
        with self.lock:
            now = self.clock()
            previous = None
            expires = 0
            if key in self.entries:
                started, future, previous, expires = self.entries[key]
                if not future.done():
                    return (previous if now < expires else None), True
                try:
                    previous = future.result()
                except Exception:
                    previous = None
                expires = started + ttl + grace
                if now < started + ttl:
                    return previous, False
            elif len(self.entries) >= self.capacity:
                done = [k for k, (_, f, _, _) in self.entries.items() if f.done()]
                if not done:
                    return None, True
                del self.entries[min(done, key=lambda k: self.entries[k][0])]
            self.entries[key] = now, self.pool.submit(load), previous, expires
            return (previous if now < expires else None), True


overlays = Reads()
history = Reads(workers=1, capacity=6)


def identity(journal):
    return sha256(str(journal.dsn or journal.path).encode()).hexdigest()


def markers(journal, ticker, day):
    from contract_plan_view import pinned_positions
    request = SimpleNamespace(ticker=ticker, preview=False, journal=journal)
    key = ("positions", identity(journal), ticker, str(day))
    value, pending = overlays.poll(key, lambda: pinned_positions(request, all_tracks=True), 2, 3)
    return deepcopy(value), pending


def historical_warning(journal, ticker, day, now):
    from warning_history import archive
    key = ("warning", identity(journal), ticker, day)
    result, _ = overlays.poll(key, lambda: archive(journal, ticker, now, session=day), 300, 30)
    return deepcopy(result) if result else {}


def warming(state, scope, now):
    """Short cold-start polling even outside RTH. Return to normal cadence once settled."""
    key = "_overview_start"
    if state.get(key, (None,))[0] != scope:
        state[key] = (scope, now)
    return now - state[key][1] < 12


def session_levels(ctx, cutoff):
    """Only precomputed levels for this chart. Keep all live gates synchronous."""
    from kli_levels import _sessions
    if not getattr(ctx.journal, "dsn", None):
        return _sessions(ctx, cutoff)
    request = SimpleNamespace(ticker=ctx.ticker, session=ctx.session, journal=ctx.journal)
    key = ("levels", identity(ctx.journal), ctx.ticker, str(ctx.session))
    levels, _ = overlays.poll(key, lambda: _sessions(request, cutoff), 60, 10)
    return [level for level in levels or () if level.at <= cutoff]

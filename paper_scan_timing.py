"""Process-local paper worker diagnostics. No journal writes or raw exception data."""
from collections import OrderedDict
from datetime import datetime
import json
from threading import Lock
from time import monotonic_ns

_STAGES = frozenset("""
    candidate_settle hedge_settle exit_decision exit_pressure early_last early_history
    early_reserve decision_last active_candidates candidate_last original_history
    original_reserve hedge_last hedge_write decision_write ingest
""".split())
_lock = Lock()
_committed = OrderedDict()
_recent = {}


def _emit(event, symbol, stage, **metrics):
    # A fixed key space, one line per root/stage per 30s. Never block on a DB.
    if symbol not in ("SPX", "SPY", "QQQ", "ALL"):
        return
    key = (event, symbol, stage)
    now = monotonic_ns()
    with _lock:
        if now < _recent.get(key, 0):
            return
        _recent[key] = now + 30_000_000_000
    print(json.dumps(dict(event=event, symbol=symbol, stage=stage, **metrics),
                     separators=(",", ":")), flush=True)


def timed(symbol, stage, fn, *args, **kwargs):
    start = monotonic_ns()
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        try:
            if stage in _STAGES and getattr(exc, "sqlstate", None) == "57014":
                _emit("paper_cancel_v1", symbol, stage, sqlstate="57014",
                      elapsed_ms=(monotonic_ns() - start) // 1_000_000)
        except Exception:
            pass
        raise


def committed(ready, ident):
    # Called only after successful journal context exit. An independent poll
    # may already have observed the row. Never infer a missing commit clock.
    if ready is None:
        return
    try:
        at = monotonic_ns()
        with _lock:
            _committed[ident] = at
            if len(_committed) > 256:
                _committed.popitem(last=False)
    except Exception:
        pass
    ready.set()


def report_first(trade, family, checked_ns):
    """Report after the ledger transaction. Origin is not the commit clock."""
    if checked_ns is None:
        return
    try:
        with _lock:
            observed = _committed.pop(trade["id"], None)
        delta = checked_ns - observed if observed is not None else -1
        elapsed = delta // 1_000_000 if 0 <= delta <= 300_000_000_000 else None
        origin = datetime.fromisoformat(trade["origin"])
        check = datetime.fromisoformat(trade["first_fill_check"])
        age = int((check - origin).total_seconds() * 1000)
        if family in ("original", "early", "profile", "rotation"):
            _emit("paper_first_check_v1", trade["symbol"], family,
                  commit_return_to_check_ms=elapsed,
                  origin_to_check_ms=age if 0 <= age <= 300_000 else None)
    except Exception:
        pass

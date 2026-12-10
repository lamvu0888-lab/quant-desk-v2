"""Offline coverage of the paper worker's native SPX quote/candle cache during a 429."""
from concurrent.futures import Future
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from paper_abc_scheduler import _pick_pair
from paper_scan_health import summary
from schwab_feed import normalize_history, normalize_quote
from terminal_views import Desk
from tradytics_feed import FeedError, FeedStore, Snapshot, _Entry

UTC = timezone.utc
OPEN = datetime(2026, 12, 10, 14, 30, tzinfo=UTC)
MIN = timedelta(minutes=1)


def broker_snapshots(now, event, received, bar_received=None):
    bar_received = bar_received or received
    quote = normalize_quote({"$SPX": {"symbol": "$SPX", "assetMainType": "INDEX", "realtime": True,
                                      "quote": {"tradeTime": int(event.timestamp()*1000), "lastPrice": 100}}},
                            received)
    candles = [{"datetime": int((OPEN + n*MIN).timestamp()*1000), "open": 100, "close": 101,
                "high": 102, "low": 99} for n in range((now-OPEN)//MIN)]
    rows = normalize_history({"symbol": "$SPX", "candles": candles}, bar_received)
    return {"quote": quote, "history": Snapshot({"candles": rows}, {"source": "Schwab", "symbol": "SPX",
                                                                   "session": None}, bar_received)}


def paper_read(now, snapshots, *, errors=None, enabled=True):
    client = Mock(configured=True, refresh_delay=lambda seconds: seconds)
    cache = FeedStore(client, cadence=lambda name, snapshot: 300)
    for name, snap in snapshots.items():
        entry = _Entry()
        cache._entries[name, (("symbol", "SPX"),)] = entry
        for outcome in [snap, *(errors or {}).get(name, [])]:
            done = Future()
            if isinstance(outcome, str):
                done.set_exception(FeedError(outcome, "offline fixture", 60))
            else:
                done.set_result((outcome, 0, None))
            cache._pending += 1
            cache._finish(name, entry, done)
    ctx = Desk("SPX", now, None, False, False, 0, True, "Schwab", schwab_store=cache)
    ctx.paper_cash_scan = enabled
    try:
        selected, prices, attempts = _pick_pair(ctx, "Schwab", lambda: now, pause=lambda _: None)
        client.get.assert_not_called()
        return selected, prices, attempts, cache.get("quote", symbol="SPX")
    finally:
        cache.close()


# Decision, quote event and the two receipt clocks come from the Dec 10 saved scan rows.
# Prices and candle values are fixtures. These are cash-gate tests, not historical fills.
@pytest.mark.parametrize("minutes,scan_us,event_us,q_receipt_us,h_receipt_us", [
    (26, 17_188_329, 5_072_000, 5_951_946, 5_982_452),
    (65, 33_421_091, 5_047_000, 5_588_654, 5_212_420),
])
@pytest.mark.parametrize("failed", [("quote",), ("history",), ("quote", "history")])
def test_rate_limited_refresh_preserves_current_native_cash_pair(minutes, scan_us, event_us, q_receipt_us, h_receipt_us, failed):
    boundary = OPEN + minutes*MIN
    now, event, received, bar_received = [boundary + timedelta(microseconds=us)
                                          for us in (scan_us, event_us, q_receipt_us, h_receipt_us)]
    snaps = broker_snapshots(now, event, received, bar_received)
    selected, prices, attempts, original_quote = paper_read(
        now, snaps, errors={name: ["COOLDOWN", "COOLDOWN"] for name in failed})
    assert prices["bars_ready"] and not attempts[0]["reasons"]
    assert selected.schwab_quote.snapshot is snaps["quote"]
    assert prices["bars"].snapshot is snaps["history"]
    assert bool(original_quote.error) == ("quote" in failed)
    cash, = summary("evaluated", attempts=attempts)["cash"]
    assert cash["quote_state"] == cash["candle_state"] == "READY"
    assert cash["quote_received_at"] == received.isoformat()
    assert cash["bar_received_at"] == bar_received.isoformat()
    assert cash["quote"] == event.isoformat()
    assert set(cash["cooldown_cache_used"]) == set(failed)


@pytest.mark.parametrize("problem", ["expired", "behind-close", "old-minute", "late-receipt", "clock-skew", "delayed",
                                     "wrong-asset", "wrong-symbol", "reference", "preview", "denied-history",
                                     "denied-then-cooldown", "delayed-then-cooldown", "ungranted", "indeterminate"])
def test_cooldown_never_revives_unverified_cash(problem):
    now = OPEN + 26*MIN + timedelta(seconds=17)
    event = now - timedelta(seconds={"expired": 31, "behind-close": 18}.get(problem, 12))
    received = now - timedelta(seconds=10)
    snaps = broker_snapshots(now, event, received)
    errors = {"quote": ["COOLDOWN"]}
    q, h = snaps["quote"], snaps["history"]
    if problem == "old-minute":
        snaps["history"] = replace(h, data={"candles": h.data["candles"][:-1]})
    if problem == "late-receipt":
        snaps["quote"] = replace(q, received_at=now+timedelta(seconds=1))
    if problem == "clock-skew":
        snaps["quote"] = replace(q, received_at=event-timedelta(milliseconds=1))
    if problem in ("delayed", "indeterminate", "wrong-asset", "wrong-symbol"):
        delta = {"delayed": {"realtime": False}, "indeterminate": {"realtime": None},
                 "wrong-asset": {"asset_type": "OPTION"}, "wrong-symbol": {"provider_symbol": "SPY"}}[problem]
        snaps["quote"] = replace(q, data={**q.data, **delta})
    if problem in ("reference", "preview"):
        delta = {"source": "Webull"} if problem == "reference" else {"synthetic": True}
        snaps["history"] = replace(h, meta={**h.meta, **delta})
    if problem == "denied-history":
        errors["history"] = ["ACCESS DENIED"]
    if problem in ("denied-then-cooldown", "delayed-then-cooldown"):
        errors["quote"] = ["ACCESS DENIED" if problem.startswith("denied") else "DELAYED", "COOLDOWN"]
    _, prices, attempts, _ = paper_read(now, snaps, errors=errors, enabled=problem!="ungranted")
    assert not prices["bars_ready"] and attempts[0]["reasons"]
    assert not attempts[0].get("cooldown_cache_used")

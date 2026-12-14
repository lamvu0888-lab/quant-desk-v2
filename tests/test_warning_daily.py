"""No vendor access. Each fixture is an isolated sequence of normalized daily bars."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import json

import pytest

from market_session import rth_bounds
from tradytics_feed import Feed, Snapshot
from warning_daily import NO_DATE, _sessions, _side, outlook


def fixture(n=240, day=date(2026, 11, 25), *, now=None):
    days, _, _ = _sessions(day)
    rows = [dict(time_utc=f"{d}T06:00:00+00:00", open=100, low=99, high=101, close=100, closed=True)
            for d in days[-n:]]
    received = rth_bounds(day)[1]
    feed = Feed(Snapshot(dict(candles=rows), dict(source="Schwab", symbol="SPX"), received))
    ctx = SimpleNamespace(now=now or received + timedelta(minutes=1), ticker="SPX",
                          preview=False, paused=False, schwab_store=object(),
                          history=Mock(return_value=(rows, feed)))
    return ctx, rows, feed


def test_outlook_holiday_and_intraday_no_lookahead():
    opened, closed = rth_bounds("2026-11-27")
    ctx, rows, feed = fixture(now=closed-timedelta(minutes=1))
    baseline = outlook(ctx)
    assert baseline["available"] and baseline["asof"] == "2026-11-25"
    assert baseline["horizon"] == "Nov 27 · Nov 30 · Dec 1, 2026"
    assert "underway" in baseline["reason"]
    assert baseline["matches"] == baseline["trials"] == (len(rows)-21-_sessions(date(2026,11,25))[2])//3
    assert baseline["crash"]["window"] == baseline["rally"]["window"] == NO_DATE
    assert json.loads(json.dumps(baseline, allow_nan=False)) == baseline
    rows.append(dict(rows[-1], time_utc=opened.isoformat(), high=120, low=70, closed=False))
    assert outlook(ctx) == baseline
    ctx.now = closed
    assert not outlook(ctx)["available"]  # still only Wednesday's receipt
    after = outlook(fixture(day=closed.date(), now=closed)[0])
    assert after["asof"] == "2026-11-27" and after["horizon"].startswith("Nov 30")


def test_context_modes_and_no_daily_store_do_not_fetch():
    for flag in ("preview", "paused", "schwab_store"):
        ctx, *_ = fixture()
        setattr(ctx, flag, flag != "schwab_store")
        result = outlook(ctx)
        assert not result["available"] and result["crash"]["window"] == NO_DATE
        ctx.history.assert_not_called()


@pytest.mark.parametrize("fault", ["duplicate", "gap", "ticker", "future", "simulation", "stale", "bad_ohlc"])
def test_reject_ambiguous_or_unverifiable_history(fault):
    ctx, rows, feed = fixture()
    if fault == "duplicate":
        rows.append(rows[-1].copy())
    if fault == "gap":
        del rows[-3]
    if fault == "ticker":
        feed.snapshot.meta["symbol"] = "SPY"
    if fault == "future":
        ctx.now -= timedelta(seconds=10)
        ctx.history.return_value = (rows, Feed(Snapshot(feed.obj, feed.snapshot.meta, ctx.now + timedelta(seconds=1))))
    if fault == "simulation":
        feed.snapshot.meta["sandbox"] = True
    if fault == "stale":
        rows[-3]["stale"] = True
    if fault == "bad_ohlc":
        rows[-2]["high"] = 98
    result = outlook(ctx)
    assert not result["available"] and result["rally"]["window"] == NO_DATE


def test_nonoverlapping_first_touches_and_direction():
    ctx, rows, _ = fixture()
    phase = _sessions(date(2026, 11, 25))[2]
    # One block with both touches. Repeated lows only count at first passage.
    rows[-3-phase]["low"] = 98
    rows[-2-phase].update(low=96, high=102)
    rows[-1-phase].update(low=96, high=105)
    report = outlook(ctx)
    assert report["crash"]["baseline_hits"] == report["rally"]["baseline_hits"] == 1
    assert report["crash"]["window"] == NO_DATE
    # Published results must not mutate the cache.
    report["crash"]["counts"][0] = 500
    assert outlook(ctx)["crash"]["counts"][0] != 500


def test_window_requires_sample_and_lift_and_is_conditional_on_first_hits():
    future = (date(2026, 12, 31), date(2027, 1, 4), date(2027, 1, 5))
    matches = [1]*9 + [2]*7 + [3] + [0]*3
    study = _side(matches + [0]*50, matches, future)
    assert study["window"] == "Dec 31, 2026 · Jan 4, 2027"
    assert study["counts"] == [9, 7, 1] and study["hits"] == 17
    assert _side(matches + [0]*50, matches[:-1], future)["window"] == NO_DATE
    assert _side(matches * 3, matches, future)["window"] == NO_DATE

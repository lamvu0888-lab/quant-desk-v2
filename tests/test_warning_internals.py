from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from market_session import rth_bounds
from tradytics_feed import Feed, Snapshot
from warning_internals import internals

DAY = date(2026, 12, 10)
OPEN, CLOSE = rth_bounds(DAY)
NOW = OPEN + timedelta(minutes=41)


def desk(**kwargs):
    options = dict(session=DAY, now=NOW, ticker="SPY", preview=False, paused=False)
    ctx = SimpleNamespace(**{**options, **kwargs})
    ctx.calls = []
    data = {
        "indices": [dict(symbol=s, change_pct=(-1 if s=="SPX" else 1), price=20, time=NOW.isoformat())
                    for s in ("VIX","SPX","NDX","RUT","DJI")],
        "breadth": dict(up=20, down=80, total=100),
        "dark_flow": [dict(time=(NOW-timedelta(minutes=6)).isoformat(), dark_prints=2, dark_notional_usd=4e6,
                           net_notional_usd=-2e6, date=str(DAY))],
    }
    ctx.feeds = {k:Feed(Snapshot(v,dict(as_of=NOW.isoformat()),NOW)) for k,v in data.items()}
    def get(key):
        ctx.calls.append(key)
        return ctx.feeds[key]
    ctx.get = get
    ctx.dark_flow = lambda: get("dark_flow")
    return ctx


@pytest.mark.parametrize("options", [dict(preview=True), dict(paused=True), dict(now=CLOSE),
                                     dict(now=OPEN-timedelta(seconds=1)), dict(now=OPEN+timedelta(minutes=29))])
def test_no_requests(options):
    ctx = desk(**options)
    assert all(r["value"] is None and r["detail"] for r in internals(ctx))
    assert not ctx.calls


def test_values_and_index_exclusion():
    ctx = desk()
    assert [r["value"] for r in internals(ctx)] == [0.,.5,-.6,-.5]
    assert ctx.calls == ["indices","breadth","dark_flow"]
    ctx = desk(ticker="SPX")
    assert internals(ctx)[-1]["value"] is None
    assert "dark_flow" not in ctx.calls


@pytest.mark.parametrize("meta", [dict(stale=True), dict(synthetic=True), dict(date="2026-12-09"),
                                  dict(delayed=True),dict(as_of=(NOW+timedelta(seconds=1)).isoformat()),
                                  dict(as_of=(NOW-timedelta(minutes=8)).isoformat()), dict(symbol="QQQ")])
def test_unverified_metadata(meta):
    ctx = desk()
    for feed in ctx.feeds.values():
        feed.snapshot.meta.update(meta)
    assert all(r["value"] is None for r in internals(ctx))


def test_failures_independent():
    ctx = desk()
    ctx.feeds["indices"].rows[0]["time"] = (NOW-timedelta(minutes=3)).isoformat()
    ctx.feeds["breadth"].snapshot.meta.clear()
    ctx.feeds["dark_flow"].rows[0]["time"] = (NOW-timedelta(minutes=1)).isoformat()
    assert [r["value"] for r in internals(ctx)] == [None,.5,None,None]
    ctx.get = lambda key: 1/0
    assert all(r["value"] is None for r in internals(ctx))

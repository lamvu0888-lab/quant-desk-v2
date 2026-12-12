"""A dealer run must be available by the paper decision, including local receipt."""
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from dealer_heatmap import read_column
from decision_flow import usable_exposure
from market_session import rth_bounds
from terminal_views import chart_exposure
from tradytics_feed import Feed, Snapshot

DAY = date(2026, 12, 11)
OPEN, CLOSE = rth_bounds(DAY)
NOW = OPEN + timedelta(minutes=30)
SEC = timedelta(seconds=1)
UNIT = "usd_per_1pct_move"


def sample(*, now=NOW, session=DAY, observed=None, receipt=NOW, data=None, meta=None):
    ctx = SimpleNamespace(ticker="SPX", now=now, session=session, paused=False, expiry=str(session))
    obj = dict(symbol="SPX", greek="gamma", by="strike", unit=UNIT, date=str(session),
               expiry=str(session), time=(observed or now - 40 * SEC).isoformat(),
               total=0, spot=7080, rows=[dict(strike=7080, net=0)])
    return ctx, Feed(Snapshot({**obj, **(data or {})}, meta or {}, receipt))


def check_both(ctx, feed, usable):
    assert bool(usable_exposure(ctx, "gamma", feed)) is usable
    column = read_column(ctx, "gamma", ctx.expiry, feed)
    assert bool(column.values) is usable and bool(column.issue) is not usable
    assert bool(chart_exposure(ctx, {"gamma_feed": feed, "gamma": feed.obj})) is usable


@pytest.mark.parametrize("layer", ["data", "meta"])
@pytest.mark.parametrize("fault", [
    {"stale": True}, {"delayed": True}, {"delay_minutes": 15}, {"delay_minutes": "unknown"},
    {"unit": "shares"}, {"greek": "delta"}, {"by": "expiry"}, {"symbol": "SPY"},
    {"expiry": "2026-12-18"}, {"date": "2026-12-10"}, {"as_of": (NOW + SEC).isoformat()},
])
def test_invalid_run_is_unavailable_to_strategy_and_chart(layer, fault):
    check_both(*sample(**{layer: fault}), False)


@pytest.mark.parametrize("receipt", [NOW + SEC, NOW - 41 * SEC, None, NOW.replace(tzinfo=None)])
def test_receipt_must_follow_model_run_and_precede_decision(receipt):
    check_both(*sample(receipt=receipt), False)


def test_future_receipt_becomes_available_on_next_decision():
    ctx, feed = sample(receipt=NOW + SEC)
    check_both(ctx, feed, False)
    ctx.now += SEC
    check_both(ctx, feed, True)


def test_recent_response_cannot_refresh_an_old_or_missing_model_run():
    for observed in (NOW - 421 * SEC, NOW + SEC, OPEN - SEC):
        check_both(*sample(observed=observed, meta={"as_of": NOW.isoformat()}), False)
    check_both(*sample(data={"time": None}, meta={"as_of": NOW.isoformat()}), False)
    check_both(*sample(now=OPEN + SEC, observed=OPEN - SEC, receipt=OPEN), False)
    check_both(*sample(observed=NOW - 420 * SEC, meta={"as_of": NOW.isoformat()}), True)


@pytest.mark.parametrize("spot_at", [NOW - 39 * SEC, NOW - 421 * SEC, "bad-time"])
def test_spot_must_be_known_by_model_run_and_in_window(spot_at):
    check_both(*sample(data={"spot_at": str(spot_at)}), False)


@pytest.mark.parametrize("rows", [
    [{"strike": 7080, "net": 5, "symbol": "QQQ"}],
    [{"strike": 7080, "net": 5, "expiry": "2026-12-18"}],
    [{"strike": 7080, "net": 5}, {"strike": 7080, "net": 4}],
])
def test_invalid_strike_identity_rejects_entire_observation(rows):
    check_both(*sample(data={"rows": rows}), False)


def test_archive_may_display_the_last_session_but_cannot_leak_newer_receipts():
    ctx, feed = sample(now=CLOSE + timedelta(hours=1), observed=CLOSE, receipt=CLOSE + SEC)
    assert not usable_exposure(ctx, "gamma", feed)
    assert read_column(ctx, "gamma", ctx.expiry, feed).values == {7080: 0}
    assert chart_exposure(ctx, {"gamma_feed": feed, "gamma": feed.obj})
    later = Feed(replace(feed.snapshot, received_at=ctx.now + SEC))
    check_both(ctx, later, False)


def test_fresh_wrong_session_on_session_boundary_never_qualifies():
    ctx, feed = sample(now=OPEN + SEC, observed=OPEN, receipt=OPEN)
    check_both(ctx, feed, True)
    ctx.session = date(2026, 12, 10)
    check_both(ctx, feed, False)


def test_short_session_close_is_a_display_boundary():
    day = date(2026, 11, 27)
    _, closed = rth_bounds(day)
    ctx, feed = sample(now=closed - SEC, session=day, receipt=closed - SEC)
    check_both(ctx, feed, True)
    ctx.now = closed
    assert not usable_exposure(ctx, "gamma", feed)
    assert read_column(ctx, "gamma", ctx.expiry, feed).values == {7080: 0}


def test_multi_expiry_chart_differs_from_one_expiry_and_one_strike():
    from dealer_integrity import validate_exposure
    ctx, feed = sample(data={"expiry": None, "by": "expiry",
                             "rows": [{"expiry": "2026-12-18", "net": 2}, {"expiry": str(DAY), "net": -2}]})
    assert validate_exposure(ctx, "gamma", None, feed, by="expiry")[0]
    assert not validate_exposure(ctx, "gamma", ctx.expiry, feed, by="expiry")[0]
    assert not usable_exposure(ctx, "gamma", feed)


def test_dashboard_badge_does_not_claim_recent_when_response_is_unusable():
    from terminal_data import status
    for kwargs in ({"receipt": NOW + SEC}, {"data": {"stale": True}}, {"meta": {"delayed": True}}):
        ctx, feed = sample(**kwargs)
        assert status("exposure", feed, ctx.now, ctx.ticker)[0] != "RECENT"


def test_strategy_and_paper_health_preserve_diagnostic_clocks_without_using_future_gamma():
    from decision_flow import build_decision
    from paper_scan_health import summary
    from terminal_demo import DEMO_AT, DemoStore
    from terminal_views import Desk, read_workspace
    ctx = Desk("SPX", DEMO_AT, DemoStore("SPX"), True, False, 0, True)
    read = read_workspace(ctx)
    later = DEMO_AT + SEC
    snap = read["gamma_feed"].snapshot
    read["gamma_feed"] = Feed(replace(snap, received_at=later))
    plan, _ = build_decision(ctx, read, defer_contract=True)
    assert plan["gamma_at"] is None and plan["gex"] is None
    health = summary("evaluated", evaluated=True, plan=plan, now=DEMO_AT)
    assert health["dealer"] == {"state": "Invalid model or receipt time", "age_seconds": None,
                                 "model_at": snap.data["time"], "received_at": later.isoformat()}
    plan["feed_timing"]["dealer_state"] = "unverified private error"
    assert "dealer" not in summary("evaluated", evaluated=True, plan=plan, now=DEMO_AT)


def test_archived_kli_sign_requires_a_usable_receipt_and_rejects_wrong_units():
    from kli_reference import closed_context
    from tests.test_kli_reference import workspace
    ctx, read = workspace()
    snap = read["gamma_feed"].snapshot
    for bad in (replace(snap, received_at=None), replace(snap, data={**snap.data, "unit": "shares"}),
                replace(snap, meta={"stale": True})):
        read["gamma_feed"] = Feed(bad)
        assert closed_context(ctx, read)["gamma_environment"] == "Unavailable"

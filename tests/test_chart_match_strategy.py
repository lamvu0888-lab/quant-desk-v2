"""The chart strategy observes paired underlying moves, separately from trade execution."""
import pytest

from chart_match_strategy import assess
from tests.test_chart_match import DAY, EARLY, bars


DAYS = ("2026-11-23", "2026-11-24", "2026-11-25")


def outcome(day, five, fifteen):
    path = [0.] * 16
    path[5], path[15] = five, fifteen
    return dict(day=day, forward=path)


def case(side=1, *, day=DAY, minute=60, offset=1.01):
    prefix = bars(day, minute)
    # Edges come from different candles. The latest wick spans both edges.
    for row, high, low in zip(prefix[-4:-1], (101, 100.5, 100.2), (99.8, 99, 99.7)):
        row.update(open=100, high=high, low=low, close=100)
    prefix[-1].update(open=100, high=102, low=98, close=100+side*offset)

    def chart(length, shift):
        current = dict(day=day, minute=minute, path=[0.]*length, features={"regime": side*.6})
        return dict(current=current,
                    matches=[dict(outcome(d, side*.1, side*.2), minute=minute+shift) for d in DAYS],
                    baseline=[outcome(d, 0., 0.) for d in DAYS])

    return prefix, chart(20, 1), chart(10, -3)


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("offset,status", [
    (1.01, "CONFIRMED"), (1., "WATCH"), (0., "WATCH"), (-1., "WAIT"), (-1.01, "WAIT"),
])
def test_close_must_clear_trigger_and_opposite_edge_invalidates(side, offset, status):
    result = assess(DAY, *case(side, offset=offset))
    assert result["status"] == status
    if status == "WAIT":
        assert result["direction"] == 0 and "opposite edge" in result["reason"]
    else:
        assert result["direction"] == side
        assert result["trigger"] == 100+side
        assert result["invalidation"] == 100-side
        assert result["close"] == 100+side*offset


def test_pair_by_day_and_compare_median_of_differences_not_difference_of_medians():
    prefix, one, three = case()
    for chart in (one, three):
        chart["matches"] = [outcome(d, f, .3) for d, f in zip(DAYS, (.1, .2, .8))]
        chart["baseline"] = [outcome(d, f, .1) for d, f in zip(DAYS, (0., .175, .15))]
    one["matches"].reverse()
    three["baseline"].reverse()
    one["matches"].append(outcome("2026-11-20", -5., -5.))
    result = assess(DAY, prefix, one, three)
    assert result["status"] == "CONFIRMED"
    assert result["days"] == list(DAYS) and result["n"] == 3
    checks = {(c["interval"], c["horizon"]): c for c in result["checks"]}
    assert set(checks) == {(1, 5), (1, 15), (3, 5), (3, 15)}
    for interval in (1, 3):
        assert checks[interval, 5]["median"] == pytest.approx(.2)
        assert checks[interval, 5]["difference"] == pytest.approx(.1)
        assert checks[interval, 15]["difference"] == pytest.approx(.2)


@pytest.mark.parametrize("fault", ["missing", "duplicate", "disagree", "short", "nonfinite", "origin"])
def test_incomplete_or_ambiguous_session_loses_its_vote(fault):
    prefix, one, three = case()
    if fault == "missing":
        three["matches"].pop()
    elif fault == "duplicate":
        one["matches"].append(one["matches"][-1])
    elif fault == "disagree":
        three["baseline"][-1]["forward"][5] = -.01
    elif fault == "short":
        one["baseline"][-1]["forward"].pop()
    elif fault == "nonfinite":
        three["matches"][-1]["forward"][15] = float("nan")
    elif fault == "origin":
        one["matches"][-1]["forward"][0] = .1
    result = assess(DAY, prefix, one, three)
    assert result["status"] == "WAIT" and result["n"] == 2
    assert result["days"] == list(DAYS[:2]) and not result["checks"]


def test_revealed_reference_path_and_current_or_later_sessions_never_vote():
    prefix, one, three = case()
    before = assess(DAY, prefix, one, three)
    assert before["status"] == "CONFIRMED"
    for chart in (one, three):
        chart["current"]["forward"] = outcome(DAY, -5., -5.)["forward"]
        for day in (DAY, "2026-12-15"):
            chart["matches"].append(outcome(day, -5., -5.))
            chart["baseline"].append(outcome(day, 0., 0.))
    assert assess(DAY, prefix, one, three) == before


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("interval,horizon", [(1, 5), (1, 15), (3, 5), (3, 15)])
def test_each_window_needs_two_thirds_of_all_days_including_flat_days(side, interval, horizon):
    prefix, one, three = case(side)
    chart = one if interval == 1 else three
    chart["matches"][0]["forward"][horizon] = -side*.1
    assert assess(DAY, prefix, one, three)["status"] == "CONFIRMED"
    for group in (one, three):
        group["matches"].append(outcome("2026-11-20", side*.1, side*.2))
        group["baseline"].append(outcome("2026-11-20", 0., 0.))
    chart["matches"][-1]["forward"][horizon] = 0.
    result = assess(DAY, prefix, one, three)
    assert result["status"] == "WAIT" and "two-thirds" in result["reason"]
    check = next(c for c in result["checks"] if (c["interval"], c["horizon"]) == (interval, horizon))
    assert (check["higher"], check["lower"]) == ((2, 1) if side == 1 else (1, 2))


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("baseline", [.1, .15])
def test_strong_direction_still_needs_positive_advantage_over_same_clock(side, baseline):
    prefix, one, three = case(side)
    for row in three["matches"]:
        row["forward"][5] = side*.3
    for chart in (one, three):
        for row in chart["baseline"]:
            row["forward"][5] = side*baseline
    result = assess(DAY, prefix, one, three)
    assert result["status"] == "WAIT" and "same-time" in result["reason"]


@pytest.mark.parametrize("first,second", [(None, None), (0, 0), (-.6, -.6), (.6, .5)])
def test_require_same_confirming_five_minute_trend(first, second):
    prefix, one, three = case()
    one["current"]["features"]["regime"] = first
    three["current"]["features"]["regime"] = second
    result = assess(DAY, prefix, one, three)
    assert result["status"] == "WAIT" and "5m candles" in result["reason"]


@pytest.mark.parametrize("day,last", [(DAY, 375), (EARLY, 195)])
def test_opening_warmup_and_full_forward_horizon_including_early_close(day, last):
    for minute, status in [(29, "WAIT"), (30, "CONFIRMED"), (last, "CONFIRMED"), (last+1, "WAIT")]:
        assert assess(day, *case(day=day, minute=minute))["status"] == status


@pytest.mark.parametrize("bad", [{"closed": False}, {"forming": True}, {"time_utc": None}, {"high": 70}])
def test_reject_unfinished_gapped_or_invalid_trigger_candles(bad):
    prefix, one, three = case()
    prefix[-1].update(bad)
    assert assess(DAY, prefix, one, three)["status"] == "WAIT"


def test_three_flat_prior_candles_cannot_define_a_range():
    prefix, one, three = case()
    for bar in prefix[-4:-1]:
        bar.update(high=100, low=100)
    result = assess(DAY, prefix, one, three)
    assert result["status"] == "WAIT" and "no measurable range" in result["reason"]


@pytest.mark.parametrize("change", [{"minute": 59}, {"day": EARLY}, {"path": [0.]*20}])
def test_both_charts_must_describe_same_reference(change):
    prefix, one, three = case()
    three["current"].update(change)
    assert assess(DAY, prefix, one, three)["status"] == "WAIT"

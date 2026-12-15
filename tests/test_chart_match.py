import json
from datetime import timedelta
from math import sin

import numpy as np
import pytest

from chart_match import FEATURES, match
from market_session import rth_bounds

DAY = "2026-12-14"
PRIOR = "2026-12-11"
EARLY = "2026-11-27"


def bars(day, n=None, *, slope=.01, wave=.5, scale=1.):
    start, end = rth_bounds(day)
    count = (end-start)//timedelta(minutes=1) if n is None else n
    rows = []
    for i in range(count):
        value = (100 + i*slope + wave*sin(i*.4))*scale
        rows.append(dict(time_utc=(start + timedelta(minutes=i)).isoformat(), closed=True,
                         open=value, high=value+.02, low=value-.02, close=value))
    return rows


@pytest.mark.parametrize("symbol", ("SPX", "SPY", "QQQ"))
@pytest.mark.parametrize("interval", (1, 3))
def test_one_prior_day_one_vote_and_correct_horizons(symbol, interval):
    earlier = bars(PRIOR, scale=2)
    query = bars(DAY, 62)
    history = {DAY: ("Schwab", bars(DAY)), "2026-12-15": ("Schwab", bars("2026-12-15")),
               PRIOR: ("Webull", earlier)}
    result = match(symbol, DAY, query, history, interval=interval)
    assert result["available"] and result["eligible"] == 1
    json.dumps(result, allow_nan=False)
    hit, = result["matches"]
    control, = result["baseline"]
    assert hit["day"] == control["day"] == PRIOR
    assert hit["source"] == "Webull" and hit["minute"] == 62
    assert hit["corr"] == pytest.approx(1.)
    assert hit["shared"] == ["ema", "regime"]
    assert hit["score"] == pytest.approx(80 + 20*2/7)
    observed = np.array([r["close"] for r in query])
    closes = observed[42:] if interval == 1 else observed[32:60:3]
    expected = (closes-closes.mean())/closes.std()
    np.testing.assert_allclose(result["current"]["path"], expected)
    np.testing.assert_allclose(hit["path"], expected)
    assert len(hit["forward"]) == 16 and hit["forward"][0] == 0
    assert control["forward"] == hit["forward"]
    for i in (5, 15):
        assert hit["forward"][i] == pytest.approx(100*(earlier[61+i]["close"]/earlier[61]["close"]-1))


def test_context_is_optional_bounded_and_exact_minute_only():
    ctx = dict(gamma=-1, flow=.25, profile=0, cvd=-.5, vwap=1)
    today = bars(DAY, 75)
    prior = bars(PRIOR)
    args = ("SPY", DAY, today, {PRIOR: ("Schwab", prior)})
    values = {PRIOR: {75: ctx}}
    result = match(*args, context=ctx, contexts=values)
    hit, = result["matches"]
    assert hit["score"] == pytest.approx(100.)
    assert hit["shared"] == list(FEATURES)
    values[PRIOR][75] = dict(gamma=1, flow=1.1, cvd=True, profile=float("nan"))
    values[PRIOR][76] = ctx
    # A context-rich adjacent minute may win the 1m search on its own.
    assert match(*args, context=ctx, contexts=values)["matches"][0]["minute"] == 76
    # It cannot supply evidence to the 3m-aligned window ending at minute 75.
    hit, = match(*args, context=ctx, contexts=values, interval=3)["matches"]
    assert hit["minute"] == 75 and hit["shared"] == ["gamma", "ema", "regime"]
    assert hit["score"] == pytest.approx(80+20*2/7)


def test_calendar_aware_half_day_and_late_censoring():
    history = {EARLY: ("Schwab", bars(EARLY))}
    data = match("QQQ", DAY, bars(DAY, 195), history)
    assert len(data["baseline"]) == 1
    assert data["matches"][0]["minute"] == 195
    late = match("QQQ", DAY, bars(DAY, 198, wave=0), {EARLY: ("Schwab", bars(EARLY, wave=0))})
    assert late["available"] and late["matches"][0]["minute"] == 195
    assert not late["baseline"]
    outside = match("QQQ", DAY, bars(DAY, 226), history)
    assert not outside["eligible"] and not outside["available"]


def test_broker_vwap_requires_whole_prefix_and_real_share_volume():
    today = bars(DAY, 45, wave=0)
    for i, row in enumerate(today):
        row.update(volume=i+1, vwap=row["close"])
    def check(symbol):
        return match(symbol, DAY, today, {})["current"]["features"]
    assert check("SPY")["vwap"] == check("QQQ")["ema"] == check("QQQ")["regime"] == 1.
    assert check("SPX")["vwap"] is None
    today[5]["vwap"] = today[5]["high"] + 1
    assert check("QQQ")["vwap"] is None
    today[5].pop("vwap")
    assert check("QQQ")["vwap"] is None


def test_candidate_outcome_and_incomplete_candles_never_drive_similarity():
    earlier = bars(PRIOR, wave=0)
    query = bars(DAY, 64, wave=0)
    def run():
        return match("SPX", DAY, query, {PRIOR: ("Schwab", earlier)}, interval=3)
    before = run()
    for row in earlier[64:]:
        row.update(open=50, high=50, low=50, close=50)
    after = run()
    old, new = before["matches"][0], after["matches"][0]
    assert old["forward"][15] > 0 > new["forward"][15]
    assert old["minute"] == new["minute"] == 64
    assert old["score"] == new["score"]
    query[-1].update(open=50, high=50, low=50, close=50)
    current = run()["current"]
    assert current["path"] == before["current"]["path"]
    assert current["features"]["regime"] == before["current"]["features"]["regime"]
    assert current["features"]["ema"] == -1


@pytest.mark.parametrize("change", [
    {"closed": False}, {"forming": True}, {"stale": True}, {"delayed": True}, {"symbol": "QQQ"},
    {"preview": True}, {"source": "Demo"}, {"time_utc": None}, {"low": 999}, {"high": float("inf")},
])
def test_invalid_minutes_exclude_affected_session(change):
    query, prior = bars(DAY, 65), bars(PRIOR)
    query[10].update(change)
    prior[10].update(change)
    assert not match("SPY", DAY, query, {})["current"]
    assert not match("SPY", DAY, bars(DAY, 65), {PRIOR: ("Schwab", prior)})["eligible"]


def test_reject_gaps_duplicates_partial_sessions_and_flat_windows():
    current = bars(DAY, 61)
    assert not match("QQQ", DAY, current[:30]+current[31:], {})["current"]
    assert not match("QQQ", DAY, current+[current[-1]], {})["current"]
    assert not match("QQQ", DAY, current, {PRIOR: ("Schwab", bars(PRIOR, 389))})["eligible"]
    assert "flat" in match("QQQ", DAY, bars(DAY, 70, slope=0, wave=0), {})["reason"]
    assert "30" in match("QQQ", DAY, current[:29], {}, interval=3)["reason"]
    assert "20" in match("QQQ", DAY, current[:19], {})["reason"]
    assert not match("AAPL", DAY, current, {})["current"]
    assert not match("SPY", DAY, current, {}, interval=2)["current"]


def test_negative_correlation_never_qualifies_and_baseline_ignores_rank():
    earlier = bars(PRIOR, slope=-.01, wave=0)
    data = match("SPY", DAY, bars(DAY, 120, wave=0), {PRIOR: ("Webull", earlier)})
    assert data["eligible"] == 1 and len(data["baseline"]) == 1
    assert not data["matches"] and "0.70" in data["reason"]


def test_mixed_provider_or_wrong_source_archive_is_never_spliced():
    sample = bars(DAY, 61)
    sample[0]["source"], sample[-1]["source"] = "Schwab", "Webull"
    assert not match("SPY", DAY, sample, {})["current"]
    prior = bars(PRIOR)
    prior[0]["source"] = "Schwab"
    assert not match("SPY", DAY, bars(DAY, 61), {PRIOR: ("Webull", prior)})["eligible"]

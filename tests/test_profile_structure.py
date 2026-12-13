"""Synthetic OHLC fixtures for the independent profile/structure shadow."""
from datetime import timedelta
import json

import pytest

from market_session import rth_bounds
from profile_structure import evaluate

DAY = "2026-12-11"
OPEN, CLOSE = rth_bounds(DAY)
M = timedelta(minutes=1)


def bars(values, side=1, start=OPEN):
    result = []
    for i, (o, h, l, c) in enumerate(values):
        if side < 0:
            o, h, l, c = 200-o, 200-l, 200-h, 200-c
        result.append(dict(time_utc=(start+i*M).isoformat(), open=o, high=h, low=l, close=c, symbol="SPY"))
    return result


def profile(val, poc, vah, side=1, nodes=(), lows=()):
    def price(p):
        return p if side == 1 else 200-p
    return dict(val=min(price(val), price(vah)), poc=price(poc), vah=max(price(val), price(vah)),
                nodes=list(map(price, nodes)), low_volume_nodes=list(map(price, lows)))


@pytest.mark.parametrize("side", [1, -1])
def test_value_reversal_requires_second_bar_and_stops_beyond_reclaim(side):
    values = [(100.4, 100.8, 100.05, 100.25)]*10 + [
        (100.25, 100.8, 99.5, 100.5), (100.5, 101.3, 100.2, 101.2)]
    rows = bars(values, side)
    p = profile(100, 105, 110, side)
    assert not evaluate(rows, DAY, OPEN+11*M, prior=p)["signals"]
    result = evaluate(rows, DAY, OPEN+12*M, prior=p, developing=p)
    signal, = result["signals"]
    assert signal["setup"] == "Value area reversal" and signal["side"] == side
    assert signal["matched_profiles"] == ["prior", "developing"]
    assert side*(signal["entry"]-signal["invalidation"]) > 0
    assert side*(signal["invalidation"]-signal["stop"]) > 0
    assert signal["tp1"] == 100+5*side and signal["tp2"] == 100+10*side
    assert result["at"] == (OPEN+12*M).isoformat()
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("side", [1, -1])
def test_retest_and_low_volume_acceleration_are_different_setups(side):
    base = [(99.4, 99.8, 99.1, 99.5)]*10
    retest = bars(base + [(99.5, 101.2, 99.4, 101.1), (100, 101.6, 99.95, 101.5)], side)
    frozen = profile(90, 95, 100, side, nodes=(103,108))
    end = OPEN+12*M
    result = evaluate(retest, DAY, end, developing=dict(frozen, through=end-2*M))
    signal, = result["signals"]
    assert signal["setup"] == "Breakout retest" and signal["side"] == side
    assert signal["profile"] == "developing" and signal["tp1"] == 100+3*side
    assert signal["tp2"] == 100+8*side and signal["level"] == 100
    assert not evaluate(retest, DAY, end, developing=dict(frozen, through=end-M))["signals"]
    assert not evaluate(retest, DAY, end, prior=dict(frozen, through=end))["signals"]
    continuation = evaluate(retest, DAY, end, prior=profile(90, 95, 100, side))["signals"][0]
    assert continuation["target_basis"] == "Risk projection" and continuation["room_r"] == 1.5
    fast = bars(base+[(99.5, 99.8, 99.2, 99.6), (99.6, 101.6, 99.5, 101.4)], side)
    p = profile(95, 98, 105, side, nodes=(103,), lows=(100,))
    signal, = evaluate(fast, DAY, end, prior=p)["signals"]
    assert signal["setup"] == "Low-volume acceleration" and signal["side"] == side
    assert signal["tp1"] == 100+3*side and signal["invalidation"] == 100-.5*side
    assert not evaluate(fast, DAY, end, prior=dict(p, low_volume_nodes=[]))["signals"]


@pytest.mark.parametrize("side", [1, -1])
def test_confirmed_swing_sweep_then_shift(side):
    path = [(100.9, 101, 100.7, 100.9)]*10
    path[4] = (100.9, 101, 100.5, 100.9)
    path.extend([(100.9, 101, 100.3, 100.8), (100.8, 101.5, 100.7, 101.2)])
    rows = bars(path, side)
    p = profile(99, 105, 109, side)
    result = evaluate(rows, DAY, OPEN+12*M, prior=p)
    sweep, = result["events"]
    assert (sweep["kind"], sweep["at"], sweep["side"]) == ("Sweep", (OPEN+11*M).isoformat(), side)
    signal, = result["signals"]
    assert signal["setup"] == "Liquidity sweep reversal" and signal["side"] == side
    assert signal["level"] == sweep["price"] and signal["invalidation"] == sweep["extreme"]
    assert not evaluate(rows[:11], DAY, OPEN+11*M, prior=p)["signals"]
    assert not evaluate(rows, DAY, OPEN+12*M, prior=profile(99,100,109,side))["signals"]


def test_confirmations_do_not_backdate_or_require_profiles():
    data = [(100,101,99,100)]*9
    data[2] = (100,102,99,100)
    data[4] = (100,101,98,100)
    data[5] = (100,104,99,103)
    data[8] = (100,101,96,97)
    rows = bars(data)
    assert not evaluate(rows, DAY, OPEN+5*M)["events"]
    first = evaluate(rows, DAY, OPEN+6*M)["events"]
    assert first == [dict(kind="BOS", price=102, side=1, at=(OPEN+6*M).isoformat(), source="swing")]
    later = evaluate(rows[::-1], DAY, OPEN+9*M)["events"]
    assert later[:1] == first
    assert later[1] == dict(kind="CHoCH", price=98, side=-1, at=(OPEN+9*M).isoformat(), source="swing")
    assert not evaluate(rows[:3]+rows[4:], DAY, OPEN+6*M)["events"]


def test_previous_high_requires_a_complete_prior_cash_session():
    previous, _ = rth_bounds("2026-12-10")
    history = bars([(100, 102, 97, 100)]*390, start=previous)
    current = bars([(100,103,99,101)])
    result = evaluate(history+current, DAY, OPEN+M)
    event, = result["events"]
    assert event["price"] == 102 and event["source"] == "prior session" and event["side"] == -1
    assert not evaluate(history[1:]+current, DAY, OPEN+M)["events"]


def test_lookahead_gaps_receipts_and_closed_session():
    rows = bars([(100.4, 100.8, 100.05, 100.25)]*10 + [
        (100.25, 100.8, 99.5, 100.5), (100.5, 101.3, 100.2, 101.2)])
    end = OPEN+12*M
    p = profile(100, 105, 110)
    live = evaluate(rows, DAY, end, prior=p)
    assert live["signals"]
    assert live == evaluate(rows + bars([(110,150,50,125)], start=end), DAY, end, prior=p)
    assert not evaluate(rows, DAY, end)["signals"]
    for invalid in ({"received_at": end+M}, {"received_at": end-2*M}, {"forming": True},
                    {"closed": False}, {"symbol": "QQQ"}, {"high": float("nan")}):
        assert not evaluate(rows[:-1]+[dict(rows[-1], **invalid)], DAY, end, prior=p)["signals"]
    for gap in (rows[:-1], rows+[rows[-1]], rows[:5]+rows[6:]):
        assert not evaluate(gap, DAY, end, prior=p)["signals"]
    short = "2026-11-27"
    _, early_close = rth_bounds(short)
    bars_at_close = [dict(row, time_utc=early_close-(12-i)*M) for i, row in enumerate(rows)]
    assert evaluate(bars_at_close, short, early_close+M, prior=p)["reason"] == "Regular session closed."
    assert not evaluate(rows, "2026-12-12", CLOSE+M, prior=p)["signals"]


@pytest.mark.parametrize(("ranges", "levels", "regime"), [
    ([2,2,2,2,2], [100,100,100,100,100], "Range"),
    ([2,2,2,2,5], [100,100,100,100,100], "High volatility"),
    ([2,2,2,2,.4,.4], [100]*6, "Compression"),
    ([2]*5, [99.9,100.1,99.9,100.1,99.9], "Chop"),
    ([2]*5, [101,102,103,104,105], "Uptrend"),
    ([2]*5, [99,98,97,96,95], "Downtrend"),
])
def test_regimes_use_only_completed_five_minute_windows(ranges, levels, regime):
    rows = bars([(c, c+w/2, c-w/2, c) for w,c in zip(ranges,levels) for _ in range(5)])
    end = OPEN+len(rows)*M
    rows.extend(bars([(100,150,50,149)]*4, start=end))
    result = evaluate(rows, DAY, end+4*M, prior=profile(95,100,105))
    assert result["regime"] == regime
    if regime == "Chop":
        assert result["signals"] == []


def test_invalid_or_ambiguous_profiles_never_imply_direction():
    end = OPEN+12*M
    base = [(100.4, 100.8, 100.05, 100.25)]*10
    retest = [(100.25, 100.8, 99.5, 100.5), (100.5, 101.3, 100.2, 101.2)]
    p = profile(100, 105, 110)
    for invalid in ({"nodes": "102"}, {"nodes": [None]}, {"poc": 112}, {"val": 110},
                    {"through": None}, {"through": rth_bounds("2026-12-09")[1]}):
        result = evaluate(bars(base+retest), DAY, end, prior=dict(p, **invalid))
        assert result["reason"] == "No usable frozen profile."
    result = evaluate(bars(base+retest), DAY, end, prior=p, developing=profile(100, 101, 110))
    assert result["signals"][0]["matched_profiles"] == ["prior"]
    result = evaluate(bars(base+retest), DAY, end, prior=profile(100, 101, 110))
    assert not result["signals"] and "room" in result["reason"]
    result = evaluate(bars(base+retest), DAY, end, prior=profile(100, 100.3, 100.6))
    assert not result["signals"] and "Sequence unknown" in result["reason"]


def test_reject_against_trend_and_weak_node_crossing():
    # The cash breakout retests well, but the preceding two 5m windows have lower extremes.
    declining = [(102, 103, 101, 102)]*5 + [(99.4, 99.8, 99.1, 99.5)]*5
    retest = bars(declining + [(99.5, 101.2, 99.4, 101.1), (100, 101.6, 99.95, 101.5)])
    result = evaluate(retest, DAY, OPEN+12*M, prior=profile(90, 95, 100))
    assert not result["signals"] and "5m trend" in result["reason"]
    slow = bars([(99.6, 100.1, 99.3, 99.6)]*11 + [(99.8, 100.1, 99.6, 100.05)])
    result = evaluate(slow, DAY, OPEN+12*M, prior=profile(95, 98, 105, lows=(100,)))
    assert not result["signals"] and "lacks an impulse" in result["reason"]

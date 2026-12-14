from copy import deepcopy
from datetime import timedelta
import json

import pytest

from market_session import rth_bounds
from warning_engine import evaluate, replay

DAY = "2026-12-10"
OPEN, CLOSE = rth_bounds(DAY)
M = timedelta(minutes=1)


def bars(steps, start=OPEN):
    result, price = [], 100.
    for i, step in enumerate(steps):
        end = price+step
        result.append(dict(time_utc=(start+i*M).isoformat(), open=price, close=end,
                           high=max(price, end)+.01, low=min(price, end)-.01, volume=100, symbol="SPY"))
        price = end
    return result


@pytest.mark.parametrize("side", [-1, 1])
def test_directional_pressure_and_reversal(side):
    rows = bars([side*.08]*16 + [-side*.15]*8)
    lead, lag = ("crash","rally") if side < 0 else ("rally","crash")
    score = evaluate(rows, DAY, OPEN+16*M)
    assert score[lead] >= 70 and score[lag] == 0
    assert sum(d["weight"] for d in score["drivers"]) == 100
    assert round(sum(d[lead] for d in score["drivers"])) == score[lead]
    assert score["anchor_label"] == "Bar VWAP estimate"
    turn = evaluate(rows, DAY, OPEN+24*M)
    assert turn[lag] >= 70 and turn["reversal"] == 100
    assert turn["pattern"] == ("Failed rally" if side > 0 else "Failed selloff")
    assert turn["expansion"] > score["expansion"]
    json.dumps(turn, allow_nan=False)


def test_historical_causality_and_after_hours():
    rows = bars([.01, -.02, .04, -.03]*7+[1.5]*3)
    before = deepcopy(rows)
    assert not evaluate(rows, DAY, OPEN+15*M-timedelta(seconds=1))["available"]
    history = replay(rows, DAY)
    assert len(history) == len(rows)-14
    for count, score in enumerate(history, start=15):
        end = OPEN+count*M
        assert score == evaluate(rows[:count], DAY, end)
        assert score == evaluate(rows, DAY, end+timedelta(seconds=59))
        assert score["through"] == end.isoformat()
    assert rows == before
    short_day = "2026-11-27"
    start, finish = rth_bounds(short_day)
    flat = bars([0]*210+[10], start)
    for row in flat:
        row.pop("volume")
    score = evaluate(flat, short_day, finish+M)
    assert score == replay(flat, short_day)[-1]
    assert score["price"] == 100 and score["anchor_label"].startswith("Time average")
    assert all(score[k] == 0 for k in ("crash", "rally", "expansion", "reversal"))


@pytest.mark.parametrize("damage", [dict(closed=False), dict(stale=True), dict(delayed=True),
                                    dict(forming=True), dict(symbol="QQQ"), dict(close=float("nan")),
                                    dict(low=102), dict(time_utc=OPEN.replace(tzinfo=None).isoformat()),
                                    dict(received_at="invalid")])
def test_stale_gapped_or_invalid_input(damage):
    rows = bars([.04]*30)
    rows[16].update(damage)
    assert not evaluate(rows, DAY, OPEN+30*M)["available"]
    assert len(replay(rows, DAY)) == 2


def test_duplicate_stale_and_late_receipts():
    rows = bars([.04]*30)
    assert not evaluate(rows, DAY, OPEN+31*M)["available"]
    assert not evaluate(rows+[rows[12]], DAY, OPEN+30*M)["available"]
    rows[14]["received_at"] = (OPEN+17*M).isoformat()
    history = replay(rows, DAY)
    assert history[0]["through"] == (OPEN+17*M).isoformat()
    assert not evaluate(rows, DAY, OPEN+16*M)["available"]
    assert evaluate(rows, DAY, OPEN+17*M) == history[0]

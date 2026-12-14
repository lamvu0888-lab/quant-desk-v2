from datetime import timedelta

import pytest

from market_session import rth_bounds
from warning_backtest import study, timeline


DAY = "2026-12-10"


def sample(steps, session=DAY):
    start, end = rth_bounds(session)
    rows, price = [], 100.
    for i in range((end-start)//timedelta(minutes=1)):
        close = price+(steps[i] if i < len(steps) else 0.)
        rows.append(dict(time_utc=(start+timedelta(minutes=i)).isoformat(), open=price,
                         close=close, high=max(price,close), low=min(price,close)))
        price = close
    return rows


@pytest.mark.parametrize("side", [-1,1])
def test_first_warning_and_barrier_times(side):
    first, other = study(sample([side*.1]*50), DAY)[::(-side)]
    assert first["side"] == ("Rally" if side > 0 else "Crash")
    assert first["alert_et"] == "09:45" and first["event_et"] == "09:50"
    assert first["lead_minutes"] == 5 and first["outcome"] == "Early"
    assert first["hit_30m"] and first["hit_60m"]
    assert first["max_move_pct"] == round(350/(100+side*1.5),3)
    assert other["outcome"] == "Quiet" and other["hit_30m"] is None


def test_late_missed_and_false_alarms():
    early_event = sample([.2]*15)
    late = study(early_event, DAY)[1]
    assert late["outcome"] == "Late" and late["lead_minutes"] == -5
    simultaneous = study(sample([2/15]*15),DAY)[1]
    assert simultaneous["lead_minutes"] == 0 and simultaneous["outcome"] == "Late"
    missed = study(early_event, DAY, threshold=100)[1]
    assert missed["outcome"] == "Missed" and missed["alert_et"] is None
    false = study(sample([-.1]*15), DAY)[0]
    assert false["outcome"] == "False alarm" and false["event_et"] is None
    assert false["max_move_pct"] == 0 and false["hit_60m"] is False


def test_prior_extreme_and_future_windows_only():
    data = sample([.1]*15)
    data[14]["high"] = 106
    crash, rally = study(data, DAY)
    assert crash["event_et"] == "09:46"  # prior high is known at the 09:45 close
    assert rally["alert_et"] == "09:45" and rally["max_move_pct"] == 0.
    data[45]["high"] = 103.5
    rally = study(data, DAY)[1]
    assert rally["hit_30m"] is False and rally["hit_60m"] is True


def test_short_session_and_horizon_censoring():
    day = "2026-11-27"
    data = sample([0]*180 + [-.1]*30, day)
    crash = study(data, day)[0]
    assert crash["alert_et"] and crash["hit_30m"] is None and crash["hit_60m"] is None
    assert timeline(data, day)[-1]["time"] == "13:00"
    assert study(data[:-1], day) == [] and study(data+[data[0]], day) == []


def test_partial_timeline_stays_causal():
    data = sample([.1]*20+[-.2]*15)
    part = timeline(data[:20], DAY)
    assert part == timeline(data, DAY)[:6]
    assert part[0]["time"] == "09:45" and part[-1]["time"] == "09:50"
    assert set(part[0]) == {"time","price","crash","rally","expansion","reversal","pattern"}
    assert study(data[:20], DAY) == []


@pytest.mark.parametrize("hot, expected", [
    ({0}, None), ({0, 1}, "09:46"), ({0, 2}, "09:47"), ({0, 3}, None), ({0, 3, 5}, "09:50")])
def test_persistence_requires_current_and_one_previous_score(monkeypatch, hot, expected):
    data = sample([.1]*30)
    monkeypatch.setattr("warning_backtest.replay", lambda *_: [
        {"crash": 0, "rally": 70 if i in hot else 69} for i in range(len(data)-14)])
    assert study(data, DAY)[1]["alert_et"] == "09:45"
    assert study(data, DAY, persistent=True)[1]["alert_et"] == expected


@pytest.mark.parametrize("direction", [-1, 1])
def test_relabel_same_replay_without_lookahead_or_changing_default(monkeypatch, direction):
    import warning_backtest
    from unittest.mock import Mock
    bars = sample([direction*.1]*20)
    base = study(bars, DAY)
    run = Mock(wraps=warning_backtest.replay)
    monkeypatch.setattr(warning_backtest, "replay", run)
    compared = study(bars, DAY, compare_moves=True)
    assert run.call_count == 1
    assert compared[:2] == [dict(r, move_pct=2.) for r in base]
    by_size = {r["move_pct"]:r for r in compared if r["side"] == ("Crash" if direction < 0 else "Rally")}
    assert {r["alert_et"] for r in by_size.values()} == {"09:45"}
    assert by_size[1.5]["event_et"] == "09:45" and by_size[1.5]["outcome"] == "Late"
    assert by_size[1.75]["event_et"] == "09:48" and by_size[1.75]["lead_minutes"] == 3
    assert by_size[2.]["event_et"] == "09:50" and by_size[2.]["lead_minutes"] == 5
    assert study(bars[:-1], DAY, compare_moves=True) == []


def test_comparison_uses_prior_extreme_and_does_not_round_near_misses():
    # A high formed during the 09:45 candle is eligible only from the next minute.
    rows = sample([0]*15)
    rows[14]["high"] = 101.76
    result = study(rows, DAY, compare_moves=True)
    assert [r["event_et"] for r in result if r["side"] == "Crash"] == [None,None,"09:46"]
    near = study(sample([0]*15 + [-1.995]), DAY, compare_moves=True)
    assert [r["event_et"] for r in near if r["side"] == "Crash"] == [None,"09:46","09:46"]

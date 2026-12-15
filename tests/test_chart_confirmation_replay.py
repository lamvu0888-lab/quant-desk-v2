"""The offline trigger study cannot place trades or use a later close to select signals."""
from datetime import timedelta

import pytest

from research import chart_confirmation_replay as replay
from chart_match_strategy import assess
from market_session import rth_bounds
from tests.test_chart_match import bars, DAY
from tests.test_chart_match_strategy import case


@pytest.mark.parametrize("side", [1, -1])
def test_price_rules_use_completed_closes_and_preserve_worker_threshold(side):
    prefix, a, b = case(side, offset=.8)
    for row, width in zip(prefix[-4:-1], (1, .9, .5)):
        row.update(high=100+width, low=100-width)
    result = assess(DAY, prefix, a, b)
    assert result["status"] == "WATCH"
    assert replay.confirmations(prefix, result) == ["range_1m", "close_momentum"]
    prefix[-1]["close"] = 100+side
    at_edge = assess(DAY, prefix, a, b)
    assert replay.confirmations(prefix, at_edge) == ["range_2m", "range_1m", "close_momentum"]
    prefix[-1]["close"] = 100+side*1.01
    assert replay.confirmations(prefix, assess(DAY, prefix, a, b)) == list(replay.RULES)
    assert replay.confirmations(prefix, result) is None  # archive close differs from worker


def test_labels_start_at_next_close_and_never_affect_signal():
    prefix, a, b = case(offset=1.1)
    signal = assess(DAY, prefix, a, b)
    rows = prefix + bars(DAY)[60:76]
    rows[60]["close"], rows[65]["close"], rows[75]["close"] = 100, 101, 98
    first = replay._observation("SPY", DAY, "Schwab", rows, 60, signal)
    assert first["move_5m_pct"] == pytest.approx(1)
    assert first["move_15m_pct"] == pytest.approx(-2)
    rows[75]["close"] = 110
    after = replay._observation("SPY", DAY, "Schwab", rows, 60, signal)
    assert after["rules"] == first["rules"] and after["move_15m_pct"] == pytest.approx(10)
    assert replay._observation("SPY", DAY, "Schwab", rows[:-1], 60, signal) is None


def test_duplicate_price_windows_count_once_per_rule_per_symbol():
    def row(symbol, minute, rules, move):
        return dict(day=DAY, symbol=symbol, minute=minute, rules=rules,
                    move_5m_pct=move, move_15m_pct=move)
    results = replay.summarize([row("QQQ", 41, replay.RULES, 1),
                                row("QQQ", 40, ["close_momentum"], -1),
                                row("SPX", 41, replay.RULES, 1),
                                row("QQQ", 55, replay.RULES, -1)])["comparison"]
    assert results["range_3m"]["windows"] == 2
    assert results["close_momentum"]["signals"] == 4
    assert results["close_momentum"]["windows"] == 3
    assert results["close_momentum"]["favorable_15m"] == 1


def test_walk_only_uses_history_received_before_open_and_no_future_suffix(monkeypatch):
    opened = rth_bounds(DAY)[0]
    sessions = {d: ("Schwab", bars(d), opened-timedelta(days=1))
                for d in ("2026-12-07", "2026-12-08", "2026-12-09")}
    sessions["2026-12-10"] = ("Schwab", bars("2026-12-10"), opened+timedelta(minutes=1))
    sessions[DAY] = ("Schwab", bars(DAY, 46), opened+timedelta(days=1))
    calls = []

    def match(symbol, day, prefix, history, *, interval):
        assert day == DAY
        assert list(history) == ["2026-12-07", "2026-12-08", "2026-12-09"]
        assert len(prefix) == 30
        calls.append(interval)
        return {}

    monkeypatch.setattr(replay, "match", match)
    assert replay._walk("SPY", sessions) == ({DAY: 3}, [])
    assert calls == [1, 3]


def test_worker_scan_requires_same_provider_and_minute():
    start, end = rth_bounds(DAY)
    prefix, a, b = case()
    study = dict(assess(DAY, prefix, a, b), day=DAY, minute=60)
    stamp = end.isoformat()
    archive = dict(symbol="SPY", scope=DAY, kind="paper_cash_history", origin=stamp,
                   payload=dict(symbol="SPY", session=DAY, bars=prefix+bars(DAY)[60:],
                                source="Webull", complete=True, label_only=True, received_at=stamp))

    def scan(source, minute):
        return dict(symbol="SPY", scope=DAY, kind="paper_scan_event",
                    origin=(start+timedelta(minutes=minute)).isoformat(),
                    payload=dict(source=source, chart_match_review=study))

    result = replay.replay([archive, scan("Schwab", 60), scan("Webull", 61), scan("Webull", 60)])
    assert result["omissions"] == {"unmatched_scans": 2}
    assert len(result["recorded"]["observations"]) == 1
    with pytest.raises(ValueError, match="Duplicate"):
        replay.replay([archive, archive])

"""Audit timing only: no broker clock, production journal or decision changes."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from paper_rank_audit import RankAttempt


@pytest.mark.parametrize("wait_ms,elapsed_ms", [(21235.121, 63.633), (0, 0), (500, 75)])
def test_pre_rank_wait_is_visible_separately(monkeypatch, wait_ms, elapsed_ms):
    at = datetime(2026, 12, 18, 16, 31, 15, 827043, tzinfo=timezone.utc)
    ctx = SimpleNamespace(now=at, ticker="QQQ", option_max_age=30, paused=False, monitor_features=())
    attempt = RankAttempt({"status": "ENTER LONG", "direction": 1}, None, ctx)
    ticks = iter([100., 100. + elapsed_ms / 1000])
    monkeypatch.setattr("paper_rank_audit.perf_counter", lambda: next(ticks))
    attempt.start(at + timedelta(milliseconds=wait_ms))
    rank = {"status": "unavailable", "reason": "No usable broker option chain for the listed expirations."}
    before = dict(rank)
    attempt.finish(rank)
    assert attempt.result["pre_rank_wait_ms"] == wait_ms
    assert attempt.result["elapsed_ms"] == elapsed_ms
    assert attempt.result["decision_to_finish_ms"] == round(wait_ms + elapsed_ms, 3)
    assert attempt.result["status"] == "unavailable"
    assert attempt.result["gate"] == before["reason"]
    assert attempt.result["selected_contract"] is None
    assert rank == before


def test_backwards_wall_clock_is_not_a_negative_latency(monkeypatch):
    at = datetime(2026, 12, 18, 16, 31, tzinfo=timezone.utc)
    ctx = SimpleNamespace(now=at, ticker="QQQ", option_max_age=30, paused=False, monitor_features=())
    attempt = RankAttempt({"status": "ENTER LONG", "direction": 1}, None, ctx)
    ticks = iter([100., 100.01])
    monkeypatch.setattr("paper_rank_audit.perf_counter", lambda: next(ticks))
    attempt.start(at - timedelta(seconds=1))
    attempt.finish({"status": "unavailable", "reason": "Stale quote"})
    assert attempt.result["pre_rank_wait_ms"] is None
    assert attempt.result["decision_to_finish_ms"] is None
    assert attempt.result["elapsed_ms"] == 10.
    assert attempt.result["gate"] == "Stale quote"

"""A plan, a worker setting and a paper execution are separate facts."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from gemini_advisor import AdvisorQueue
from paper_dashboard import _regular_scan_due
from paper_scan_health import save, summary, worker_permissions, worker_status
from research_journal import Journal


OPEN = datetime(2026, 12, 15, 14, 30, tzinfo=timezone.utc)


def test_scan_clock_does_not_accumulate_poll_delay():
    # Artificial 5.25 s polling interval includes a quarter-second ledger pass.
    now = OPEN
    previous = None
    starts = []
    while now < OPEN + timedelta(minutes=390):
        if _regular_scan_due(now, previous):
            previous = now
            starts.append(now)
        now += timedelta(seconds=5.25)
    assert len(starts) == 390
    assert all(12 <= start.second <= 17 for start in starts)
    assert len({start.replace(second=0, microsecond=0) for start in starts}) == 390


def test_delayed_pass_cannot_burst_or_replay_a_prior_bar():
    last = OPEN + timedelta(seconds=56)
    assert not _regular_scan_due(OPEN + timedelta(seconds=72), last)
    assert not _regular_scan_due(OPEN + timedelta(seconds=30), last)
    due = OPEN + timedelta(seconds=86)
    assert _regular_scan_due(due, last)
    assert not _regular_scan_due(due + timedelta(seconds=31), due)
    assert _regular_scan_due(due + timedelta(minutes=5), due)


def heartbeat(**changes):
    return {"authenticated": True, "status": "ready", "checked_at": OPEN.isoformat(),
            "valid_until": (OPEN + timedelta(seconds=90)).isoformat(),
            "grants": {"monitor": ["SPX", "QQQ"], "paper": ["SPX", "QQQ"], "ai": ["SPX"]},
            "abc_scheduler": True, "abc_comparison_entries": True,
            "abc_comparison_symbols": ["SPX"], **changes}


@pytest.mark.parametrize("changes,expected", [
    ({}, "enabled"), ({"abc_scheduler": False}, "disabled"),
    ({"abc_comparison_entries": False}, "disabled"),
    ({"authenticated": False}, "unverified"), ({"abc_comparison_entries": "true"}, "unverified"),
    ({"abc_comparison_symbols": []}, "not authorized"), ({"abc_comparison_symbols": "SPX"}, "unverified"),
    ({"grants": {"paper": ["SPX"], "monitor": [], "ai": ["SPX"]}}, "not authorized"),
])
def test_only_fresh_explicit_runtime_evidence_can_show_enabled(changes, expected):
    row = heartbeat(**changes)
    assert worker_permissions(row, "SPX", OPEN)["abc_paper_entries"] == expected
    for delta in (-1, 91):
        assert worker_permissions(row, "SPX", OPEN + timedelta(seconds=delta))["abc_paper_entries"] == "unverified"


def test_paper_entries_visible_independently_of_publication_and_old_scan(tmp_path):
    journal = Journal(tmp_path / "plan.sqlite", dsn="")
    AdvisorQueue(journal).start()
    journal.insert("paper:watchlist:health", "DESK", "paper_watchlist_health", "watchlist", OPEN, heartbeat())
    save(journal, [("SPX", OPEN, dict(summary("evaluated"), abc_comparison_status="waiting")),
                   ("QQQ", OPEN, dict(summary("evaluated"), abc_comparison_status="unexpected-private-text"))])
    status = worker_status(journal, "SPX", OPEN)
    assert status["abc_comparison_status"] == "waiting"
    assert status["permissions"]["abc_paper_entries"] == "enabled"
    assert status["abc"]["state"] == "no job observed"
    other = worker_status(journal, "QQQ", OPEN)
    assert other["abc_comparison_status"] is None
    assert other["permissions"]["abc_paper_entries"] == "not authorized"
    app = AppTest.from_string(
        "import streamlit as st\nfrom gemini_views import scenario_panel\n"
        "scenario_panel(st.session_state.ctx, live=True)")
    ctx = SimpleNamespace(ticker="SPX", session=OPEN.date(), preview=False, now=OPEN, journal=journal)
    app.session_state["ctx"] = ctx
    app.run()
    assert not app.exception and any("A/B/C paper entries enabled" in c.value for c in app.caption)
    ctx.now += timedelta(seconds=91)
    app.session_state["ctx"] = ctx
    app.run()
    assert not app.exception and any("A/B/C paper entries unverified" in c.value for c in app.caption)

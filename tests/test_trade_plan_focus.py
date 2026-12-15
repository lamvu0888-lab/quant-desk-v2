from datetime import datetime, timedelta, timezone

from trade_plan_focus import ABC, KLI, MOVEMENT, ORIGINAL, choose_focus, recent_abc_candidate


LONG = dict(status="ENTER LONG", direction=1, trigger=101, stop=100, tp1=103)
SHORT = dict(status="ENTER SHORT", direction=-1, trigger=99, stop=100, tp1=97)
WAIT = dict(status="WAIT", missing=["Missing current price confirmation."])
AT = datetime(2026, 12, 3, 14, 43, 15, tzinfo=timezone.utc)


def test_selects_one_confirmed_focus_by_scenario_without_comparing_raw_scores():
    assert choose_focus(LONG, WAIT)["strategy"] == ORIGINAL
    assert choose_focus(LONG, WAIT, movement_side=1)["strategy"] == MOVEMENT
    assert choose_focus(LONG, {**LONG, "score": 1}, movement_side=1)["strategy"] == KLI
    assert choose_focus(WAIT, WAIT, abc=SHORT)["strategy"] == ABC
    assert choose_focus(WAIT, WAIT, movement_side=1)["status"] == "WAIT"


def test_conflicting_directions_and_missing_geometry_are_not_entry_actions():
    pick = choose_focus(LONG, SHORT)
    assert pick["status"] == "WAIT" and pick["strategy"] is None
    assert "disagree" in pick["reason"]
    assert choose_focus(WAIT, {**LONG, "stop": None})["status"] == "WAIT"
    assert choose_focus(LONG, LONG, available=False)["status"] == "WAIT"


def test_open_position_or_pending_exit_takes_precedence():
    position = dict(track=KLI, remaining=2, exit_qty=0)
    assert choose_focus(LONG, LONG, positions=[position])["status"] == "MANAGE"
    position.update(exit_qty=2, exit_reason="Target reached")
    assert choose_focus(LONG, LONG, positions=[position], available=False)["reason"] == "Target reached"


def test_abc_requires_scoped_recent_entry_record_not_unqualified_or_future():
    plan = {**LONG, "symbol": "SPX", "source": "Webull", "dte": 0,
            "entry_bar": (AT-timedelta(seconds=40)).isoformat(), "quote_at": (AT-timedelta(seconds=10)).isoformat()}
    row = dict(scope="2026-12-03", origin=(AT-timedelta(seconds=5)).isoformat(), payload={"plan": plan})
    args = dict(symbol="SPX", session="2026-12-03", source="Webull", dte=0, now=AT)
    assert recent_abc_candidate([row], **args) == plan
    assert recent_abc_candidate([row], **{**args, "dte": 1}) is None
    assert recent_abc_candidate([row], **{**args, "source": "Schwab"}) is None
    assert recent_abc_candidate([row], **{**args, "now": AT+timedelta(minutes=2)}) is None
    assert recent_abc_candidate([row], **{**args, "now": AT-timedelta(seconds=7)}) is None
    assert recent_abc_candidate([{**row, "payload":{"status":"PAPER CANDIDATE"}}], **args) is None


def test_main_trade_plan_waits_on_failed_position_read_and_recovers(tmp_path, monkeypatch, caplog):
    from streamlit.testing.v1 import AppTest

    import terminal_views
    from contract_plan_view import _log_position_read_failure
    from paper_engine import PaperLedger
    from research_journal import Journal

    journal_path = tmp_path / "trade_plan.sqlite3"
    journal = Journal(journal_path, dsn="")  # Observation tables exist, but paper tables do not.
    decision_calls = []
    _log_position_read_failure.cache_clear()

    def qualified(*_args, **_kwargs):
        decision_calls.append(True)
        return LONG, {}

    monkeypatch.setattr(terminal_views, "read_workspace", lambda _ctx: {})
    monkeypatch.setattr(terminal_views, "dashboard_decision", qualified)
    monkeypatch.setattr("decision_ui.record_browser_transition", lambda *_args: None)
    monkeypatch.setattr("kli_engine.build_kli", lambda *_args: WAIT)
    app = AppTest.from_string("""
from types import SimpleNamespace
import streamlit as st

from research_journal import Journal
from terminal_views import trade_plan
from tests.test_trade_plan_focus import AT

trade_plan(SimpleNamespace(ticker="SPX", price_provider="Schwab", preview=False, now=AT,
                           session=AT.date(), dte=0, journal=Journal(st.session_state["path"], dsn="")))
""")
    app.session_state["path"] = str(journal_path)
    app.run()
    assert not app.exception
    assert "**WAIT** · Paper position status unavailable" in [m.value for m in app.markdown]
    assert any(node.proto.label == "Open Paper Trading ledger" for node in app.get("link_button"))
    assert any(exp.label == "What the Movement Detector missed" for exp in app.expander)
    assert any(exp.label == "Paper worker status" for exp in app.expander)
    assert not decision_calls
    assert "OperationalError; code=SQLITE_ERROR" in caplog.text
    assert "no such table" not in caplog.text

    PaperLedger(journal).start(AT)
    app.run()
    assert not app.exception
    assert f"**ENTER LONG** · {ORIGINAL}" in [m.value for m in app.markdown]
    assert decision_calls == [True]


def test_independent_breakout_cannot_own_or_block_primary_focus():
    from trade_plan_focus import CHART_MATCH, split_positions
    from profile_books import PROFILE_BOOKS
    breakout = dict(track=CHART_MATCH, remaining=1, exit_qty=1)
    profile = dict(track=PROFILE_BOOKS[0], remaining=1)
    original = dict(track="Original", remaining=2)
    assert split_positions([breakout, original, profile]) == ([original], [profile], [breakout])
    assert choose_focus(LONG, WAIT, positions=[breakout])["status"] == "ENTER LONG"
    assert choose_focus(WAIT, WAIT, positions=[breakout, original])["strategy"] == ORIGINAL

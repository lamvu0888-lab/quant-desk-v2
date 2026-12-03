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

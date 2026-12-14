from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock

import pytest

from cash_replay import verified_cash_paths
from market_session import rth_bounds

SESSION = "2026-11-27"
OPEN, CLOSE = rth_bounds(SESSION)
MIN = timedelta(minutes=1)
NOW = CLOSE + 15*MIN


def history(source="Schwab"):
    bars = [dict(time_utc=(OPEN+i*MIN).isoformat(), open=100, high=101, low=99, close=100, closed=True)
            for i in range((CLOSE-OPEN)//MIN)]
    return dict(origin=NOW.isoformat(), scope=SESSION,
                payload=dict(symbol="SPY", session=SESSION, source=source, complete=True, label_only=True,
                             received_at=NOW.isoformat(), bars=bars))


def load(*records, now=NOW):
    return verified_cash_paths(Mock(records=Mock(return_value=records)), "SPY", SESSION, now)


def test_complete_early_close_paths_are_keyed_by_minute_end():
    paths = load(history(), history("Webull"))
    assert set(paths) == {"Webull", "Schwab"}
    assert len(paths["Schwab"]) == 210
    assert min(paths["Webull"]) == OPEN+MIN
    assert max(paths["Schwab"]) == CLOSE
    assert load(history(), now=NOW-MIN) == {}
    assert load(history(), now=OPEN) == {}


@pytest.mark.parametrize("changes", [
    {"label_only": False}, {"complete": False}, {"source": "Tradytics"}, {"symbol":"QQQ"},
    {"session":"2026-11-26"}, {"sandbox":True}, {"received_at":(CLOSE-MIN).isoformat()},
    {"received_at":(NOW+MIN).isoformat()}, {"bars":[]},
])
def test_reject_wrong_archive(changes):
    item = history()
    item["payload"].update(changes)
    assert load(item) == {}


@pytest.mark.parametrize("changes", [
    {"symbol":"QQQ"}, {"source":"Webull"}, {"forming":True}, {"closed":False},
    {"high":98}, {"close":float("nan")}, {"time_utc":OPEN.isoformat()}, {"preview":True},
])
def test_bad_minute_disqualifies_only_its_own_provider(changes):
    item = history()
    item["payload"]["bars"][1].update(changes)
    assert set(load(item, history("Webull"))) == {"Webull"}


def test_conflicting_archives_are_excluded_in_either_order():
    first = history()
    second = deepcopy(first)
    second["payload"]["bars"][5]["open"] = 100.5
    assert load(first, second) == load(second, first) == {}

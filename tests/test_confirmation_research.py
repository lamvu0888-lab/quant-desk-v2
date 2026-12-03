from datetime import timedelta
from confirmation_research import _directions
from tests.test_v3 import OPEN


def test_completed_windows_require_own_clocks_and_receipts():
    rows = {}
    for i, net in enumerate((-1, 2, 3), start=13):
        at = OPEN + timedelta(minutes=i)
        rows[at] = {"origin": at.isoformat(), "payload": {"signal": {
            "features": {"net_value": net}, "freshness": {"netflow": at.isoformat()}}}}
    last = rows[at]["payload"]
    last["context"] = {"flow_confirmation": {"floor": 5, "intervals": [
        {"close": (at-timedelta(minutes=5)).isoformat(), "net": 7}, {"close": at.isoformat(), "net": 10}]}}
    result = _directions(rows, at, at, OPEN)
    assert [result[k] for k in ("one_1m", "two_1m", "three_1m", "one_3m", "one_5m", "two_5m")] == [1,1,0,1,1,1]
    rows[at-timedelta(minutes=1)]["origin"] = (at+timedelta(seconds=1)).isoformat()
    last["context"]["flow_confirmation"]["intervals"][-1]["close"] = OPEN.isoformat()
    result = _directions(rows, at, at, OPEN)
    assert result["one_1m"] == 1 and all(result[k] is None for k in ("two_1m","one_3m","one_5m","two_5m"))


def test_background_permissions_fail_closed_on_missing_or_malformed_lists():
    from instrument_universe import worker_permissions
    from unittest.mock import Mock
    journal = Mock()
    journal.records.return_value = []
    assert all(not members for members in worker_permissions(journal).values())
    journal.records.return_value = [{"payload": {"ai": "SPY", "paper": ["NVDA", "NVDA", "/ES"]}}]
    assert worker_permissions(journal)["ai"] == ()
    assert worker_permissions(journal)["paper"] == ("NVDA",)

"""Frozen flow observations, scoped before native or exact-expiry confirmation."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from flow_diagnostics import flow_health
from terminal_data import scope_timeline
from tradytics_feed import Feed, Snapshot
from v3_provenance import simulated_feed

NOW = datetime(2026, 12, 11, 15, 0, 1, tzinfo=timezone.utc)
CLOSE = NOW.replace(second=0)
CTX = SimpleNamespace(now=NOW, session=NOW.date(), ticker="SPX", paused=False)


def sample(width, premium, *, meta=None, change=None, loading=False):
    rows = [{"time": (CLOSE - timedelta(minutes=width * n)).isoformat(),
             "net_premium_usd": premium} for n in (3, 2, 1)]
    rows[-1].update(change or {})
    return Feed(Snapshot(rows, {"symbol": "SPX", "interval": f"{width}m", **(meta or {})}, NOW),
                loading=loading)


def scoped(width, dte, fault, **kwargs):
    def fetch(name, **params):
        assert name == "timeline"
        return sample(width, 300 if params["dte"] == dte else 100,
                      **(kwargs if params["dte"] == fault else {}))
    return scope_timeline(fetch, NOW, dte, symbol="SPX", interval=f"{width}m")


@pytest.mark.parametrize("dte,fault", [(0, 0), (2, 1), (2, 2)])
@pytest.mark.parametrize("width", [1, 5])
@pytest.mark.parametrize("meta,state", [
    ({"stale": True}, "stale"), ({"realtime": False}, "delayed"), ({"delay_minutes": 15}, "delayed"),
])
def test_adverse_feed_never_confirms_or_survives_expiry_subtraction(dte, fault, width, meta, state):
    feed = scoped(width, dte, fault, meta=meta, loading=True)
    assert feed.loading and feed.error and not feed.rows
    health = flow_health(feed, CTX, width, CLOSE, 1, 100, 2 if width == 5 else 3)
    assert health["status"] == state and health["confirmation"] != "confirmed"


def test_native_stale_flag_never_looks_fresh_directly_and_recovers_on_refresh():
    stale = sample(1, 200, meta={"stale": True})
    assert flow_health(stale, CTX, 1, CLOSE, 1, 100, 3)["status"] == "stale"
    for dte in (0, 2):
        verified = scoped(1, dte, None)
        assert flow_health(verified, CTX, 1, CLOSE, 1, 100, 3)["confirmation"] == "confirmed"


@pytest.mark.parametrize("dte,fault", [(0, 0), (2, 1), (2, 2)])
@pytest.mark.parametrize("extra", [{"meta": {"sandbox": True}}, {"change": {"synthetic": True}}])
def test_simulated_inputs_retain_provenance_and_cannot_look_like_missing_real_flow(dte, fault, extra):
    result = scoped(1, dte, fault, **extra)
    assert simulated_feed(result) and not result.rows
    assert flow_health(result, CTX, 1, CLOSE, 1, 100, 3)["confirmation"] != "confirmed"


@pytest.mark.parametrize("dte,fault", [(0, 0), (2, 1), (2, 2)])
@pytest.mark.parametrize("synthetic", [False, True])
def test_ticker_mismatch_drops_rows_but_retains_provenance_and_pending_refresh(dte, fault, synthetic):
    result = scoped(1, dte, fault, meta={"symbol": "SPY", "synthetic": synthetic}, loading=True)
    assert result.error.status == "CHECK SYMBOL" and not result.rows
    assert simulated_feed(result) is synthetic and result.loading

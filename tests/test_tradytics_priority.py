"""No live network. Verify queue priority and fail-closed provider errors."""
from datetime import datetime, timezone
from threading import Event

import pytest

from tradytics_feed import FeedError, FeedStore, Snapshot, TradyticsClient


class Reply:
    headers = {}

    def __init__(self, code, body):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


def test_completed_bins_survive_history_pressure():
    class SlowHistory:
        configured = True

        def get(self, name, **params):
            if name == "timeline":
                started[params['interval']].set()
            release.wait(4)
            return Snapshot([], {}, datetime.now(timezone.utc))

        def refresh_delay(self, seconds):
            return seconds

    started = {k: Event() for k in ("1m", "5m")}
    release = Event()
    store = FeedStore(SlowHistory())
    try:
        for i in range(12):
            store.get("exposure_history", symbol=str(i))
        for interval, event in started.items():
            feed = store.get("timeline", interval=interval, symbol="SPX", dte=0)
            assert feed.loading and event.wait(1)
        excess = store.get("exposure_history", symbol="overflow")
        assert excess.error.status == "BUSY" and not excess.loading
    finally:
        release.set()
        store.close()


def test_410_blocks_only_affected_route():
    hits = []
    def fetch(url, **kw):
        hits.append(url)
        return Reply(410 if url.endswith("leaders") else 200, {"data": []})
    client = TradyticsClient("fake", transport=fetch)
    for symbol in ["SPY", "QQQ"]:
        with pytest.raises(FeedError) as exc:
            client.get("leaders", symbol=symbol)
        assert exc.value.status == "UNSUPPORTED"
    assert client.get("timeline", symbol="SPX").data == []
    assert len(hits) == 2


@pytest.mark.parametrize("name", ["quotes", "bars", "dark_prints", "chain"])
def test_retired_route_never_requested(name):
    client = TradyticsClient("fake", transport=lambda *a, **kw: pytest.fail("retired call"))
    with pytest.raises(FeedError) as exc:
        client.get(name)
    assert exc.value.status == "UNSUPPORTED"
    cache = FeedStore(client)
    try:
        assert cache.get(name).error.status == "UNSUPPORTED"
    finally:
        cache.close()


def test_conflicting_envelopes_keep_adverse_flags():
    reply = Reply(200, {"data": {}, "meta": {"stale": False, "delay_minutes": 0, "delayed": True},
                        "delay_minutes": 15, "stale": True, "delayed": False, "greek": "gamma"})
    meta = TradyticsClient("fake", transport=lambda *a, **kw: reply).get("exposure").meta
    assert meta["stale"] is True and meta["delayed"] is True and meta["delay_minutes"] == 15
    assert meta["greek"] == "gamma" and meta["http_ms"] >= 0


def test_live_bin_poll_respects_request_start_and_cadence():
    from tradytics_feed import _next_timeline_poll
    at = datetime(2026,12,11,15,0,0,200000,tzinfo=timezone.utc)
    previous = Snapshot([], {"http_started_at":"2026-12-11T14:59:59.800000Z"}, at)
    assert _next_timeline_poll(previous,"1m",at,15) == 0
    assert _next_timeline_poll(previous,"5m",at,15) == 0
    current = Snapshot([], {"http_started_at":at.isoformat()}, at)
    assert _next_timeline_poll(current,"1m",at,15) == 15
    assert _next_timeline_poll(current,"1m",at.replace(second=57),15) == pytest.approx(2.8)

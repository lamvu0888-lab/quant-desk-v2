"""Exercise broker responses before the shared chart and exact-book normalizers."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from market_session import rth_bounds
from paper_dashboard import _swing_quote_reader
from schwab_feed import SchwabMarketData
from swing_leaps import entry_quote_usable
from swing_market_data import SwingMarketData
from tests.test_swing_leaps import ENTRY, OPEN, SWING_CODE
from tradytics_feed import Feed, FeedError


@pytest.fixture
def broker(monkeypatch):
    monkeypatch.setattr("schwab_feed.datetime", SimpleNamespace(now=lambda tz: ENTRY))
    client = SchwabMarketData(None)
    client._get = Mock()
    return client


@pytest.mark.parametrize("defect", [
    {"stale": True}, {"synthetic": True}, {"delay_minutes": 15},
    {"realtime": False}, {"source": "Webull"}, {"delayed": True},
    "duplicate", "wrapper", None,
])
def test_swing_checks_raw_history_before_chart_deduplication(broker, defect):
    candles = [dict(datetime=int((OPEN + timedelta(minutes=i)).timestamp()*1000),
                    open=101, high=102, low=94, close=101) for i in range(45)]
    payload = dict(symbol="NVDA", candles=candles)
    if defect == "duplicate":
        candles.append(dict(candles[-1], close=95))
    elif defect == "wrapper":
        payload["simulated"] = True
    elif defect:
        candles[-1].update(defect)
    broker._get.return_value = payload
    adapter = SwingMarketData(None, SimpleNamespace(client=broker), None, clock=lambda: ENTRY)
    _, close = rth_bounds(ENTRY.date())
    if defect:
        with pytest.raises(FeedError):
            adapter.bars_15m("NVDA", OPEN, close, ENTRY)
    else:
        assert [bar["close"] for bar in adapter.bars_15m("NVDA", OPEN, close, ENTRY).data] == [101]*3


def _schwab_store(client):
    padded = SWING_CODE[:-15].ljust(6) + SWING_CODE[-15:]
    row = dict(symbol=padded, assetMainType="OPTION", realtime=True,
               quote=dict(quoteTime=int(ENTRY.timestamp()*1000), bidPrice=9, askPrice=9.2,
                          bidSize=1, askSize=2))
    client._get.return_value = {padded: row}
    return SimpleNamespace(get=lambda *a, **kw: Feed(client.get(*a, **kw))), row


def _read(webull, schwab):
    read = _swing_quote_reader(webull, schwab, lambda: ENTRY)
    return read([SWING_CODE], lambda row: entry_quote_usable(row, ENTRY, OPEN, SWING_CODE))


@pytest.mark.parametrize("defect", [
    {"stale": True}, {"adjusted": True}, {"multiplier": 1}, {"contract_multiplier": "10"},
    {"simulated": True}, {"standard": False}, {"source": "Schwab"}, {"realtime": False},
    "wrapper", "inner", None,
])
def test_bad_webull_book_uses_verified_schwab_fallback(broker, defect):
    row = dict(symbol=SWING_CODE, quote_time=ENTRY.isoformat(), delay_minutes=0,
               bid=8.9, ask=9.1, ask_size=2, bid_size=1)
    payload = {"data": {"items": [row]}}
    if defect == "wrapper":
        payload["delay_minutes"] = 15
    elif defect == "inner":
        payload["data"]["synthetic"] = True
    elif defect:
        row.update(defect)
    webull = Mock()
    webull.settings.endpoint = "api.webull.com"
    webull._option_request.return_value = payload
    schwab, _ = _schwab_store(broker)
    if defect:
        assert _read(webull, None) == {}
        assert _read(webull, schwab)[SWING_CODE]["source"] == "Schwab"
    else:
        assert _read(webull, schwab)[SWING_CODE]["ask"] == 9.1
        broker._get.assert_not_called()


@pytest.mark.parametrize("defect", ["duplicate", "reference", "delayed", "synthetic", "adjusted"])
def test_unverified_raw_schwab_book_cannot_fill(broker, defect):
    store, row = _schwab_store(broker)
    if defect == "duplicate":
        broker._get.return_value[SWING_CODE] = dict(row, quote=dict(row["quote"], askPrice=9.4))
    elif defect == "reference":
        row["reference"] = {"contractMultiplier": 1}
    elif defect == "delayed":
        row["quote"]["isDelayed"] = True
    else:
        row[defect] = True
    assert _read(None, store) == {}

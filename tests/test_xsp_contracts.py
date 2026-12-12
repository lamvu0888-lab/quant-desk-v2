"""XSP quote and chain independence, using provider payload shapes without live orders."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest
import pytest

from data_utils import DataError
from market_session import rth_bounds
from my_webull_adapter import category_for
from schwab_feed import broker_symbol, normalize_quote
from settings import Settings
from terminal_views import Desk
from tradytics_feed import Feed, FeedError, Snapshot
from v3_options import contract_spec
from webull_feed import WebullFeedStore, price_source, supports_options

EXPIRY = "2026-11-30"
NOW = datetime.fromisoformat("2026-11-30T16:40:00+00:00")
CLOSE = rth_bounds(EXPIRY)[1]
CODE = "XSP261130C00730000"
ROW = {"symbol":"XSP", "contract":CODE, "expiry":EXPIRY, "type":"call", "strike":730.,
       "standard":True, "multiplier":100, "bid":1.45, "ask":1.5, "delay_minutes":0,
       "updated_at":NOW.isoformat(), "expiry_utc":CLOSE.isoformat()}


def test_xsp_uses_cash_index_identity():
    assert price_source("XSP", "Auto", True, True) == "Schwab"
    assert price_source("XSP", "Auto", True, False) == "Tradytics"
    assert broker_symbol("XSP") == "$XSP"
    assert supports_options("XSP")
    with pytest.raises(DataError, match="only for SPX"):
        category_for("XSP")
    raw = {"symbol":"$XSP", "assetMainType":"INDEX", "realtime":True,
           "quote":{"lastPrice":730.2, "quoteTime":int(NOW.timestamp()*1000)}}
    assert normalize_quote({"$XSP":raw}, NOW, "XSP").data["price"] == 730.2
    with pytest.raises(FeedError, match="did not return"):
        normalize_quote({"$SPX":dict(raw, symbol="$SPX")}, NOW, "XSP")


def test_xsp_contract_is_european_pm_and_not_any_other_index():
    spec = contract_spec(ROW, "XSP")
    assert not spec.american and spec.last_trade == spec.expires == CLOSE and spec.multiplier == 100
    for row in (dict(ROW, standard=False), dict(ROW, multiplier=10),
                dict(ROW, exercise_style="AMERICAN"), dict(ROW, settlement_type="AM"),
                dict(ROW, contract=CODE.replace("XSP","SPXW"))):
        with pytest.raises(ValueError):
            contract_spec(row, "XSP")


def test_webull_xsp_browse_uses_actual_root_and_no_synthetic_spot():
    client = Mock()
    raw = {"symbol":CODE, "underlying_symbol":"XSP", "root_symbol":"XSP",
           "def_type":"STANDARD", "style":"EUROPEAN", "settlement_method":"CASH",
           "multiplier":"100.0000000000"}
    contracts = [dict(raw, symbol=f"XSP261130{right}{strike*1000:08}")
                 for right in "CP" for strike in range(700,731)]
    client.request.side_effect = [
        {"data":contracts+[dict(raw, underlying_symbol="SPX"), dict(raw, settlement_method="PHYSICAL")]},
        [{"symbol":CODE, "bid":"1.45", "ask":"1.50", "quote_time":int(NOW.timestamp()*1000),
          "delay_minutes":0}],
    ]
    store = WebullFeedStore(Settings(), adapter_factory=lambda:client)
    key = ("XSP", EXPIRY, "browse")
    try:
        feed = store._read_options(key, None, CLOSE)[key]
        listing = client.request.call_args_list[0].kwargs
        assert listing["root_symbol"] == listing["underlying_symbols"] == "XSP"
        assert "strike_price_gte" not in listing
        assert listing["start_date"] == listing["end_date"] == EXPIRY
        selection = client.request.call_args_list[1].kwargs["symbols"].split(",")
        assert len(selection) == 20 and CODE in selection and "XSP261130C00700000" in selection
        assert feed.meta["discovered"] == 62 and "sample" in feed.meta["coverage_note"]
        assert feed.data[0]["contract"] == CODE and feed.data[0]["settlement_type"] == "PM"
        assert feed.data[0]["updated_at"] == NOW.isoformat()
        assert ("XSP", EXPIRY) not in store._contracts
        assert not store.options("XSP", EXPIRY, None, NOW).loading
    finally:
        store.close()


def test_xsp_ignores_stale_spot_for_browse():
    feeds = Mock()
    feeds.get.return_value = Feed(Snapshot([{"symbol":"XSP","price":730.2,
        "price_at":(NOW-timedelta(minutes=5)).isoformat()}], {}, NOW))
    options = Mock()
    ctx = Desk("XSP", NOW, feeds, False, False, None, True, "Tradytics", webull_store=options)
    ctx.option_chain(EXPIRY, provider="Webull", browse=True)
    assert options.options.call_args.args[2] is None
    assert options.options.call_args.kwargs["browse"] is True


def workspace_fixture():
    class Catalog:
        def get(self, name, **params):
            rows = [{"symbol":"XSP","expiry":day} for day in (EXPIRY, "2099-12-18")] if name=="expirations" else []
            return Feed(Snapshot(rows, {"symbol":"XSP"}, NOW))
    chain = Feed(Snapshot([ROW], {"symbol":"XSP", "expiry":EXPIRY,
                                  "delay_minutes":0, "coverage_note":"Verified XSP sample"}, NOW))
    webull = SimpleNamespace(options=Mock(return_value=chain), settings=Settings())
    return Desk("XSP", NOW, Catalog(), False, False, None, True, "Tradytics", webull_store=webull)


def test_xsp_contract_workspace_renders_quotes_without_pricing(monkeypatch):
    import contract_workspace
    monkeypatch.setattr(contract_workspace, "xsp_test_fixture", workspace_fixture, raising=False)
    app = AppTest.from_string("""
from contract_workspace import contracts, xsp_test_fixture
contracts(xsp_test_fixture())
""").run()
    assert not app.exception
    assert app.selectbox[0].label == "Expiration"
    # The single-strike selector still exposes a broker quote without an index
    # spot, but fair-value modeling must wait for an actual underlying price.
    assert app.text_input(key="opc_strike_XSP").label == "Strike"
    assert app.segmented_control(key="opc_side").value == "call"
    assert "Waiting for a fresh underlying quote" in app.info[0].value
    assert "XSP 730 Call · 0DTE · Webull · Fresh quote" in [m.value for m in app.markdown]
    assert "Bid $1.45 · Ask $1.50" in [m.value for m in app.markdown]
    assert any("Quote age 0s · Spread 3.4% · Bid size Unavailable" in c.value for c in app.caption)
    assert not app.dataframe
    assert not app.get("plotly_chart")


def test_schwab_xsp_chain_requests_index_alias_without_substitution():
    from contract_sources import read_schwab_contracts
    row = {"symbol":CODE, "putCall":"CALL", "expirationDate":EXPIRY, "strikePrice":730,
           "nonStandard":False, "exerciseType":"E", "settlementType":"P", "multiplier":100,
           "bid":1.45, "ask":1.5, "quoteTimeInLong":int(NOW.timestamp()*1000)}
    broker = Mock()
    broker._get.return_value = {"status":"SUCCESS", "symbol":"$XSP", "isDelayed":False,
                                "callExpDateMap":{EXPIRY+":0":{"730.0":[row]}}}
    out = read_schwab_contracts(broker, "option_chain", "XSP", EXPIRY, "call")
    assert broker._get.call_args.args[1]["symbol"] == "$XSP"
    assert [row["contract"] for row in out.data] == [CODE]
    broker._get.return_value["symbol"] = "$SPX"
    with pytest.raises(FeedError, match="no verified chain"):
        read_schwab_contracts(broker, "option_chain", "XSP", EXPIRY, "call")

def test_browse_keeps_verified_rows_when_discovery_reaches_its_cap():
    client = Mock()
    raw = {"symbol":CODE, "underlying_symbol":"XSP", "root_symbol":"XSP",
           "def_type":"STANDARD", "style":"EUROPEAN", "settlement_method":"CASH",
           "multiplier":100}
    client.request.side_effect = [
        *({"data":[raw], "next_page_key":str(i)} for i in range(4)),
        [{"symbol":CODE, "bid":"1.45", "ask":"1.50", "quote_time":int(NOW.timestamp()*1000),
          "delay_minutes":0}],
    ]
    store = WebullFeedStore(Settings(), adapter_factory=lambda:client)
    try:
        key=("XSP",EXPIRY,"browse")
        result=store._read_options(key,None,CLOSE)[key]
        assert [row["contract"] for row in result.data] == [CODE]
        assert client.request.call_count == 5
        assert "limited set of listing pages" in result.meta["coverage_note"]
    finally:
        store.close()

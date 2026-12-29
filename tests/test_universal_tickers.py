from pathlib import Path
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from contract_sources import _schwab_row, contract_expirations
from data_utils import DataError
from instrument_universe import DEFAULT_MONITORED, feature_map, ticker_symbol
from ranked_position import new_fill_quantity
from tests.test_contract_sources import EXP, NOW
from tradytics_feed import Feed, Snapshot
from v3_options import contract_spec

TICKERS = ("SPY","SPX","QQQ","NVDA","TSLA","AAPL","AMD","AVGO","META","MSFT",
           "IWM","DIA","FIZZ","BRK.B")


@pytest.mark.parametrize("symbol",TICKERS)
def test_contract_identity_pricing_and_mismatched_underlying(symbol):
    root = {"SPX":"SPXW","BRK.B":"BRKB"}.get(symbol,symbol)
    raw = dict(symbol=f"{root}  261127C00100000",putCall="CALL",expirationDate=EXP,
               nonStandard=False, multiplier=100,strikePrice=100.,quoteTimeInLong=NOW.timestamp()*1000,
               bid=2.,ask=2.1,volatility=20.,delta=.53,gamma=.07,theta=-.03,vega=.04,
               openInterest=130,totalVolume=30)
    row = _schwab_row(raw,symbol,EXP,"call")
    spec = contract_spec(row,symbol)
    assert (spec.code,spec.strike,spec.multiplier) == (root+"261127C00100000",100.,100)
    assert spec.american == (symbol!="SPX")
    assert row["open_interest"]==130 and row["volume"]==30 and row["iv"]==.2
    with pytest.raises(ValueError):
        contract_spec(row,"XYZ")


def test_nonstandard_deliverable_is_verified_before_pricing():
    raw = dict(symbol="FIZZ1261127P00100000",putCall="PUT", expirationDate=EXP,
               optionRoot="FIZZ1",nonStandard=True,multiplier=10,strikePrice=100.)
    assert _schwab_row(raw,"FIZZ",EXP,"put") is None
    raw["optionDeliverablesList"]=[dict(symbol="FIZZ",assetType="EQUITY",deliverableUnits=10)]
    row = _schwab_row(raw,"FIZZ",EXP,"put")
    assert contract_spec(row,"FIZZ").multiplier==10
    assert new_fill_quantity(dict(row,ask=25.,quantity=2,risk_per_contract=20),
                             dict(bid=24.,ask=25.,ask_size=2),100.,600.,.65)==2
    raw["optionDeliverablesList"][0]["deliverableUnits"]=12
    assert _schwab_row(raw,"FIZZ",EXP,"put") is None


def test_lookup_permissions_empty_chain_and_unavailable_index_terms():
    assert ticker_symbol("brk/b")=="BRK.B" and ticker_symbol("/mes")=="/MES"
    for invalid in ("", "../SPY","N VDA","/UNSUPPORTED","A..A"):
        with pytest.raises(DataError):
            ticker_symbol(invalid)
    assert set(feature_map({"enabled":True,"symbols":list(DEFAULT_MONITORED)}))==set(DEFAULT_MONITORED)
    flags=feature_map({"enabled":True,"symbols":["NVDA","TSLA"],"features":{"NVDA":["monitor","paper"]}})
    assert flags["TSLA"]=={"monitor"} and flags["NVDA"]=={"monitor","paper"}
    feed=Feed(Snapshot([],{"symbol":"VTSAX"},NOW))
    ctx=SimpleNamespace(ticker="VTSAX",session=NOW.date(),now=NOW,preview=False,schwab_store=None,get=Mock(return_value=feed))
    assert not contract_expirations(ctx).rows
    ctx.get.assert_called_once_with("expirations",symbol="VTSAX")


@pytest.mark.parametrize("page",["Overview","Movement Detector","Trade Plan","Contracts","Positioning",
                                "Forecast","Data Health","Options Flow","Volatility","Dark Pool","Signals","Learning","Scanner","Money Map","TradingView"])
def test_switch_tickers_on_workspace(page, overview_payload, monkeypatch):
    if page=="Learning":
        monkeypatch.setattr("research_schedule.research_allowed",lambda now: False)
    app=AppTest.from_file(Path(__file__).resolve().parents[1]/"terminal.py",default_timeout=25)
    app.session_state["desk_page"]=page
    app.session_state["desk_mode"]="Preview"
    app.run()
    assert not app.exception
    if page=="Learning":
        assert app.session_state["desk_page"]=="Labs" and app.radio(key="lab_choice").value=="Learning"
        app.selectbox(key="learning_view").set_value("Options models").run()
        assert not app.exception
    for symbol in TICKERS:
        app.text_input(key="desk_symbol_input").set_value(symbol)
        app.button(key="FormSubmitter:command_symbol-Open").click().run()
        assert not app.exception and app.session_state["desk_ticker"]==ticker_symbol(symbol)
        assert app.session_state["desk_page"]==("Labs" if page=="Learning" else page) and app.query_params["ticker"]==symbol
        if page == "Overview":
            board = overview_payload(app)
            assert board["ticker"] == symbol and board["mode"] == "Preview"
        else:
            assert any(f'class="qd-ticker">{symbol}</span>' in el.value for el in app.markdown)
        assert all(item.value != "LIVE WORKSPACE" for item in app.caption)


def test_invalid_search_preserves_previous_symbol_and_clears_stale_contract():
    app=AppTest.from_file(Path(__file__).resolve().parents[1]/"terminal.py")
    app.query_params["ticker"]="NVDA"
    app.session_state["desk_page"]="Contracts"
    app.run()
    app.session_state["opc_link"]={"ticker":"NVDA","preview":True}
    app.text_input(key="desk_symbol_input").set_value("BRK/B")
    app.button(key="FormSubmitter:command_symbol-Open").click().run()
    assert app.session_state["desk_ticker"]=="BRK.B" and "opc_link" not in app.session_state
    app.text_input(key="desk_symbol_input").set_value("N V@@")
    app.button(key="FormSubmitter:command_symbol-Open").click().run()
    assert not app.exception and app.warning and app.query_params["ticker"]=="BRK.B"


def test_non_optionable_keeps_identity_and_explains_empty_listing():
    app=AppTest.from_string("""
from types import SimpleNamespace
from contract_workspace import contracts
from tests.test_universal_tickers import NOW, Feed, Snapshot
feed = Feed(Snapshot([],{"symbol":"VTSAX"},NOW))
ctx = SimpleNamespace(ticker="VTSAX", session=NOW.date(), now=NOW, preview=False,
                      schwab_store=None,get=lambda name, **params: feed)
contracts(ctx)
""").run()
    assert not app.exception
    assert any("VTSAX" in row.value and "No current listed expirations" in row.value for row in app.info)


def test_provider_history_isolation_and_quote_identity(monkeypatch):
    from datetime import timedelta
    from schwab_feed import SchwabMarketData, normalize_quote
    from tradytics_feed import FeedError
    from tests.test_schwab_spx import NOW as seen, raw_bar
    import schwab_feed
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return seen
    monkeypatch.setattr(schwab_feed,"datetime",Clock)
    client=SchwabMarketData(None)
    stamp=seen.replace(second=0)-timedelta(minutes=4)
    def read(endpoint,params):
        sym=params["symbol"]
        offset=0 if sym=="NVDA" else 1
        return {"symbol":sym,"candles":[raw_bar(stamp+timedelta(minutes=offset),close=7011+offset)]}
    monkeypatch.setattr(client,"_get",read)
    for symbol,close in (("NVDA",7011),("TSLA",7012),("NVDA",7011)):
        snap=client.get("history",symbol=symbol)
        assert snap.meta["symbol"]==symbol and [r["close"] for r in snap.data["candles"]]==[close]
    with pytest.raises(FeedError):
        normalize_quote({"NVDA":{"assetMainType":"EQUITY","symbol":"NVDA"}},seen,"TSLA")


def test_account_risk_and_contract_capacity_across_symbols():
    from paper_engine import SessionRisk, BASELINE, EARLY, LOSS_KEYS
    base=dict(state="OPEN", remaining=1,entry_ask=12.,multiplier=100,mark_at=NOW.isoformat(),
              mark_bid=12.,fills=[],plan={})
    risk=SessionRisk()
    halted=dict.fromkeys(LOSS_KEYS,False)
    risk.include(dict(base,symbol="NVDA",track=BASELINE),NOW)
    assert risk.buying_power(EARLY)==(None,1)
    risk.include(dict(base,symbol="AAPL",track=EARLY),NOW)
    assert risk.buying_power(BASELINE)==(None,0)
    assert risk.remaining(EARLY,halted)[0]==0
    risk=SessionRisk()
    for symbol,track in (("NVDA",BASELINE),("TSLA",EARLY)):
        risk.include(dict(symbol=symbol,track=track,state="CLOSED",fills=[dict(at=NOW.isoformat(),pnl=-5000.)]),NOW)
    assert risk.remaining(BASELINE,halted)==(None,"")


def test_exact_schwab_option_fills_reject_stale_delayed_and_wrong_series(monkeypatch):
    from schwab_feed import SchwabMarketData
    from paper_engine import executable_quotes
    from datetime import timedelta
    client=SchwabMarketData(None)
    code="BRKB261127C00100000"
    padded="BRKB  261127C00100000"
    raw={padded:dict(symbol=padded,assetMainType="OPTION",realtime=True,
                     quote=dict(quoteTime=NOW.timestamp()*1000,bidPrice=2.,askPrice=2.1,bidSize=2,askSize=1))}
    monkeypatch.setattr(client,"_get",Mock(return_value=raw))
    store=SimpleNamespace(get=lambda name, symbol: Feed(client.get(name,symbol=symbol)))
    def marks(at): return executable_quotes(None,store,[code],lambda:at)
    assert marks(NOW)[code]["bid"]==2.
    assert client._get.call_args.args[1]["symbols"]==padded
    assert not marks(NOW+timedelta(minutes=1))
    raw[padded]["realtime"]=False
    assert not marks(NOW)
    raw[padded].update(realtime=True,symbol="TSLA261127C00100000")
    assert not marks(NOW)


def test_standard_multiplier_fallback_requires_evidence_for_new_symbols():
    row = dict(symbol="NVDA", contract="NVDA261127C00100000", expiry=EXP,
               type="call", strike=100., standard=True)
    assert contract_spec(row, "NVDA").multiplier == 100
    for overrides in ({"standard": None}, {"adjusted": True}):
        with pytest.raises(ValueError):
            contract_spec({**row, **overrides}, "NVDA")


def test_cloud_watchlist_opens_symbol_without_enabling_any_jobs():
    app = AppTest.from_string("""
from unittest.mock import Mock
import streamlit as st
from ticker_workspace import initialize, monitoring_form
initialize("NVDA")
shared = Mock()
monitoring_form(shared, {"enabled": True, "symbols": ["AMD", "TSLA"], "interval_seconds": 30}, None)
shared.write.assert_not_called()
""").run()
    app.button(key="worker_open_TSLA").click().run()
    assert not app.exception and app.session_state["desk_ticker"] == "TSLA"
    assert app.query_params["ticker"] == "TSLA"


def test_webull_gap_falls_back_to_same_symbols_schwab_quote_and_history():
    from datetime import timedelta
    from terminal_views import Desk, route_price
    from tests.test_schwab_spx import NOW as seen, raw_quote, raw_bar
    from schwab_feed import SchwabMarketData
    client = SchwabMarketData(None)
    def provider(endpoint, params):
        symbol = params.get("symbol") or params["symbols"]
        assert symbol == "AMD"
        if endpoint == "/quotes":
            quote = raw_quote(seen)["$SPX"]
            return {symbol: dict(quote, symbol=symbol, assetMainType="EQUITY")}
        return {"symbol": symbol, "candles": [raw_bar(seen.replace(second=0, microsecond=0)-timedelta(minutes=1))]}
    client._get = provider
    broker = SimpleNamespace(get=lambda name, symbol, paused=False: Feed(client.get(name, symbol=symbol)))
    ctx = Desk("AMD", seen, None, False, False, None, False, "Webull", schwab_store=broker)
    # Freeze the provider snapshot receipt time alongside its historical fixture.
    from unittest.mock import patch
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return seen
    with patch("schwab_feed.datetime", Clock):
        selected, prices = route_price(ctx, "Auto")
    assert selected.ticker == "AMD" and selected.price_provider == "Schwab" and prices["bars_ready"]


def test_removed_paper_page_restores_overview():
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "terminal.py", default_timeout=20)
    app.session_state["desk_page"] = "Paper Trading"
    app.session_state["desk_mode"] = "Preview"
    app.run()
    assert not app.exception
    workspace = app.selectbox(key="desk_page")
    assert workspace.value == "Overview" and "Paper Trading" not in workspace.options


def test_paper_view_filters_positions_history_and_learning_together():
    for symbol in ("SPY", "SPX", "AMD"):
        app = AppTest.from_string(
            f"from paper_dashboard import dashboard\ndashboard({symbol!r}, preview=True)", default_timeout=20
        ).run()
        assert app.toggle(key="show_paper_ledger").value is False
        app.toggle(key="show_paper_ledger").set_value(True).run()
        assert not app.exception and app.subheader[0].value == f"{symbol} Paper Trading"
        displayed = [df.value for df in app.dataframe if "Ticker" in df.value.columns]
        if symbol == "AMD":
            assert not displayed and any("No per-ticker learning report for AMD" in c.value for c in app.caption)
        else:
            assert displayed and all(set(df["Ticker"]) == {symbol} for df in displayed)


def test_daily_comparisons_follow_enabled_history_tickers(tmp_path, monkeypatch):
    from datetime import timedelta
    from research_journal import Journal
    from tests.test_v3 import DAY, CLOSE, fake_records
    from v3_daily import daily

    monkeypatch.setenv("QD_V3_RECORD", "true")
    journal = Journal(tmp_path / "history.sqlite", dsn="")
    for symbol in ("AMD", "NVDA"):
        for row in fake_records(3):
            journal.insert(symbol + row["id"], symbol, "v3_scan", str(DAY), row["origin"], row["payload"])
    daily(journal, CLOSE + timedelta(minutes=16), permissions={
        "history": ["AMD", "NVDA"], "ml": [], "ai": [], "discord": []})
    report = journal.records("DESK", "v3_report", scope=str(DAY))[0]["payload"]
    assert set(report["cross_market"]) == {"AMD/NVDA", "NVDA/AMD"}

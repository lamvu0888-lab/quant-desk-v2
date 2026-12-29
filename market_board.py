"""Read-only Market Overview. Accept only validated chart display preferences."""
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import plotly
import streamlit as st
import streamlit.components.v1 as components

from chart_studies import ANCHOR, BANDS, MACD, MTF, OPENING, PIVOTS, RSI
from terminal_data import INDICES

INTERVALS = ("1m", "3m", "5m", "15m", "1h", "1D")


def _assets():
    source = Path(__file__).with_name("market_workspace")
    return sorted(f for f in source.iterdir() if f.suffix in {".js", ".css", ".html"})


def _asset_revision():
    # Streamlit can keep a cached component path across a front-end-only update.
    digest = sha256()
    for path in _assets():
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def board_assets(target):
    """Serve the two charts with a single copy of the installed Plotly runtime."""
    for asset in _assets():
        shutil.copyfile(asset, target / asset.name)
    installed = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
    shutil.copyfile(installed, target / "plotly.min.js")


@st.cache_resource(show_spinner=False, max_entries=2)
def _board(revision):
    assets = TemporaryDirectory(prefix="quantdesk-overview-")
    board_assets(Path(assets.name))
    return components.declare_component("market_board", path=assets.name), assets


def volume_comparisons(ticker):
    """The first choice is the default for each index. Shares use their own volume."""
    if ticker == "SPX":
        return ("ES · Charles Schwab", "SPY", "ES", "MES", "Off")
    return ("Off", "SPY") if ticker in INDICES else ()


_SWITCHES = {
    "overview_overlays": True, "price_show_orders": True, "price_order_labels": False,
    "price_more_levels": False, "price_ema": False, "price_gamma_markers": True, "price_kli_zones": True, "price_hedge_context": False,
}
PROFILE_SWITCHES = ("profile_histogram", "profile_prior", "profile_current",
                    "profile_lvn", "profile_structure", "profile_sweeps")
_SWITCHES.update(dict.fromkeys(PROFILE_SWITCHES, False))
_PREMIUM = dict(min=25_000, max=100_000_000, step=25_000)


def _choices(ticker, interval):
    studies = [BANDS, PIVOTS] if interval == "1D" else [OPENING, ANCHOR, PIVOTS, BANDS]
    if interval in ("1m", "3m"):
        studies.append(MTF)
    choices = dict(price_order_type=["Calls & puts", "Calls", "Puts"],
                   chart_price_style=["Candles", "Hollow up candles", "OHLC bars", "Close line", "Heikin-Ashi"],
                   chart_oscillator=["Off", RSI, MACD], studies=studies)
    if proxies := volume_comparisons(ticker):
        choices["proxy"] = proxies
    return choices


def _state_key(key, ticker, interval):
    return {"premium": f"price_min_{ticker}", "proxy": f"cvd_proxy_{ticker}",
            "studies": "chart_daily_studies" if interval == "1D" else "chart_session_studies"}.get(key, key)


def chart_controls(ticker, interval, default_premium):
    choices = _choices(ticker, interval)
    defaults = {key: options[0] for key, options in choices.items()}
    defaults.update(_SWITCHES, premium=default_premium, studies=[])
    values = {key: st.session_state.get(_state_key(key, ticker, interval), default)
              for key, default in defaults.items()}
    values["studies"] = [s for s in values["studies"] if s in choices["studies"]]
    return dict(choices=choices, values=values, defaults=defaults, premiumBounds=_PREMIUM, notes=[])


def apply_chart_change(state, change):
    """Apply one chart form atomically. Never copy arbitrary client keys into session state."""
    if not isinstance(change, dict) or change.get("interval") not in INTERVALS:
        return
    interval = change["interval"]
    if "filters" not in change:
        state["overview_timeframe"] = interval
        return
    ticker, filters = change.get("ticker"), change["filters"]
    if (not ticker or ticker != state.get("desk_ticker") or interval != state.get("overview_timeframe", "5m")
            or not isinstance(filters, dict)):
        return
    choices = _choices(ticker, interval)
    updates = {}
    for key, value in filters.items():
        if key in _SWITCHES:
            valid = isinstance(value, bool)
        elif key == "premium":
            valid = (type(value) is int and _PREMIUM["min"] <= value <= _PREMIUM["max"]
                     and value % _PREMIUM["step"] == 0)
        elif key == "studies":
            valid = (isinstance(value, list) and len(value) <= len(choices[key])
                     and all(s in choices[key] for s in value) and len(set(value)) == len(value))
        else:
            valid = key in choices and value in choices[key]
        if not valid:
            return
        updates[_state_key(key, ticker, interval)] = value
    state.update(updates)


def _chart_changed():
    change = st.session_state.get("overview_board")
    if isinstance(change,dict) and "action" in change:
        if (change.get("action") == "chart_matches" and change.get("ticker") in ("SPY", "QQQ", "SPX")
                and change["ticker"] == st.session_state.get("desk_ticker")):
            st.session_state["desk_page"] = "Chart Matches"
            return
        if change.get("action") == "warnings" and change.get("ticker") == st.session_state.get("desk_ticker"):
            st.session_state["desk_page"] = "Market Warnings"
            return
        if change.get("action") == "watch_symbol":
            if change.get("ticker") != st.session_state.get("desk_ticker"):
                return
            if change.get("symbol") in ("SPX","SPY","QQQ"):
                from ticker_workspace import select
                select(change["symbol"])
            return
        from smart_flow import handle_action
        from ticker_workspace import select
        handle_action(st.session_state,change,select)
        return
    apply_chart_change(st.session_state,change)


def render_market_board(payload):
    # The stable key preserves the current pan/zoom when a quote refreshes.
    render, _ = _board(_asset_revision())
    render(data=payload, key="overview_board", on_change=_chart_changed,
           default=None, height=900, tab_index=0)


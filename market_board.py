"""Read-only Market Overview. Only a chart interval may be sent back to Streamlit."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import plotly
import streamlit as st
import streamlit.components.v1 as components

INTERVALS = ("1m", "3m", "5m", "15m", "1h", "1D")


def board_assets(target):
    """Serve the two charts with a single copy of the installed Plotly runtime."""
    source = Path(__file__).with_name("market_workspace")
    for asset in source.iterdir():
        if asset.suffix in {".js", ".css", ".html"}:
            shutil.copyfile(asset, target / asset.name)
    installed = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
    shutil.copyfile(installed, target / "plotly.min.js")


@st.cache_resource(show_spinner=False)
def _board():
    assets = TemporaryDirectory(prefix="quantdesk-overview-")
    board_assets(Path(assets.name))
    return components.declare_component("market_board", path=assets.name), assets


def _select_interval():
    change = st.session_state.get("overview_board")
    if isinstance(change, dict) and change.get("interval") in INTERVALS:
        st.session_state["overview_timeframe"] = change["interval"]


def render_market_board(payload):
    # The stable key preserves the current pan/zoom when a quote refreshes.
    render, _ = _board()
    render(data=payload, key="overview_board", on_change=_select_interval,
           default=None, height=900, tab_index=0)

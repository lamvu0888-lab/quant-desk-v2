"""Read-only Streamlit host for the locally served market workspace."""
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components


@st.cache_resource(show_spinner=False)
def _board():
    return components.declare_component(
        "market_board", path=str(Path(__file__).with_name("market_workspace"))
    )


def render_market_board(payload):
    # Keep the iframe mounted across quote updates. Its ResizeObserver sets the
    # rendered height, and chart interactions stay entirely inside the frame.
    _board()(data=payload, key="overview_board", default=None, height=900, tab_index=0)

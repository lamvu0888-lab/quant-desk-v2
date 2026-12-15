"""Read-only Plotly component that keeps the browser chart mounted as data changes."""
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import plotly
import streamlit as st
import streamlit.components.v1 as components


def _assets():
    root = Path(__file__).with_name("stable_plot")
    return sorted(p for p in root.iterdir() if p.suffix in (".html", ".js", ".css"))


@st.cache_resource(show_spinner=False, max_entries=2)
def _renderer(revision):
    folder = TemporaryDirectory(prefix="quantdesk-chart-")
    target = Path(folder.name)
    for source in _assets():
        shutil.copyfile(source, target / source.name)
    shutil.copyfile(Path(plotly.__file__).parent / "package_data" / "plotly.min.js", target / "plotly.min.js")
    return components.declare_component("persistent_plot", path=folder.name), folder


def render_plot(fig, key, *, scope=None, config=None, alt=None):
    """Use stable identity and user view state. Only display data enters the frame."""
    ticker = st.session_state.get("desk_ticker", "")
    if scope is None:
        scope = st.session_state.get("_qd_chart_scope", (
            ticker, st.session_state.get("desk_mode"), st.session_state.get("desk_expiry_mode"),
            st.session_state.get("desk_manual_dte"), st.session_state.get("desk_listed_" + ticker)))
    # Only view choices belong to this identity. Live prices and timestamps never do.
    filters = tuple((name, st.session_state.get(name)) for name in (
        "flow_interval", "flow_date", "flow_universe", "flow_components", "flow_type", "flow_window",
        "flow_kind", "flow_side", "flow_opening", "bubble_rank", "flow_min_" + ticker,
        "positioning_greek", "positioning_by", "dealer_map_measure", "dark_window", "dark_notional",
        "movement_flow_interval", "movement_structure_interval", "movement_iv_window",
        "movement_plot_interval", "movement_plot_detail",
        "history_window", "history_view", "history_exposure", "signal_date", "signals_source",
        "cm_interval", "cm_day_" + ticker,
    ) if name in st.session_state)
    replay_day = st.session_state.get("cm_day_" + ticker)
    if replay_day is not None:
        interval = {"1m":1,"3m":3}.get(st.session_state.get("cm_interval", "1m"),1)
        name = f"cm_time_{ticker}_{replay_day}_{interval}"
        if name in st.session_state:
            filters += ((name, st.session_state[name]),)
    figure = fig.to_plotly_json()
    revision = repr((key, scope, filters, fig.layout.uirevision,
                     fig.layout.xaxis.title.text, fig.layout.yaxis.title.text))
    # Serializing through Plotly handles numpy arrays, datetimes and nonfinite values.
    import json
    from plotly.utils import PlotlyJSONEncoder
    spec = json.loads(json.dumps(figure, cls=PlotlyJSONEncoder))
    spec.setdefault("layout", {})["uirevision"] = revision
    height = int(fig.layout.height or 450)
    digest = sha256()
    for source in _assets():
        digest.update(source.name.encode())
        digest.update(source.read_bytes())
    render, _ = _renderer(digest.hexdigest())
    render(spec=spec, config={"showSendToCloud": False, **dict(config or {})}, label=alt or key.replace("_", " "),
           height=height, key=key, default=None, tab_index=0)

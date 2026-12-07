"""On-demand RTH contract analytics from the existing verified Webull futures feed."""
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from market_session import active_session


def futures_workspace(symbol, page, store, preview, paused):
    if preview or not store:
        st.info(f"{symbol} futures analysis requires a connected Webull futures market-data feed.")
        return
    from market_session import session_state
    interval = 30 if session_state(datetime.now(timezone.utc))["status"] == "OPEN" else 120
    @st.fragment(run_every=None if paused else interval)
    def show():
        observed = datetime.now(timezone.utc)
        feed = store.futures_activity(symbol[1:], observed, active_session(observed), paused=paused)
        points = feed.obj.get("points") or []
        contract = feed.obj.get("contract")
        if feed.error or not contract or not points:
            st.info(f"{symbol} · {feed.error or 'Waiting for verified contract observations'}")
            return
        st.caption(f"{symbol} · {contract} · Webull · regular-session observations")
        if page not in ("Overview","Movement Detector","Data Health"):
            st.info(f"{page} requires equity or index data that the futures route does not supply.")
            return
        frame = pd.DataFrame(points).set_index("time")
        frame.index = pd.to_datetime(frame.index, utc=True)
        if page != "Data Health" and frame["close"].notna().any():
            if frame.index.has_duplicates:
                st.warning("Duplicate futures minutes prevent a verified chart.")
                return
            groups = frame.resample("5min", closed="right", label="right")
            complete = groups["close"].count().eq(5)
            closes = groups["close"].last().where(complete)
            charts = pd.DataFrame({"Close":closes})
            segments = closes.isna().cumsum()
            for span in (9, 21):
                charts[f"EMA {span}"] = closes.groupby(segments).transform(
                    lambda values: values.ewm(span=span, adjust=False, min_periods=span).mean())
            st.line_chart(charts.dropna(subset=["Close"]), y_label="5m contract price")
            if frame["cvd"].notna().any():
                st.line_chart(frame["cvd"], y_label="Observed cumulative signed contracts")
        st.dataframe(frame.tail(40),width="stretch")
        from footprint_policy import footprint_enabled
        st.caption("Signed volume is available only on minutes with a verified futures footprint." if footprint_enabled() else
                   "Footprint is disabled. This comparison uses available futures prices and volume.")
    show()

"""Display a copy of the most recent background cycle, without fetching or fitting."""
from datetime import datetime
import time
from market_session import ET


def render(st,status):
    st.subheader("Live shadow forecasts")
    st.caption("Research only · No orders or alert changes · Five-minute schedule while the host is awake")
    if not status:
        st.info("No collector attached yet. Open Live mode on the configured host.")
        return
    st.button("Refresh saved view",key="qd_intel_refresh")
    if status.get("error"):
        st.warning("Last collection skipped. Waiting for the next scheduled check.")
    current=status.get("rows",{})
    display=[]
    for sym,row in current.items():
        f=row["forecasts"].get("15")
        display.append({"Symbol":sym,"ET":datetime.fromtimestamp(row["asof"],ET).strftime("%b %d %H:%M"),
            "Window":row["session"],"Source":row["source"],"Usable returns":row["n"],
            "Regime":row.get("state","No estimate"),**{k:(f"{100*f[h]:.1f}%" if f else "—")
            for k,h in (("15m down","down"),("Range","flat"),("15m up","up"))}})
    if not display:
        st.info("Waiting for eligible completed observations.")
        return
    if time.time()-min(r["asof"] for r in current.values())>380:
        st.warning("Stale snapshot. Check the observation time before reviewing it.")
    st.table(display)
    st.caption("Latest batch only. MES and MNQ use sampled midquotes. Cash prices start after the open. "
               "The model skips provider switches. Probabilities are uncalibrated.")
    with st.expander("Forecast horizons and downside risk"):
        details=[]
        for sym,row in current.items():
            for horizon,f in row["forecasts"].items():
                details.append({"Symbol":sym,"Horizon":horizon,"Range ± bp":f["band_bp"],
                    "Down":f["down"],"Range":f["flat"],"Up":f["up"],"End ≥1% lower":f["loss_1pct"]})
        if details:
            st.dataframe(details,hide_index=True)
        st.caption("Fractions from 0 to 1. The last column estimates a terminal decline, "
                   "not the chance of touching a barrier or a market crash. Rounded zeros can hide rare risks.")

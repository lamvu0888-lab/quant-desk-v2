"""Live shadow display. Timed reruns read memory only, with no market or journal IO."""
from datetime import datetime
import time
from market_session import ET, rth_bounds
from . import SYMBOLS


def render(st,status):
    @st.fragment(run_every=20)
    def current_batch():
        draw(st,status,time.time())
    current_batch()


def draw(st,status,now):
    st.subheader("Market prediction")
    st.caption("SHADOW · Forecasts every 5 minutes while the host is awake · Automatic display updates")
    if status.get("error"):
        st.warning("Last collection skipped. The next check will run automatically.")
    current=status.get("rows",{})
    local=datetime.fromtimestamp(now,ET)
    try:
        bounds=rth_bounds(local.date().isoformat())
    except Exception:
        bounds=None
    pre=bool(bounds and now<bounds[0].timestamp())
    closed=not bounds or now>=bounds[1].timestamp()
    if closed:
        st.caption("Cash market closed or calendar unavailable. Any estimates below are historical.")
    elif pre:
        st.caption("Premarket · MES and MNQ use Schwab midquotes. SPX, SPY and QQQ start building history at 9:30 a.m. ET.")
    else:
        st.caption("Cash session · Forecasts need about 30 minutes of recent observations after the open.")
    if not current:
        if not status:
            st.info("Waiting for the Live collector. This panel updates automatically in Live mode.")
        elif not closed:
            st.info("Waiting for eligible observations from the journal.")
        return
    if now-min(row["asof"] for row in current.values())>380:
        st.warning("Stale snapshot. The times below refer to the last available observations.")
    latest=max(row["asof"] for row in current.values())
    st.caption(datetime.fromtimestamp(latest,ET).strftime("Latest observation · %b %d, %I:%M %p ET"))
    display=[]
    for sym in SYMBOLS:
        row=current.get(sym)
        if row is None:
            continue
        f=row["forecasts"].get("15")
        display.append({"Symbol":sym,**{k:(f"{100*f[h]:.1f}%" if f else "—")
            for k,h in (("Up","up"),("Range","flat"),("Down","down"))}})
    st.markdown("**15-minute outlook**")
    st.table(display)
    missing=[s for s in SYMBOLS if s not in current and not (pre and s in ("SPY","SPX","QQQ"))]
    if missing and not closed:
        st.caption("Waiting for fresh observations · "+" · ".join(missing))
    st.caption("A dash means insufficient data or time left. Estimates are experimental and never trigger orders.")
    for sym,row in current.items():
        state=row.get("state","No estimate")
        with st.expander(f"{sym} · {state}"):
            stamp=datetime.fromtimestamp(row["asof"],ET).strftime("%I:%M %p ET")
            st.caption(f"{stamp} · {row['source']} · {row['n']} of 30 usable returns")
            details=[]
            for horizon,f in row["forecasts"].items():
                label=horizon+"m" if horizon.isdigit() else horizon.title()
                risk=100*f["loss_1pct"]
                details.append({"Time":label,"Up":f"{100*f['up']:.1f}%","Down":f"{100*f['down']:.1f}%",
                                "Loss ≥1%":"<0.01%" if risk<.01 else f"{risk:.2f}%"})
            if details:
                st.table(details)
                st.caption("Loss ≥1% means ending at least 1% below the starting price. "
                           "Brief dips can recover before the horizon ends. Jump risk may be understated.")
            else:
                st.caption("No eligible forecast in this window.")

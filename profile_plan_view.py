"""Read only the latest standalone scan. Never substitute dashboard inputs for it."""
from market_session import ET
from paper_scan_health import DB_ERRORS, PAPER_TRACKS, WAITING, latest
from profile_books import PROFILE_KINDS
from terminal_data import numeric

WATCH = {
    "profile_value_entry": "Reclaim a value edge and break the reclaim candle",
    "profile_retest_entry": "Close outside value and hold the retest",
    "profile_acceleration_entry": "Cross a low-volume node and break the 3m range",
    "profile_sweep_entry": "Reject a liquidity sweep and break the sweep candle",
}


def rows(scan):
    view = scan.get("profile_view") or {}
    review = scan.get("gamma_review") or {}
    profiles, comparisons = [], []
    for key, name in PAPER_TRACKS.items():
        profile = key in PROFILE_KINDS
        phase = (scan.get("families") or {}).get(key)
        if not phase and profile:
            phase = "Evaluation unavailable" if scan.get("profile_evaluation_error") else scan.get("profile_default")
        stage = (scan.get("stages") or {}).get(key) or {}
        signal = (view.get("signals") or {}).get(name) or {}
        direction = stage.get("direction") or signal.get("side")
        base = {"Strategy": name, "Scan": phase or "Not scanned",
                "Side": {1: "Long", -1: "Short"}.get(direction, "—")}
        if profile:
            reasons = scan.get(key+"_reasons") or []
            reason = reasons[0] if reasons else scan.get("profile_reason") or signal.get("reason")
            if not reason and scan.get("phase") != "evaluated":
                reason = WAITING.get(scan.get("phase"))
            reason = reason or WATCH[key]
            profiles.append({**base, "Confirmation / wait": reason, "Trigger": signal.get("trigger"),
                             "Entry": signal.get("entry"), "Stop": signal.get("stop"), "TP1": signal.get("tp1")})
        result = (review.get("tracks") or {}).get(key) or {}
        comparisons.append({**base, "Next strike": result.get("strike"), "GEX": {1:"+", -1:"−"}.get(result.get("sign")),
                            "Gap (pts)": result.get("gap"), "Next +GEX": result.get("wall"),
                            "Room (R)": result.get("room_r"),
                            "Note": review.get("issue") or result.get("note") or
                            ("—" if result else "No directional plan" if review else "Awaiting scan")})
    return profiles, comparisons


def panel(ctx):
    import streamlit as st

    if ctx.ticker not in ("SPX", "SPY", "QQQ"):
        return
    at, scan, fresh = None, None, False
    message = "Preview · No worker scan" if ctx.preview else "Waiting for a saved paper scan"
    if not ctx.preview and ctx.journal is not None:
        try:
            at, scan, fresh = latest(ctx.journal, ctx.ticker, ctx.now)
        except DB_ERRORS:
            message = "Worker scan unavailable"
    scan = scan or {}
    from rotation_view import panel as selection
    selection(ctx, at, scan, fresh)
    view = scan.get("profile_view") or {}
    review = scan.get("gamma_review") or {}
    with st.container(border=True):
        st.subheader("Volume profile & market structure")
        if at:
            state = "Latest scan" if fresh else "Historical scan · stale"
            message = f"{state} · {at.astimezone(ET):%b %d, %Y %H:%M:%S} ET · {scan.get('source') or 'Source unavailable'}"
        st.caption(f"{ctx.ticker} · {message} · Independent paper setups · A queued candidate still needs a fill")
        if ctx.ticker == "SPX":
            basis = numeric(view.get("basis"))
            st.caption(f"SPX via {view['instrument']} · Futures minus cash {basis:+.2f} pts"
                       if basis is not None and view.get("instrument") else "SPX · Waiting for ES/MES proxy and cash basis")
            if view.get("volume_source") and basis is not None:
                st.caption(f"Volume · {view['volume_source']} · {view.get('coverage')}")
            if view.get("fallback"):
                denied = all(str((scan.get("footprint") or {}).get(root, {}).get("price")).startswith(
                             ("Webull rejected the candle request", "Webull HTTP 403 · ")) for root in ("ES", "MES"))
                st.caption(("Webull rejected ES/MES · " if denied else "") + view["fallback"])
        if view.get("regime"):
            st.write(f"**{view['regime']}** · 5m trend {view.get('trend')} · 3m structure {view.get('structure_3m')}")
        for key in ("prior", "developing"):
            levels = view.get(key) or {}
            if all(numeric(levels.get(k)) is not None for k in ("val", "poc", "vah")):
                st.caption(f"{key.title()} · Value low {levels['val']:.2f} · Point of control {levels['poc']:.2f} · Value high {levels['vah']:.2f}")
        profiles, comparisons = rows(scan)
        st.dataframe(profiles, hide_index=True, width="stretch", column_config={
            "Confirmation / wait": st.column_config.TextColumn(width="large")})
        with st.expander(f"Gamma comparison · {len(PAPER_TRACKS)} paper strategies"):
            if review.get("regime"):
                st.caption(f"{review['regime']} GEX · {review['scope']} · Model {review['at']} ET · Cash {review['spot']:.2f}")
            else:
                st.caption(review.get("issue") or "Waiting for a verified ladder and paper scan")
            st.caption("Observation only. Gap starts at planned entry. Room is distance to the next positive level in units of initial stop risk.")
            st.dataframe(comparisons, hide_index=True, width="stretch")

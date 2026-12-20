"""Optional local read-only Streamlit rendering of sanitized benchmark summaries.
Do not put actual account details or unverified files on the public paper dashboard.
"""
def render_summary(summary):
    import streamlit as st
    if summary.get("mode") not in ("OFFLINE_MOCK","READ_ONLY","RESEARCH_ONLY"):
        st.warning("Report type unsupported");return
    st.caption("Topstep Lab · offline or read-only telemetry · no trading controls")
    st.write("Status: "+str(summary.get("status","unknown")))
    if summary["mode"]=="OFFLINE_MOCK":
        stages=("quote_validation_ms","prepare_ms","mock_lifecycle_ms")
        cols=st.columns(3)
        for col,stage in zip(cols,stages):
            v=summary.get(stage) or {}
            median=v.get("median")
            col.metric(stage.replace("_ms","").replace("_"," "),f"{median:.2f} ms" if median is not None else "—")
        st.dataframe([{k:r[k] for k in ("case","root","scenario","actual_state","passed")} for r in summary.get("cases",[])])
    elif summary["mode"]=="READ_ONLY":
        st.write("Practice hub confirmation:",bool(summary.get("account_verified")))
        st.write("Valid quotes:",summary.get("quotes",{}))
        st.write("Local decisions:",len(summary.get("local_decisions",[])))
    else:
        st.write("Research events:",len(summary.get("events",[])))

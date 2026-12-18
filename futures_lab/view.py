"""Read-only futures research dashboard; no broker or funded-account permissions."""
from .engine import STRATEGIES,BLOCKED,SPEC,VERSION,summarize
from .worker import KIND

def rows(j,root):
    return j.records(root,KIND,limit=60) if j else []

def render(j):
    import streamlit as st
    st.warning("PAPER ONLY · Real orders disabled. Independent strategy research books; do not add their P/L together as a portfolio.")
    st.caption("Futures rules are adapted hypotheses, not exact option-strategy parity. Regular NYSE hours only. Quote fills require same-contract fresh sized Schwab bid/ask; replay is an OHLC model.")
    root=st.segmented_control("Contract root",list(SPEC),default="MES",key="futures_lab_root") or "MES"
    data=rows(j,root)
    if not data:
        st.info("No verified futures sessions archived yet. The paper worker needs verified live futures data during regular US equity hours.")
        st.dataframe([{"Strategy":n,"Status":"Awaiting input"} for n in STRATEGIES],hide_index=True)
    else:
        scopes=[r["scope"] for r in data]
        day=st.selectbox("ET session",scopes,key="futures_lab_session")
        record=next(r for r in data if r["scope"]==day);s=record["payload"]
        cols=st.columns(4)
        cols[0].metric("Contract",s["contract"] or "Unverified")
        cols[1].metric("Closed bars",len(s["bars"]))
        cols[2].metric("Open research books",len(s["positions"]))
        cols[3].metric("Pending signals",len(s["pending"]))
        from .control import eastern
        from .evidence import movement
        st.caption(f"""Bars from {s.get("bar_source") or "unverified source"} · {s.get("quote_count",0)} distinct verified book samples""")
        st.dataframe([movement(s["bars"])],hide_index=True)
        st.caption(f"{s['status']} · Last worker record {eastern(record['origin'])} · {s['version']}")
        if s.get("quote"):
            q=s["quote"];st.write(f"Last recorded book: {q['bid']:.2f} / {q['ask']:.2f} · {eastern(q['at'])} (historical observation, not current quote)")
        if s["bars"]:
            import pandas as pd
            frame=pd.DataFrame(s["bars"]);frame["time"]=pd.to_datetime(frame["time"],utc=True).dt.tz_convert("America/New_York")
            st.line_chart(frame.set_index("time")[["close"]])
        st.subheader("Forward paper evidence")
        st.dataframe([dict(strategy=n,signals=s["evaluations"][n],open=n in s["positions"],**summarize(s["trades"][n])) for n in STRATEGIES],hide_index=True)
        st.write("Rejected evidence",s["rejections"])
        if s.get("replay"):
            r=s["replay"];st.subheader("Historical bar replay")
            st.caption(r["status"]+" · "+r.get("model","No valid bar coverage"))
            st.dataframe([dict(strategy=n,**v) for n,v in r["metrics"].items()],hide_index=True)
        else: st.info("Replay not yet completed. No inferred trades or returns.")
        st.subheader("Individual paper fills")
        st.dataframe([dict(strategy=n,**{k:eastern(v) if k in ("time","filled_at","exit_at","seen_at") else v for k,v in t.items()}) for n,ts in s["trades"].items() for t in ts],hide_index=True)
    with st.expander("Prerequisites and untested strategies"):
        st.dataframe([{"Study":k,"Blocked until":v} for k,v in BLOCKED.items()],hide_index=True)
    st.subheader("Prop firm execution")
    st.table([{"Firm":"Apex","Routing":"Alerts/analysis only"},{"Firm":"Tradeify","Routing":"Personal proprietary non-HFT bot subject to approval; no adapter enabled"},{"Firm":"Take Profit Trader","Routing":"Manual execution only"}])
def learning(j):
    import streamlit as st
    from .evidence import review
    review(j)
    with st.expander("Cross-asset learning and monitoring",expanded=True):
        st.caption("Evidence dashboard only. Research never promotes rules or activates real orders.")
        table=[]
        for root in SPEC:
            data=rows(j,root)
            for name in STRATEGIES:
                trades=[t for row in reversed(data) for t in row["payload"]["trades"].get(name,[])]
                signals=sum(row["payload"]["evaluations"].get(name,0) for row in data)
                table.append(dict(symbol=root,strategy=name,sessions=len(data),signals=signals,**summarize(trades),
                                  research_status="collecting" if len(trades)<30 else "review required"))
        st.dataframe(table,hide_index=True)
        if j:
            for sym in ("SPX","SPY","QQQ"):
                review=j.records(sym,"paper_learning_review",limit=1)
                if review:
                    p=review[0]["payload"]
                    st.write(f"{sym} existing options review · {review[0]['scope']} · {p.get('scan_count',0)} scans · {p.get('outcomes',{})}")
                else: st.caption(f"{sym}: no saved paper learning review.")
        st.caption("Compare forward fills separately from modeled replay; no automated parameter updates, no claim of predictive AI.")

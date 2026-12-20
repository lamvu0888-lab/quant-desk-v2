"""Read-only futures research dashboard; no broker or funded-account permissions."""
from .engine import STRATEGIES,BLOCKED,SPEC,VERSION,summarize
from .worker import KIND

def rows(j,root):
    return j.records(root,KIND,limit=60) if j else []

def trade_dates(j,root):
    # Pull dates only, then a single selected session. Avoid reloading up to
    # 60 days of minute candles and decision histories on every refresh.
    if not j: return []
    with j.connection() as db:
        dates=db.execute(j.sql("SELECT scope FROM qd25_observation WHERE symbol=? AND kind=? "
                               "ORDER BY scope DESC LIMIT 60"),(root,KIND)).fetchall()
    return [row[0] for row in dates]


def render(j):
    import streamlit as st
    from datetime import datetime, timezone
    from .sessions import HOURS, phase
    from .control import eastern, report
    from .evidence import movement
    from .engine import time_of
    now=datetime.now(timezone.utc)
    st.caption(f"Paper only · {HOURS}")
    # Optional sanitized development report; disabled unless configured.
    # Never expose private Practice account data on the public paper dashboard.
    import os,json
    report_path=os.environ.get("QD_TOPSTEP_OFFLINE_REPORT")
    if report_path:
        try:
            from pathlib import Path
            p=Path(report_path)
            if p.stat().st_size <= 1000000:
                topstep_report=json.loads(p.read_text(encoding="utf-8"))
                if topstep_report.get("mode")=="OFFLINE_MOCK" and topstep_report.get("actual_orders")==0:
                    with st.expander("Topstep local lab — offline validation",expanded=False):
                        from topstep_lab.telemetry_view import render_summary
                        render_summary(topstep_report)
        except Exception:
            st.caption("Topstep offline report unavailable.")

    st.write("Market schedule · "+phase(now))
    left,right=st.columns(2)
    root=left.segmented_control("Paper book",list(SPEC),default="MES",key="futures_lab_root") or "MES"
    dates=trade_dates(j,root)
    if not dates:
        st.info(f"{root} · No saved session yet. Waiting for a worker update.")
        return
    selected=right.selectbox("Trade date · ET",["Latest",*dates[1:]],
        format_func=lambda v: "Latest · "+dates[0] if v=="Latest" else v,key="futures_lab_session_"+root)
    day=dates[0] if selected=="Latest" else selected
    matches=j.records(root,KIND,scope=day,limit=1)
    if not matches:
        st.info("Waiting for the selected session.")
        return
    record=matches[0]
    s=record["payload"]
    st.caption(f"{s['contract'] or root} · {s['status']} · Updated {eastern(record['origin'])}")
    if s["positions"] and (not s.get("quote") or "unresolved" in s["status"]):
        st.error("Paper positions need reconciliation. No exit price assumed.")
    if day==dates[0] and phase(now)!="Closed" and (now-time_of(record["origin"])).total_seconds()>90:
        st.warning("Worker snapshot is stale. Check the feed and worker.")
    from .performance import cards, performance
    result=performance(root,s,now)
    st.html(cards(result,cumulative=False))
    st.caption("Session totals across independent strategy books. Trades may overlap. Estimated closing fees included.")
    if result.unrealized is None:
        st.warning("Session total awaits a verified mark or position reconciliation.")
    a,b,c,d=st.columns(4)
    a.metric("Signals",sum(s["evaluations"].values()))
    b.metric("Pending",len(s["pending"]))
    c.metric("Bars",len(s["bars"]))
    d.metric("Closed",sum(map(len,s["trades"].values())))
    if s.get("continuous_minutes",22)<22:
        st.caption(f'Warming up · {s["continuous_minutes"]}/22 consecutive minutes')
    elif s.get("anchor_complete") is False:
        st.caption("Partial history · Session-dependent strategies paused.")
    active=[row for row in report(s,result.marks) if row["Signals"] or row["Closed"] or row["Strategy"] in s["positions"]]
    if active:
        st.dataframe(active,hide_index=True,width="stretch")
    elif s["bars"] and s.get("continuous_minutes",22)>=22:
        st.caption("No qualifying signals recorded.")
    with st.expander("Chart and data quality"):
        st.caption(f'{len(s["bars"])} closed bars · {s.get("quote_count",0)} verified quotes · {s["version"]}')
        if s.get("quote_check"):
            st.caption("Quote check · "+s["quote_check"])
        if s.get("webull_check") and s.get("bar_source")!="Schwab":
            st.caption("Webull candles · "+s["webull_check"])
        if s.get("quote"):
            q=s["quote"]
            st.write(f"Recorded bid / ask · {q['bid']:.2f} / {q['ask']:.2f} · {eastern(q['at'])}")
        if s["bars"]:
            import pandas as pd
            frame=pd.DataFrame(s["bars"])
            frame["time"]=pd.to_datetime(frame["time"],utc=True).dt.tz_convert("America/New_York")
            st.line_chart(frame.set_index("time")[["close"]])
            st.dataframe([movement(s["bars"])],hide_index=True)
    with st.expander("All strategies, fills and rejections"):
        st.dataframe(report(s,result.marks),hide_index=True,width="stretch")
        if s["rejections"]:
            st.dataframe([{"Reason":k,"Count":v} for k,v in s["rejections"].items()],hide_index=True)
        fills=[dict(strategy=n,**{k:eastern(v) if k in ("time","filled_at","exit_at","seen_at") else v for k,v in t.items()})
               for n,ts in s["trades"].items() for t in ts]
        if fills: st.dataframe(fills,hide_index=True)
        st.dataframe([{"Study":k,"Blocked until":v} for k,v in BLOCKED.items()],hide_index=True)
    if s.get("replay"):
        with st.expander("Historical replay · modeled fills"):
            r=s["replay"]
            st.caption(r["status"]+" · "+r.get("model","No valid bar coverage"))
            if r["metrics"]: st.dataframe([dict(strategy=n,**v) for n,v in r["metrics"].items()],hide_index=True)


def learning(j, history=False):
    import streamlit as st
    from .evidence import review
    if not history:
        return review(j)
    with st.container():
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


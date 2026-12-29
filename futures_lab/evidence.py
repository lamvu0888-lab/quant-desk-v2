"""Descriptive paper evidence only. No threshold adjustments, signals or order methods."""
from collections import Counter
from statistics import mean
from .engine import SPEC, STRATEGIES, contiguous, time_of, summarize
from .worker import KIND
from .control import eastern, latency


def movement(bars):
    if len(bars)<22 or not contiguous(bars[-22:]):
        return {"Stage":"Insufficient continuous evidence"}
    prior, recent, current = bars[-21:-6], bars[-6:-1], bars[-1]
    def span(rows):
        return mean(x["high"]-x["low"] for x in rows)
    hi=max(x["high"] for x in recent)
    lo=min(x["low"] for x in recent)
    base=mean(x["volume"] for x in prior)
    volume=current["volume"]/base if base else None
    move=current["close"]-recent[0]["open"]
    bias="Up" if move>0 else "Down" if move<0 else "Flat"
    outside=not lo<=current["close"]<=hi
    if outside:
        stage="Confirmed expansion" if volume and volume>=1.5 else "Early expansion"
    elif (current["high"]>hi and current["close"]<hi) or (current["low"]<lo and current["close"]>lo):
        stage="Failed break / reversal watch"
    elif span(recent)<.7*span(prior):
        stage="Compression"
    elif abs(move)>2*span(prior):
        stage="Exhaustion watch" if volume is not None and volume<.7 else "Trend continuation"
    else:
        stage="Balance"
    return {"Stage":stage,"Six-bar direction":bias,"Change (points)":round(move,2),
            "Relative volume":round(volume,2) if volume is not None else None,
            "Prior five-bar high":hi,"Prior five-bar low":lo,"As of":eastern(current["time"])}


def missed(s):
    result=[]
    for event in s.get("decisions",[]):
        if event["state"]!="rejected":
            continue
        t=time_of(event["at"])
        bars=[b for b in s["bars"] if 60<=(time_of(b["time"])-t).total_seconds()<960]
        side=event["side"]
        row={"Time":eastern(event["at"]),"Strategy":event["name"],"Reason":event["reason"],
             "Score":event["score"],"MFE points":None,"MAE points":None}
        if len(bars)==15 and contiguous(bars):
            prices=[side*(b[k]-event["entry"]) for b in bars for k in ("high","low")]
            row.update({"MFE points":max(0,max(prices)),"MAE points":max(0,-min(prices))})
        result.append(row)
    return result


def review(j):
    import streamlit as st
    topics=["Daily Learning","Strategy Intelligence","Missed Opportunities","Research Lab",
            "Execution Intelligence","Market Replay","Risk Intelligence","Data Health"]
    topic=st.selectbox("Review evidence",topics,key="learning_evidence")
    symbol=st.radio("Learning market",["SPX","SPY","QQQ",*SPEC],horizontal=True,key="study_root")
    kind=KIND if symbol in SPEC else "paper_learning_review"
    from datetime import datetime, timezone
    from research_schedule import completed_date, deferred, research_allowed
    now=datetime.now(timezone.utc)
    allowed=research_allowed(now)
    if not allowed and (symbol in SPEC and topic not in ("Market Replay","Data Health")
                        or symbol not in SPEC and topic not in ("Daily Learning","Market Replay","Data Health","Missed Opportunities")):
        deferred(st)
        return
    records=j.records(symbol,kind,limit=30) if j else []
    records=[r for r in records if completed_date(r["scope"],now,futures=symbol in SPEC)]
    if not records:
        st.info(f"{symbol} · No saved sessions for this workspace mode.")
        return
    by_day={}
    for r in records:
        by_day.setdefault(r["scope"],r["payload"])
    day=st.selectbox("Review session (ET)",sorted(by_day,reverse=True),key="review_session_"+symbol)
    s=by_day[day]
    st.caption("Recorded evidence only · No parameter updates or execution permissions")
    if symbol not in SPEC:
        if topic in ("Daily Learning","Market Replay"):
            from paper_learning import render_report
            render_report(s)
        elif topic=="Missed Opportunities":
            for k,title in [("opportunity_windows","Target first"),("avoided_loss_windows","Stop first")]:
                st.write(title)
                rows=[{f:r.get(f) for f in ("time_et","setup","direction","score","gate","underlying_path")} for r in s.get(k,[])]
                if rows: st.dataframe(rows,hide_index=True)
                else: st.caption("No qualifying evidence.")
            st.caption("Underlying paths only. A target touch does not establish an executable option return.")
        elif topic=="Data Health":
            st.write("Saved scans",s["scan_count"])
            st.write("Coverage",s.get("backfill",{}))
        elif topic=="Execution Intelligence":
            st.info("Use Labs → Executor → Mock & costs for premium cost scenarios. Underlying replay cannot measure order latency.")
        else:
            totals=Counter((str(x.get("setup")),x.get("underlying_path")) for x in s.get("setups",[]))
            st.dataframe([{"Setup":k,"Underlying path":p,"Observations":n} for (k,p),n in totals.items()],hide_index=True)
            st.caption("Overlapping observations. Compare adverse paths and coverage before proposing a change.")
        return
    trades=s["trades"]
    if topic=="Daily Learning":
        st.write(s["status"])
        st.write(f'{len(s["bars"])} bars · {sum(s["evaluations"].values())} signals · {sum(map(len,trades.values()))} closed paper trades')
        st.write("Recorded rejections",s["rejections"])
        st.dataframe([movement(s["bars"])],hide_index=True)
        st.caption("Descriptive only. An expansion closes outside the previous five bars. Confirmation requires 1.5 times prior baseline volume. A return inside that range invalidates the break.")
    elif topic=="Missed Opportunities":
        rows=missed(s)
        st.caption("15 complete minutes following rejection, measured from signal reference. No hypothetical fills. Missing values indicate partial coverage.")
        if rows: st.dataframe(rows,hide_index=True)
        else: st.info("No recorded rejected decisions.")
    elif topic=="Market Replay":
        r=s.get("replay") or {}
        st.write(r.get("status","Awaiting replay"),r.get("model",""))
        st.dataframe([dict(strategy=k,**v) for k,v in r.get("metrics",{}).items()],hide_index=True)
    elif topic=="Execution Intelligence":
        st.caption("Signal observation to qualifying quote time. Includes sampling intervals.")
        st.dataframe([latency(s)],hide_index=True)
    elif topic=="Data Health":
        st.write(s["status"])
        st.write("Bars",len(s["bars"]),"Continuous",contiguous(s["bars"]) if s["bars"] else "Unknown")
        st.write("Accepted quote samples",s.get("quote_count",0))
        st.write("Provider", (s.get("quote") or {}).get("source","Missing"))
    else:
        st.dataframe([dict(strategy=k,**summarize(trades[k])) for k in STRATEGIES if trades[k]],hide_index=True)
        st.caption("Independent books. No validated promotion. Next test: compare observed delay and adverse excursion on held-out sessions.")
        if s["positions"]: st.warning(f'{len(s["positions"])} positions remain unresolved in this snapshot.')

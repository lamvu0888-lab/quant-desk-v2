"""Read-only reporting. Public queries expose only aggregate paper evidence."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from math import ceil
from .engine import SPEC, STRATEGIES, summarize, time_of
from .worker import KIND

ET = ZoneInfo("America/New_York")


def eastern(t):
    return time_of(t).astimezone(ET).strftime("%b %d · %H:%M:%S ET") if t else "—"


def latest(connect, root, day=None):
    if root not in SPEC:
        raise ValueError("unsupported root")
    with closing(connect()) as db:
        marker = "?" if isinstance(db, sqlite3.Connection) else "%s"
        args = [root, KIND]
        sql = f"SELECT scope,origin,payload FROM qd25_observation WHERE symbol={marker} AND kind={marker}"
        if day:
            sql += f" AND scope={marker}"
            args.append(day)
        row = db.execute(sql+" ORDER BY scope DESC LIMIT 1", args).fetchone()
    if not row:
        return None
    scope, at, raw = row
    s = json.loads(raw) if isinstance(raw, str) else raw
    if s["mode"] != "PAPER_ONLY" or s["real_trading"] is not False or scope != s["session"]:
        raise ValueError("unexpected session")
    return scope, at, s


def report(s, marks=None):
    result = []
    for name in STRATEGIES:
        trades = s["trades"][name]
        stats = summarize(trades)
        result.append({"Strategy": name, "Signals": s["evaluations"][name],
                       "Closed": len(trades), "Net ($)": stats["net"] if trades else None,
                       "Win %": stats["win_rate"], "Drawdown ($)": stats["max_drawdown"] if trades else None})
        if marks is not None:
            item=result[-1]
            item["Realized ($)"]=item.pop("Net ($)")
            value=marks.get(name,0)
            item["Unrealized ($)"]=None if value is None else value/100
            item["Session P/L ($)"]=None if value is None else round(stats["net"]+value/100,2)
    return result


def latency(s):
    xs = sorted(round((time_of(t["filled_at"])-time_of(t["seen_at"])).total_seconds()*1000)
                for ts in s["trades"].values() for t in ts if t.get("seen_at") and t.get("filled_at")
                and time_of(t["filled_at"]) >= time_of(t["seen_at"]))
    return {"Samples":len(xs), **{k:xs[ceil(len(xs)*p)-1] if xs else None
                                   for k,p in (("Median ms",.5),("P95 ms",.95),("P99 ms",.99),("Worst ms",1))}}


def public_book(connect, root):
    import streamlit as st
    st.subheader(root+" Paper Lab")
    from .sessions import HOURS, phase
    market=phase(datetime.now(timezone.utc))
    st.caption("Paper only · "+HOURS)
    st.write("Market schedule · "+market)
    try:
        record = latest(connect, root)
    except Exception:
        st.warning("Session journal unavailable. No P/L inferred.")
        return
    if not record:
        st.info("No recorded "+root+" session yet. Collection requires verified bars and quotes during market hours.")
        return
    day, at, s = record
    st.caption(f"Trade date {day} · Updated {eastern(at)} · Historical snapshot")
    if market!="Closed" and (datetime.now(timezone.utc)-time_of(at)).total_seconds()>90:
        st.warning("No recent session update. Check market hours and the worker before relying on this snapshot.")
    from .performance import prior_realized, performance, cards
    try:
        prior=prior_realized(connect,root,day)
    except Exception:
        prior=None
        st.warning("Prior history unavailable or unresolved. All-time P/L withheld.")
    result=performance(root,s,datetime.now(timezone.utc),prior)
    st.html(cards(result,cumulative=True))
    st.caption(f"{root} · All-time realized plus open P/L across independent strategies. "
               "Trades can overlap. Open P/L uses the recorded bid for longs and ask for shorts, net of estimated fees.")
    if result.unrealized is None:
        st.warning("Open and total P/L unavailable until positions and a fresh matching quote are verified.")
    elif s["positions"]:
        st.caption(f'{len(s["positions"])} open · Marked {eastern(s["quote"]["at"])}')
    a,b,c = st.columns(3)
    a.metric("Closed bars",len(s["bars"]))
    b.metric("Signals",sum(s["evaluations"].values()))
    c.metric("Closed trades",sum(map(len,s["trades"].values())))
    if not s["bars"]:
        st.warning("No verified bars in this session.")
    elif not s.get("quote"):
        st.info("No executable quote recorded in the latest snapshot.")
    elif s.get("continuous_minutes",22)<22 and market!="Closed":
        st.caption(f'Warming up · {s["continuous_minutes"]}/22 consecutive minutes')
    elif not any(s["evaluations"].values()):
        st.info("No qualifying signals recorded.")
    st.caption("Selected session · Independent strategy results")
    rows=report(s,result.marks)
    active=[r for r in rows if r["Signals"] or r["Closed"] or r["Strategy"] in result.marks]
    if active: st.dataframe(active,hide_index=True,width="stretch")
    with st.expander("All strategies"):
        st.dataframe(rows,hide_index=True,width="stretch")
    if s["rejections"]:
        st.subheader("Rejected setups")
        st.dataframe([{"Reason":k,"Count":v} for k,v in s["rejections"].items()
                      if k in ("daily loss","pending signal","existing position","session closed","feed blocked","risk/price gate","expired signal","stale/incomplete closed bars or cutoff")],hide_index=True)


def execution(j):
    import streamlit as st
    st.warning("External orders locked · No broker credentials or order controls here.")
    st.dataframe([{"Route":name,"Capability":state} for name,state in [
        ("Internal MES / MNQ","Independent paper books"),
        ("Local Executor","Options mock gateway · pairing required"),
        ("DXtrade XT","Read-only observer · local connection unverified"),
        ("Tradovate browser","Read-only diagnostics in Executor 2.0 · sign-in unverified"),
        ("Tradovate API","Access unverified · disabled"),
        ("Rithmic","Test entitlement unverified · disabled"),
        ("WealthCharts / Quantower / TradeSea","Research only")]],hide_index=True,width="stretch")
    st.subheader("Paper execution evidence")
    st.caption("Signal observation to qualifying quote timestamp. This includes polling intervals. No broker acknowledgment or order latency is inferred.")
    for root in SPEC:
        data=j.records(root,KIND,limit=1) if j else []
        if not data:
            st.info(root+" · No recorded session")
            continue
        r=data[0]
        s=r["payload"]
        st.write(f'{root} · {r["scope"]} · {s["status"]} · {eastern(r["origin"])}')
        st.dataframe([latency(s)],hide_index=True)
        if s["positions"] and (not s.get("quote") or "unresolved" in s["status"]):
            st.error("Reconcile open paper positions. No exit price assumed.")
        for field in ("positions","pending"):
            if s[field]:
                st.write(field.title())
                st.dataframe([{"Strategy":k,"Side":"Long" if v["side"]==1 else "Short",
                    "Score":v["score"],"Seen":eastern(v["seen_at"]),"Stop":v["stop"],"Target":v["target"]}
                    for k,v in s[field].items()],hide_index=True)

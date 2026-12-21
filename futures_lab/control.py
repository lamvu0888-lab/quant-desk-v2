"""Read-only reporting. Public queries expose only aggregate paper evidence."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from math import ceil
from .engine import SPEC, STRATEGIES, summarize, time_of
from .worker import KIND

ET = ZoneInfo("America/New_York")


def feed_caption(s):
    from paper_stream_guard import REASONS
    bars = s.get("bars") or []
    last = eastern(bars[-1]["time"]) if bars else "none"
    source = s.get("bar_source")
    source = source if source in ("Schwab", "Webull") else "unverified"
    detail = s.get("stream_reason")
    parts = [source, "Last completed candle " + last]
    if source != "Webull" and isinstance(detail, str) and detail in REASONS:
        parts.append(detail.replace("_", " "))
    status = s.get("status", "")
    if status.startswith("data blocked: "):
        reason = status.removeprefix("data blocked: ")
        safe = {"stale bars", "no completed bars", "contract mismatch", "unverified feed",
                "bar history revised or truncated", "rollover: no mixed histories",
                "invalid futures bar", "contract identity", "Schwab book unavailable"}
        parts.append(status if reason in safe else "data blocked")
    if s.get("anchor_complete") is False:
        parts.append("incomplete anchor")
    if not s.get("quote"):
        parts.append("quote unavailable")
    return " · ".join(parts)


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



def decision_latency(s):
    """Actual paper decision timestamps, not provider quote timestamps."""
    from collections import defaultdict
    from statistics import median
    samples=defaultdict(list)
    for t in [*s.get("positions",{}).values(), *(t for ts in s.get("trades",{}).values() for t in ts)]:
        value=t.get("signal_to_decision_ms")
        path=t.get("execution_path")
        if path in ("fast-250ms","scan-15s") and isinstance(value,int) and value>=0:
            samples[path].append(value)
    rows=[]
    for path,xs in sorted(samples.items()):
        xs.sort()
        rows.append({"Execution path":path,"Samples":len(xs),"Median ms":median(xs),
                     "P95 ms":xs[ceil(len(xs)*.95)-1],"Worst ms":xs[-1]})
    return rows


def _display_time(value):
    try:
        return eastern(value)
    except (TypeError, ValueError, OverflowError, OSError):
        return "—"


def _side(row):
    return {1: "LONG", -1: "SHORT"}.get(row.get("side"), "—")


def open_position_rows(s, marks, now):
    """One row per recorded strategy position. No stale quote is displayed as current."""
    rows = []
    for strategy, p in s["positions"].items():
        net = marks.get(strategy)
        quote = s.get("quote") or {}
        mark_price = quote.get("bid" if p.get("side") == 1 else "ask") if net is not None else None
        try:
            minutes = max(0, int((now - time_of(p["filled_at"])).total_seconds() // 60))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            minutes = None
        rows.append({
            "Strategy": strategy, "Contract": p.get("contract"), "Side": _side(p),
            "Qty": p.get("qty"), "Entry": p.get("fill"), "Current (exit side)": mark_price,
            "Stop": p.get("stop"), "Target": p.get("target"),
            "Unrealized P/L ($)": net / 100 if net is not None else None,
            "Opened (ET)": _display_time(p.get("filled_at")), "Held (min)": minutes,
            "Score": p.get("score"), "Fill source": p.get("fill_source"),
            "Status": "Open · marked" if net is not None else "Open · mark unavailable",
        })
    return rows


def pending_order_rows(s, now):
    """Pending signals are not orders or fills; show their recorded levels only."""
    rows = []
    for strategy, sig in s["pending"].items():
        deadline = None
        try:
            deadline = time_of(sig["seen_at"]) + timedelta(seconds=65)
            if s.get("closed"):
                deadline = min(deadline, time_of(s["closed"]) - timedelta(minutes=5))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            pass
        rows.append({
            "Strategy": strategy, "Contract": s.get("contract"), "Side": _side(sig),
            "Planned qty": 1, "Reference entry": sig.get("entry"), "Stop": sig.get("stop"),
            "Target": sig.get("target"), "Score": sig.get("score"),
            "Signal (ET)": _display_time(sig.get("seen_at")),
            "Expires (ET)": _display_time(deadline),
            "Status": "Expired · awaiting reconciliation" if deadline and now >= deadline else "Pending · unfilled",
            "Setup": sig.get("reason"),
        })
    return rows


def trade_history_rows(s):
    """Closed paper outcomes only; retain saved net P/L and actual fill timestamps."""
    trades = []
    for strategy, records in s["trades"].items():
        for t in records:
            try:
                order_key = time_of(t["exit_at"]).timestamp()
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                order_key = float("-inf")
            row = {
                "Strategy": strategy, "Contract": t.get("contract"), "Side": _side(t),
                "Qty": t.get("qty"), "Entry": t.get("fill"), "Exit": t.get("exit"),
                "Stop": t.get("stop"), "Target": t.get("target"), "Net P/L ($)": t.get("pnl"),
                "Opened (ET)": _display_time(t.get("filled_at")),
                "Closed (ET)": _display_time(t.get("exit_at")),
                "Exit reason": t.get("exit_reason"), "Score": t.get("score"),
            }
            trades.append((order_key, row))
    return [row for _, row in sorted(trades, key=lambda item: item[0], reverse=True)]


def history_dates(connect, root, limit=30):
    """Bounded, root-scoped list of recorded paper trade dates."""
    if root not in SPEC or not 1 <= limit <= 90:
        raise ValueError("invalid history scope")
    with closing(connect()) as db:
        marker = "?" if isinstance(db, sqlite3.Connection) else "%s"
        sql = (f"SELECT DISTINCT scope FROM qd25_observation WHERE symbol={marker} "
               f"AND kind={marker} ORDER BY scope DESC LIMIT {marker}")
        return [row[0] for row in db.execute(sql, (root, KIND, limit))]


def _render_positions(st, s, marks, now):
    st.subheader("Open positions")
    rows = open_position_rows(s, marks, now)
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    elif "unresolved" in s.get("status", ""):
        st.warning("Prior positions require reconciliation; no current open position is assumed.")
    else:
        st.caption("No open paper positions.")
    st.subheader("Pending orders")
    rows = pending_order_rows(s, now)
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption("No pending paper signals.")


def _render_history(st, connect, root, day, s):
    st.subheader("Trade history")
    try:
        days = history_dates(connect, root)
        chosen = st.selectbox("Trade date", days or [day], key=f"futures_history_{root}")
        record = latest(connect, root, chosen) if chosen != day else (day, None, s)
        history = trade_history_rows(record[2]) if record else []
    except Exception:
        st.warning("Trade history unavailable. No fills inferred.")
        return
    if history:
        st.dataframe(history, hide_index=True, width="stretch")
    else:
        st.caption("No closed paper trades for this date.")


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
        from .time_view import paper_panel
        paper_panel(connect,root)
        return
    day, at, s = record
    st.caption(feed_caption(s))
    st.caption(f"Trade date {day} · Updated {eastern(at)} · Historical snapshot")
    if market!="Closed" and (datetime.now(timezone.utc)-time_of(at)).total_seconds()>90:
        st.warning("No recent session update. Check market hours and the worker before relying on this snapshot.")
    from .performance import prior_realized, performance, cards
    try:
        prior=prior_realized(connect,root,day)
    except Exception:
        prior=None
        st.warning("Prior history unavailable or unresolved. All-time P/L withheld.")
    now=datetime.now(timezone.utc)
    result=performance(root,s,now,prior)
    st.html(cards(result,cumulative=True))
    st.caption(f"{root} · All-time realized plus open P/L across independent strategies. "
               "Trades can overlap. Open P/L uses the recorded bid for longs and ask for shorts, net of estimated fees.")
    if result.unrealized is None:
        st.warning("Open and total P/L unavailable until positions and a fresh matching quote are verified.")
    elif s["positions"]:
        st.caption(f'{len(s["positions"])} open · Marked {eastern(s["quote"]["at"])}')
    _render_positions(st, s, result.marks, now)
    a,b,c = st.columns(3)
    a.metric("Closed bars",len(s["bars"]))
    b.metric("Signals",sum(s["evaluations"].values()))
    c.metric("Closed trades",sum(map(len,s["trades"].values())))
    if not s["bars"]:
        st.warning("No verified bars in this session.")
    elif not s.get("quote"):
        st.info("No executable quote recorded in the latest snapshot.")
    elif s.get("status","").startswith("data blocked: "):
        st.warning("Candle feed blocked. Waiting for verified completed bars.")
    elif s.get("continuous_minutes",22)<22 and market!="Closed":
        st.caption(f'Warming up · {s["continuous_minutes"]}/22 consecutive minutes')
    elif not any(s["evaluations"].values()):
        st.info("No qualifying signals recorded.")
    with st.expander("Paper entry latency"):
        timing=decision_latency(s)
        if timing:st.dataframe(timing,hide_index=True,width="stretch")
        else:st.caption("Collecting measured signal-to-paper-decision timings.")
        st.caption("Excludes market-data detection time and dashboard refresh. Legacy records without actual decision timing are not inferred.")
    from .time_view import paper_panel
    paper_panel(connect,root)
    _render_history(st, connect, root, day, s)
    from .parity_view import panel
    panel(st,s)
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
        ("TopstepX / ProjectX","Local Practice observer · credentials and position stream unverified · no orders"),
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

"""Public Paper Trading entry only. No worker or terminal imports this view."""
from contextlib import closing
from datetime import date, datetime, timezone
import json
import sqlite3

from .control import (_render_positions, _render_history, latest, eastern, report,
                      decision_latency)
from .engine import SPEC, time_of
from .worker import KIND
from .performance import performance, realized


class HistoryError(ValueError):
    """Only fixed text and validated ISO dates may be shown publicly."""


def prior_realized(connect, root, day):
    """Sum verified earlier sessions. Never replace unreadable history with zero."""
    if root not in SPEC:
        raise ValueError("unsupported root")
    with closing(connect()) as db:
        sqlite = isinstance(db, sqlite3.Connection)
        marker = "?" if sqlite else "%s"
        # SQLite reads local text. For PostgreSQL project only accounting fields.
        # OFFSET 0 prevents flattening and repeated parsing of the large JSON text.
        where = f"symbol={marker} AND kind={marker} AND scope<{marker}"
        if sqlite:
            query = f"SELECT scope,payload FROM qd25_observation WHERE {where}"
        else:
            query = f"""SELECT scope,jsonb_build_object(
                'session',p->'session','real_trading',p->'real_trading','mode',p->'mode',
                'positions',p->'positions','trades',p->'trades','status',p->'status')
                FROM (SELECT scope,payload::jsonb AS p FROM qd25_observation
                      WHERE {where} OFFSET 0) AS sessions"""
        seen = set()
        total = 0
        for scope, raw in db.execute(query + " ORDER BY scope DESC", (root, KIND, day)):
            try:
                if date.fromisoformat(scope).isoformat() != scope:
                    raise ValueError
            except (TypeError, ValueError):
                raise HistoryError("A prior trade date is invalid.") from None
            if scope in seen:
                raise HistoryError(f"Duplicate session records for {scope}.")
            seen.add(scope)
            try:
                row = json.loads(raw) if isinstance(raw, str) else raw
                if (row["session"] != scope or row["real_trading"] is not False
                        or row["mode"] != "PAPER_ONLY" or not isinstance(row["positions"], dict)
                        or not isinstance(row["trades"], dict)
                        or any(not isinstance(v, list) for v in row["trades"].values())):
                    raise ValueError
                amount = realized(row["trades"])
            except (TypeError, KeyError, ValueError, OverflowError):
                raise HistoryError(f"Cannot verify the paper record for {scope}.") from None
            if row["positions"] or "unresolved" in str(row.get("status", "")).lower():
                raise HistoryError(f"Positions from {scope} need reconciliation.")
            total += amount
    return total


def cards(result, *, cumulative):
    from paper_pnl import _STYLE, _usd
    if cumulative and result.realized is not None:
        values = [("Total P/L", result.total), ("Realized P/L", result.realized),
                  ("Unrealized P/L", result.unrealized), ("Session realized", result.session)]
    else:
        net = None if result.unrealized is None else result.session + result.unrealized
        values = [("Session P/L", net), ("Session realized", result.session),
                  ("Unrealized P/L", result.unrealized), ("Open positions", len(result.marks))]
    cells="".join(f'<div>{name}{_usd(value) if name!="Open positions" else f"<b>{value}</b>"}</div>'
                  for name,value in values)
    return f'{_STYLE}<div class="qd-pl"><div class="numbers">{cells}</div></div>'


def snapshot_label(day, at, now, market):
    from .sessions import window
    if market == "Closed":
        return "Historical snapshot"
    if market == "Schedule unavailable":
        return "Schedule unavailable"
    current = window(now)
    if not current or day != current[0].isoformat():
        return "Historical snapshot"
    age = (now - time_of(at)).total_seconds()
    if age < 0:
        return "Update time ahead of clock"
    return "Current session" if age <= 90 else "Stale snapshot"


def _time_research(st, connect, root):
    # Do not start historical analytics in a live polling fragment just
    # because a collapsed section exists. The user opens the report explicitly.
    from .time_view import paper_panel
    from research_schedule import deferred, research_allowed, show_summary
    st.subheader("Performance by Time")
    if not research_allowed(datetime.now(timezone.utc)):
        deferred(st)
        show_summary(st, "futures_tod_paper_" + root)
        return
    if st.toggle("Show after-close time research", key="qd_tod_" + root):
        paper_panel(connect, root, heading=False)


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
        _time_research(st,connect,root)
        return
    day, at, s = record
    now = datetime.now(timezone.utc)
    label = snapshot_label(day, at, now, phase(now))
    st.caption(f"Trade date {day} · Updated {eastern(at)} · {label}")
    if market not in ("Closed", "Schedule unavailable") and label != "Current session":
        st.warning("No verified recent update for the current session. Check the worker and update time.")
    try:
        prior = prior_realized(connect, root, day)
    except HistoryError as exc:
        prior = None
        reason = str(exc)
    except Exception as exc:
        prior = None
        reason = ("History query timed out." if getattr(exc, "sqlstate", None) == "57014"
                  else "Could not read prior sessions.")
    result = performance(root, s, now, prior)
    st.html(cards(result, cumulative=True))
    if prior is None:
        st.caption(f"{root} · Session only · {reason} All-time P/L unavailable.")
    else:
        st.caption(f"{root} · All-time realized plus open P/L across independent strategies.")
    st.caption("Trades can overlap. Open P/L uses the recorded bid for longs and ask for shorts, net of estimated fees.")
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
    elif s.get("continuous_minutes",22)<22 and market!="Closed":
        st.caption(f'Warming up · {s["continuous_minutes"]}/22 consecutive minutes')
    elif not any(s["evaluations"].values()):
        st.info("No qualifying signals recorded.")
    with st.expander("Paper entry latency"):
        timing=decision_latency(s)
        if timing:st.dataframe(timing,hide_index=True,width="stretch")
        else:st.caption("Collecting measured signal-to-paper-decision timings.")
        st.caption("Excludes market-data detection time and dashboard refresh. Legacy records without actual decision timing are not inferred.")
    _time_research(st,connect,root)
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

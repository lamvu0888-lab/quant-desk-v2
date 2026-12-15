"""Read-only, per-browser chart matching. No order or signal producers."""
from datetime import timedelta
from hashlib import sha256
from statistics import fmean, pstdev
from time import monotonic

import streamlit as st

import chart_match_context as context
from chart_match import HORIZON, match
from market_session import rth_bounds, session_state
from market_warnings import SYMBOLS
from profile_context import cash_minutes
from terminal_data import time_or_none
from v3_provenance import display_plan, simulated_context
from warning_history import archived_sessions

MINUTE = timedelta(minutes=1)


def _history(ctx, live):
    """Cache only closed sessions, never a quote, live query or selection."""
    journal = ctx.journal
    # Journal instances are recycled frequently. Isolate by target without
    # retaining connection strings in Streamlit state.
    target = getattr(journal, "dsn", "") or str(getattr(journal, "path", id(journal)))
    scope = ctx.scope if live else '0 DTE'  # Replay the worker's scope even after today's contracts expire.
    key = (sha256(target.encode()).digest(), ctx.ticker, scope, str(ctx.session), live)
    old = st.session_state.get("_cm_history")
    if old and old[0] == key and ctx.now >= old[1] and monotonic() < old[2]:
        return old[3]
    sessions = archived_sessions(journal, ctx.ticker, ctx.now)
    if live:
        sessions = {day: row for day, row in sessions.items() if day < str(ctx.session)}
    if not sessions:
        return {}, {}, ""
    note = f"Options context · {scope}."
    try:
        signals = context.saved(journal, ctx.ticker, tuple(sessions), ctx.now, scope=scope)
    except Exception:
        # Historical option evidence is supplementary. A timeout or an older
        # journal schema must not turn missing observations into zero readings.
        signals = {}
        note = "Saved context unavailable. Only verified chart features can be compared."
    result = sessions, signals, note
    ttl = 90 if not signals or (not live and max(sessions) != str(ctx.session)) else 900
    st.session_state["_cm_history"] = (key, ctx.now, monotonic()+ttl, result)
    return result


def _wait(reason):
    return dict(mode="Unavailable", reason=reason)


def prepare(ctx, read, decision):
    if ctx.ticker not in SYMBOLS:
        return _wait("Choose SPX, SPY or QQQ.")
    if ctx.preview or ctx.paused or display_plan(decision):
        return _wait("Matching is off for paused and preview data.")
    if not ctx.journal:
        return _wait("Connect the Quant Desk journal to compare previous sessions.")
    live = session_state(ctx.now)["status"] == "OPEN"
    symbol = ctx.ticker
    day = str(ctx.session)
    if live:
        opened, closed = rth_bounds(day)
        if not opened <= ctx.now < closed:
            return _wait("Waiting for the current market session.")
        end = ctx.now.replace(second=0, microsecond=0)
        count = (end-opened)//MINUTE
        if count < 20:
            return _wait(f"Collecting the opening window · {count} of 20 completed minutes.")
        if (ctx.price_provider not in ("Schwab", "Webull") or simulated_context(ctx, read)
                or not read.get("bars_ready") or time_or_none(read.get("minute_close")) != end):
            return _wait("Waiting for the latest completed Schwab or Webull minute and a current quote.")
        rows = [bar for bar in cash_minutes(ctx, read) if opened <= time_or_none(bar["time_utc"]) < end]
        if len(rows) != count:
            return _wait(f"Need continuous {symbol} prices from the open. Verified {len(rows)} of {count} minutes.")
    try:
        sessions, signals, note = _history(ctx, live)
    except Exception:
        return _wait("Could not verify the session archive. Check journal access in Data Health.")
    if not sessions:
        return _wait(f"No complete earlier {symbol} sessions are available in the journal.")
    common = dict(symbol=symbol, sessions=sessions, contexts=signals, note=note,
                  days={d: len(bars) for d, (_, bars, _) in sessions.items()}, reason="")
    if live:
        try:
            features = context.live(ctx, read, decision)
        except Exception:
            features = {}
            common["note"] += " Live context unavailable. Showing verified chart features only."
        return dict(common, mode="Live", day=day, minute=count, rows=rows, context=features,
                    source=ctx.price_provider)
    # Never show the last session as a live read after a provider outage.
    day = max(sessions)
    source, rows, _ = sessions[day]
    return dict(common, mode="Replay", day=day, minute=min(246, len(rows)-HORIZON), source=source)


def _breakout(bars):
    """Compare the two public RobotTraders upside conditions on 1m closes."""
    if len(bars) < 36:
        return None
    close = [r["close"] for r in bars[-36:]]
    def upper(values):
        return fmean(values) + pstdev(values)
    crossed = close[-2] <= upper(close[:-1]) and close[-1] > upper(close[1:])
    return dict(crossed=crossed, trend=fmean(close[-10:]) > fmean(close[-30:]))


def evaluate(data, day, minute, interval):
    """Split replay at the requested close before any features are calculated."""
    session = data["sessions"]
    replay = data["mode"] == "Replay"
    if replay:
        source, rows, _ = session[day]
        context_now = data["contexts"].get(day, {}).get(minute, {})
    else:
        day, minute = data["day"], data["minute"]
        source, rows, context_now = data["source"], data["rows"], data["context"]
    cutoff = rth_bounds(day)[0] + minute*MINUTE
    prior = {d: (provider, bars) for d, (provider, bars, received) in session.items()
             if d < day and received <= cutoff}
    prefix = rows[:minute]
    result = match(data["symbol"], day, prefix, prior, interval=interval,
                   context=context_now, contexts=data["contexts"])
    result.update(source=source, note=data["note"])
    if not result.get("current"):
        return result
    current = result["current"]
    current["breakout"] = _breakout(prefix)
    for row in result["matches"]:
        row["breakout"] = _breakout(prior[row["day"]][1][:row["minute"]])
    # Optional replay reveal is computed strictly after ranking.
    if replay and minute + HORIZON <= len(rows):
        anchor = prefix[-1]["close"]
        current["forward"] = [100*(r["close"]/anchor-1) for r in rows[minute-1:minute+HORIZON]]
    return result


def setup_panel(result):
    """An independent diagnostic, never part of similarity or an entry trigger."""
    current = result["current"].get("breakout")
    with st.expander("Breakout comparison · 1m"):
        if current is None:
            st.info("The breakout comparison needs 36 completed one-minute bars.")
            return
        trend = "above" if current["trend"] else "at or below"
        cross = "crossed above" if current["crossed"] else "did not cross above"
        st.write(f"The last 1m close {cross} the upper band. The 10-bar average was {trend} the 30-bar average.")
        peers = [m["breakout"] for m in result["matches"] if m["breakout"] is not None]
        for filtered, label in ((False, "Upper band cross"), (True, "Cross with uptrend")):
            def passes(row):
                return row["crossed"] and (not filtered or row["trend"])
            sample = f"{sum(map(passes, peers))} of {len(peers)} prior matches" if peers else "No eligible prior matches"
            st.markdown(f"**{label}** · {'Present' if passes(current) else 'Absent'} · {sample}")
        st.caption("The upper band uses 35 one-minute closes plus one population standard deviation above their mean. "
                   "An uptrend requires the 10-bar average above the 30-bar average. "
                   "These [public entry conditions](https://github.com/RobotTraders/ChatGPT) are compared separately. "
                   "They do not affect the match score, paper signals or execution.")

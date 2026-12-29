"""Calendar gate for expensive, read-only dashboard research.

Live quotes, signals, fills, exit management, accounting and evidence capture
must not depend on this module. No providers or journal writes are used here.
"""
from datetime import date, datetime, timezone

from market_session import ET, rth_bounds, session_state
from futures_lab.sessions import bounds as futures_bounds, window as futures_window


def research_allowed(now=None):
    """Allow historical/combined research only outside both trading sessions.

    Use actual exchange sessions (including early closes and Globex overnight).
    A calendar failure is not permission to run research.
    """
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        if now.tzinfo is None or now.utcoffset() is None:
            return False
        cash = session_state(now)
        futures = futures_window(now)
        return cash["status"] == "CLOSED" and (futures is None or now >= futures[2])
    except Exception:
        return False


def completed_date(day, now, *, futures=False):
    """Never present today's incomplete research session as a completed report."""
    try:
        if now.tzinfo is None or now.utcoffset() is None:
            return False
        stamp = date.fromisoformat(str(day))
        times = futures_bounds(stamp) if futures else rth_bounds(stamp)
        return bool(times and times[1] <= now)
    except Exception:
        return False


def deferred(st):
    st.caption("Historical research calculations run only when both XNYS and MES/MNQ are closed (ET). "
               "Live paper positions, signals, fills and quotes continue normally.")


def save_summary(st, key, scope, rows, now):
    """Keep a small, visibly dated summary in this browser session only."""
    st.session_state["_qd_research_" + key] = {
        "scope": scope, "rows": rows,
        "asof": now.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S ET"),
    }


def show_summary(st, key):
    saved = st.session_state.get("_qd_research_" + key)
    if not saved:
        st.caption("No after-close calculation has been cached in this browser session. "
                   "Saved worker reports are still available in Daily learning / Session evidence.")
        return False
    st.caption(f"Last calculated {saved['asof']} · {saved['scope']} · not refreshed during trading.")
    st.dataframe(saved["rows"], hide_index=True, width="stretch")
    return True

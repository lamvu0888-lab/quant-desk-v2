"""Read-only Chart Match Breakout in Trade Plan. Never produce an entry intent."""
import streamlit as st

from chart_match_data import evaluate, prepare
from chart_match_strategy import NAME, assess, wait
from chart_match_view import _clock
from market_session import session_state
from v3_provenance import display_plan

SYMBOLS = ("SPX", "SPY", "QQQ")


def study(data, day, minute):
    replay = data["mode"] == "Replay"
    if replay:
        rows = data["sessions"][day][1][:minute]
    else:
        day, minute, rows = data["day"], data["minute"], data["rows"]
    one, three = (evaluate(data, day, minute, i) for i in (1,3))
    result = assess(day, rows, one, three)
    result.update(day=day, minute=minute, mode=data["mode"], source=one["source"],
                  note=one["note"], counts=[len(one["matches"]),len(three["matches"])])
    if replay and (path := one["current"].get("forward")):
        # The hidden replay outcome is attached only after the shadow rule has run.
        result["reveal"] = (path[5], path[15])
    return result


def _read(ctx, read, decision, managing, fresh_pair):
    if managing:
        return wait("Position management takes priority. No new breakout is evaluated.")
    if ctx.preview or getattr(ctx, "paused", False) or display_plan(decision):
        return wait("Matching is off for paused or illustrative inputs.")
    live = session_state(ctx.now)["status"] == "OPEN"
    if live and (not read.get("bars_ready") or ctx.price_provider not in ("Schwab","Webull")
                 or not fresh_pair(ctx,read)):
        return wait("Waiting for a verified cash close and a fresh matching quote.")
    # Match the dedicated workspace. Do not mix in an unrelated trade decision.
    context = {"futures_cvd": decision.get("futures_cvd")} if ctx.ticker == "SPX" else {}
    data = prepare(ctx, read if live else {}, context)
    if data["mode"] == "Unavailable":
        return wait(data["reason"])
    day, minute = data["day"], data["minute"]
    if data["mode"] == "Replay":
        with st.container(horizontal=True, vertical_alignment="bottom"):
            dates = list(data["days"])
            day = st.selectbox("Replay date", dates, index=dates.index(day),
                               key="breakout_day_"+ctx.ticker, width=174)
            last = data["days"][day]-15
            minute = st.selectbox("Replay close · ET", list(range(30,last+1)),
                                  format_func=_clock, index=min(246,last)-30,
                                  key=f"breakout_close_{ctx.ticker}_{day}", width=160)
    return study(data,day,minute)


def _open_matches(symbol, day, minute):
    st.session_state["desk_page"] = "Chart Matches"
    if day and minute:
        st.session_state["cm_from_plan"] = (symbol, day, minute)


def panel(ctx, read, decision, *, managing, fresh_pair):
    if ctx.ticker not in SYMBOLS:
        return None
    with st.container(border=True):
        st.subheader(NAME)
        st.caption(f"{ctx.ticker} · Shadow strategy · No paper orders or changes to the current plan")
        try:
            result = _read(ctx,read,decision,managing,fresh_pair)
        except Exception:
            # Optional study failures must not displace the plan or worker controls.
            result = wait("Chart evidence unavailable. Check Chart Matches or Data Health.")
        if result.get("mode"):
            st.caption(f"{result['mode']} · {result['day']} through {_clock(result['minute'])} ET · "
                       f"{result['source']} · {result['note']}")
        side = {1:" LONG",-1:" SHORT",0:""}[result["direction"]]
        prefix = "REPLAY · " if result.get("mode")=="Replay" else ""
        st.markdown(f"**{prefix}{result['status']}{side}** · {result['reason']}")
        if side:
            st.write(f"Close {result['close']:,.2f} · Breakout {result['trigger']:,.2f} · "
                     f"Invalidation {result['invalidation']:,.2f}")
        if "n" in result:
            one, three = result["counts"]
            st.caption(f"{one} matches on 1m · {three} on 3m · {result['n']} shared dates with a same-time comparison")
        if "reveal" in result and st.toggle("Show subsequent price change",
                key=f"breakout_outcome_{ctx.ticker}_{result['day']}_{result['minute']}"):
            five, fifteen = result["reveal"]
            st.write(f"Underlying after 5m {five:+.3f}% · after 15m {fifteen:+.3f}%")
        with st.expander("Breakout rules and evidence"):
            st.write("Use at least three prior sessions shared by both charts. At least two thirds must "
                     "move the same way at both 5 and 15 minutes on each chart. The median difference "
                     "from the same time on each date must also favor that direction in all four comparisons.")
            st.write("WATCH requires the last four completed 5m bars to trend the same way. "
                     "CONFIRMED requires the latest 1m close beyond the previous three one-minute "
                     "candles. A close at or through the opposite edge invalidates the setup. "
                     "The range is recalculated at each close.")
            if result.get("checks"):
                st.caption("Shared sessions · "+", ".join(result["days"]))
                st.dataframe([{"Chart": f"{r['interval']}m", "Horizon": f"+{r['horizon']}m",
                               "Higher":r["higher"], "Lower":r["lower"],
                               "Flat":result["n"]-r["higher"]-r["lower"],
                               "Median move":f"{r['median']:+.3f}%",
                               "Median difference":f"{r['difference']:+.3f} pp"}
                              for r in result["checks"]], hide_index=True, width="stretch")
            st.caption("The same dates are used across rows. Differences are in percentage points. "
                       "These are experimental thresholds and underlying moves. Option fills and fees are excluded.")
        selected = result if result.get("mode") == "Replay" else {}
        st.button("Open Chart Matches", key="trade_open_chart_matches", on_click=_open_matches,
                  args=(ctx.ticker,selected.get("day"),selected.get("minute")))
    return result

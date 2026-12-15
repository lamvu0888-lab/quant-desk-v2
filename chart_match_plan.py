"""Chart Match Breakout signals and independent paper results. Only the worker trades."""
import streamlit as st

from chart_match_data import evaluate, prepare
from chart_match_strategy import MAX_DEBIT, NAME, assess, wait
from chart_match_view import _clock
from market_session import session_state
from terminal_data import et_time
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
        # The hidden replay outcome is attached only after the breakout rule has run.
        result["reveal"] = (path[5], path[15])
    return result


def _read(ctx, read, decision, managing, fresh_pair):
    if managing:
        return wait("Managing the existing Chart Match paper position before evaluating another breakout.")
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


def _worker(ctx):
    import paper_scan_health as health

    try:
        scan = health.chart_match_status(ctx.journal, ctx.ticker, ctx.now)
    except (*health.DB_ERRORS, KeyError, TypeError):
        st.caption("Paper worker status unavailable. Check the paper ledger.")
        return
    family = scan["families"].get("chart_match") or {}
    if not scan.get("at") or not family:
        st.caption("No verified Chart Match worker scan for this ticker yet.")
    else:
        stamp = et_time(scan["at"])
        label = "Paper worker" if scan["recent"] else "Historical worker scan"
        source = f" · {scan['source']}" if scan.get("source") else ""
        st.write(f"**{label}** · {stamp}{source} · {family['phase']}")
        if not scan["recent"]:
            st.caption("Current scanning is unverified.")
        review = scan.get("chart_match_review")
        if not isinstance(review, dict):
            review = {}
        if signal := review.get("status"):
            direction = {1:" LONG", -1:" SHORT"}.get(review.get("direction"), "")
            count = f" · {review['n']} shared sessions" if "n" in review else ""
            st.caption(f"Worker signal · {signal}{direction}{count}")
        detail = [family.get("status"), review.get("reason"), *(family.get("blockers") or [])]
        if reasons := list(dict.fromkeys(item for item in detail if isinstance(item, str) and item and item != signal)):
            st.caption(" · ".join(reasons))
    if last := family.get("last_intent"):
        st.caption(f"Latest paper reservation · {et_time(last['queued_at'])} · {last['phase']}")
        if last.get("contract") and last.get("phase") == "filled":
            quantity = f"{last['quantity']} × " if last.get("quantity") else ""
            st.write(f"Paper fill · {quantity}{last['contract']} at ${last['entry_ask']:.2f} · "
                     f"{et_time(last['opened_at'])} · {last['position_state']}")
        elif last.get("blocker") and last["blocker"] not in (family.get("blockers") or []):
            st.caption(last["blocker"])


def _paper(ctx, positions, ledger_url):
    from contract_plan_view import position_panel

    if ctx.preview:
        st.caption("Preview only. Paper positions and worker results are hidden.")
        return
    if positions is None:
        st.write("**PAPER · Position status unavailable**")
    elif positions:
        for position in positions:
            action = "EXIT PENDING" if position.get("exit_qty") else "MANAGE"
            st.write(f"**PAPER · {action}** · {position.get('exit_reason') or position.get('exit_status') or 'Open'}")
            position_panel(position, ctx.now)
        if ledger_url:
            st.link_button("Open Chart Match paper ledger", ledger_url)
    else:
        st.write("**PAPER** · No open Chart Match position")
    if getattr(ctx, "journal", None):
        _worker(ctx)


def panel(ctx, read, decision, *, fresh_pair, positions=(), managing=False, ledger_url=None):
    if ctx.ticker not in SYMBOLS:
        return None
    with st.container(border=True):
        st.subheader(NAME)
        st.caption(f"{ctx.ticker} · Independent paper strategy · Simulated options only")
        _paper(ctx, positions, ledger_url)
        st.caption("Chart signal · Confirmation still requires worker risk checks and an executable option quote for a paper fill.")
        try:
            result = (wait("Waiting for the paper ledger to verify open positions.") if positions is None
                      else _read(ctx, read, decision, bool(positions) or managing, fresh_pair))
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
            from paper_engine import DAILY_STOP
            st.write(f"This independent book can simulate up to two contracts per entry, with a "
                     f"debit cap of USD {MAX_DEBIT:,} including fees and a daily loss halt at USD {abs(DAILY_STOP):,}. "
                     "The worker checks the live setup and quote. Replay cannot submit an entry.")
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

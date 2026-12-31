"""Market Warnings workspace. Never submits an order or changes a trading decision."""
from time import monotonic

import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from market_session import rth_bounds
from terminal_data import time_or_none
from market_warnings import SYMBOLS, level, project
from terminal_style import AMBER, BLUE, GRID, INK, MUTED, PANEL, RED, TEAL, VIOLET, plot
from warning_backtest import EVENT_MOVES, timeline
from warning_history import archive, backtest, movement, peers, recorded, replay_tape, summary


def _cache(ctx, slot, key, seconds, load):
    """Keep only the latest result per view in this browser session."""
    cache = st.session_state.setdefault("mw_results", {})
    identity = (ctx.ticker, ctx.preview, ctx.session, id(ctx.journal), key)
    old = cache.get(slot)
    if not old or identity != old[0] or monotonic()-old[1] > seconds:
        cache[slot] = identity, monotonic(), load()
    return cache[slot][2]


def _meters(s):
    items = []
    for name, color in (("Crash", RED), ("Rally", TEAL), ("Reversal", VIOLET), ("Expansion", AMBER)):
        value = s.get(name.lower())
        score = str(value) if value is not None else "—"
        status = level(value) if name in ("Crash", "Rally") else "Price only"
        items.append(f'''<section style="--meter:{color}"><div>{name} <span>{status}</span></div>
        <b>{score}</b> / 100<div class="track"><div style="width:{value or 0}%"></div></div></section>''')
    st.html('''<style>
    .mw-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:6px}
    .mw-grid section{background:#121e30;border:1px solid #314157;border-radius:10px;padding:13px 15px;color:#aabbcf;font-size:12px}
    .mw-grid section>div:first-child{display:flex;justify-content:space-between;flex-wrap:wrap;color:#ecf2ff;gap:4px;font-size:15px}
    .mw-grid section span{font-size:12px;align-self:center;color:var(--meter)}
    .mw-grid b{font-size:31px;color:var(--meter);font-variant-numeric:tabular-nums}
    .mw-grid .track{height:6px;background:#29384e;border-radius:8px;margin-top:5px}
    .mw-grid .track div{height:100%;border-radius:8px;background:var(--meter)}
    @media(max-width:820px){.mw-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
    </style><div class="mw-grid">'''+''.join(items)+'</div>')


def _chart(rows, threshold, key, events=()):
    if not rows:
        return
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.06, row_heights=[.45,.55])
    times = [r["time"] for r in rows]
    for field, color, idx in (("price", BLUE, 1), ("crash", RED, 2), ("rally", TEAL, 2),
                               ("reversal", VIOLET, 2), ("expansion", AMBER, 2)):
        fig.add_trace(go.Scatter(x=times, y=[r[field] for r in rows], mode="lines",
                                 name=field.title(), line=dict(color=color, width=1.7),
                                 visible="legendonly" if field in ("reversal","expansion") else True,
                                 hovertemplate="%{y:,.2f}" if idx==1 else "%{y:.0f}"), row=idx, col=1)
    for event in events:
        event_label = f"{event['move_pct']:g}% event"
        for field, label, marker in (("alert_et","warning","diamond-open"),("event_et",event_label,"circle")):
            t = event[field]
            if t in times:
                side = event["side"]
                fig.add_trace(go.Scatter(x=[t], y=[rows[times.index(t)]["price"]],
                              name=f"{side} {label}", marker=dict(size=10, symbol=marker,
                              color=RED if side=="Crash" else TEAL, line=dict(width=2)),
                              mode="markers", showlegend=False), row=1, col=1)
    fig.add_hline(y=threshold, line_dash="dot", line_color=MUTED, row=2, col=1)
    fig.update_layout(height=405, paper_bgcolor=PANEL, plot_bgcolor=PANEL, font=dict(color=INK,size=11),
                      margin=dict(t=12,r=12,b=35,l=10), hovermode="x unified",
                      legend=dict(orientation="h",y=1.02,yanchor="bottom"))
    fig.update_xaxes(type="category",tickmode="array",tickvals=times[::max(1,len(times)//6)],showgrid=False)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, automargin=True)
    fig.update_yaxes(range=[0,101],row=2,col=1)
    plot(fig,key)


def _timing(d):
    with st.container(border=True):
        st.subheader("Conditional dates · next 3 NYSE sessions")
        st.caption(f"Study window · {d['horizon']} · ET")
        if not d["available"]:
            st.info(d["reason"])
            return
        st.write(f"**{d['asof']} close · {d['reference']:,.2f}**  ·  {d['condition']}")
        if d["reason"]:
            st.caption(d["reason"])
        for col, side, factor in zip(st.columns(2), ("crash","rally"), (.98,1.02)):
            item = d[side]
            col.caption(f"{side.title()} · {'−' if side=='crash' else '+'}2% touch · {d['reference']*factor:,.2f}")
            col.markdown(f"**{item['window']}**")
            col.write(item["detail"])
            col.caption("First touches on days 1 / 2 / 3  ·  "+" / ".join(map(str,item["counts"])))
        st.caption(f"Schwab · {d['n']} completed daily bars · {d['matches']} similar periods out of "
                   f"{d['trials']} non-overlapping periods. The dates describe timing if a move occurs.")
        with st.expander("When does a date qualify?"):
            st.write("Each historical window uses the earlier five-session direction and compares the five-session "
                     "average range to its 20-session average. Each side counts its first high or low touching "
                     "the threshold. Both sides can hit. The baseline includes all periods.")
            st.write("A date needs 20 matches, 20 other periods, eight touches and a 95% Wilson lower bound "
                     "above the baseline frequency. Dates span the middle half of observed first touches. "
                     "This is an exploratory filter. There is no independent validation of date accuracy.")


def _context(ctx, signal):
    from warning_internals import internals
    st.subheader("Confirmation and conflicting evidence")
    if signal["mode"] == "Live" and signal["available"]:
        items = list(signal["context"])
        try:
            items.extend(internals(ctx))
        except Exception:
            st.caption("Additional market feeds are unavailable.")
        values = []
        for r in items:
            v = r["value"]
            tone = ("Unavailable" if v is None else "Context" if r["family"] in ("dealer","volatility","internals")
                    else "Up" if v>0 else "Down" if v<0 else "Mixed")
            values.append({"Source":r["name"], "Read":tone, "Evidence":r["detail"]})
        if values:
            st.dataframe(values, hide_index=True, width="stretch",
                         column_config={"Evidence":st.column_config.TextColumn(width="large")})
        else:
            st.caption("Waiting for synchronized market data.")
        if ctx.journal:
            try:
                scans = _cache(ctx,"peers",ctx.now.replace(second=0,microsecond=0),10,
                               lambda:peers(ctx.journal,ctx.now))
            except Exception:
                scans = []
            st.caption("Paper worker · same completed minute only · SPX and SPY overlap. Peer scores are displayed separately.")
            if scans:
                st.dataframe(scans,hide_index=True,width="stretch")
            else:
                st.caption("No matching worker observations yet.")
    else:
        st.caption("Live confirmations are off for historical, paused, preview or incomplete sessions. "
                   "Use Backtest to inspect recorded scans.")
    if not signal["available"]:
        return
    adjustments = signal["points"]
    st.caption("Price points · Crash {} / Rally {}   ·   Adjustments toward rally (+) or crash (−) · {}".format(
        signal["base_crash"],signal["base_rally"],
        " · ".join(f"{k.title()} {v:+.1f}" for k,v in adjustments.items()) or "No live adjustments"))
    st.dataframe([{"Driver":d["name"], "Max":d["weight"], "Crash":d["crash"], "Rally":d["rally"],
                   "Calculation":d["detail"]} for d in signal["drivers"]], width="stretch",hide_index=True)
    with st.expander("Scoring rules and limitations"):
        st.write("The first reading requires 15 consecutive completed minutes from the open. "
                 "A gap suspends scoring. Watch starts at 40, developing at 55, warning at 70 and critical at 85. "
                 "These are research thresholds. Scores are pressure points, not event probabilities.")
        st.write("Signed observations are averaged within each group. CVD can shift each side by up to six points, "
                 "options flow by five and structure by five. Missing groups add zero. "
                 "Gamma, IV, breadth and broader market conditions provide context. They do not add directional points. "
                 "The first 30 minutes exclude Tradytics from this study. Estimates based on candle direction are not footprint data.")
        st.write("The replay uses finalized bars and assumes availability at each minute close. It cannot reproduce "
                 "live receipt delays or missing dealer, order flow and volume observations.")


def _live(ctx, signal, rows):
    if not signal["available"]:
        return
    at = signal["time"]
    points = _cache(ctx,"curve",(signal["through"],ctx.price_provider,signal["price"]),30,
                    lambda:timeline(rows,ctx.session))
    st.subheader("Price and pressure · ET")
    if points:
        first = next((p for p in points if max(p["crash"],p["rally"]) >= 70),None)
        text = ("First price warning · "+first["time"]+" ET · "
                + ("Crash" if first["crash"]>first["rally"] else "Rally")) if first else "No price warning yet"
        st.caption(f"{text} · Through {at} ET · Dashed line at 70 · Price model only")
        _chart(points,70,"warnings_day")
    st.caption("Click a legend item to show or hide a series. The meters above include available live adjustments.")


def _research(ctx):
    if ctx.preview or ctx.paused or not ctx.journal or ctx.ticker not in SYMBOLS:
        st.info("Archived replay needs a connected live journal for SPX, SPY or QQQ. Preview never reads live records.")
        return
    sessions = _cache(ctx,"archive",None,600,lambda:archive(ctx.journal,ctx.ticker,ctx.now))
    if not sessions:
        st.info("No complete archived one-minute sessions available for this ticker.")
        return
    st.subheader("Intraday replay · price only")
    st.caption("Compare the same first warning per direction per day across three move sizes. "
               "A crash measures a 1m close below the earlier session high. A rally measures it above "
               "the earlier low. Both start with the opening price.")
    with st.container(horizontal=True):
        threshold = st.selectbox("Warning score", [55,70,85], index=1,key="mw_threshold")
        rule = st.selectbox("Trigger",["First crossing","2 of 3 minutes"],key="mw_rule")
    comparison = _cache(ctx,"scores",(tuple(sessions),threshold,rule,EVENT_MOVES),600,
                        lambda:backtest(sessions,threshold,rule=="2 of 3 minutes",compare_moves=True))
    st.dataframe(summary(comparison),hide_index=True,width="stretch")
    st.caption("Early means before the first qualifying close, even if the move was already underway. A same-minute signal counts as late. "
               "False alarm means the event never occurred that day. Quiet means neither occurred.")
    st.caption("Each move size uses the same sessions. A 2% move also passes both smaller thresholds. "
               "Changing the move size only changes replay labels. Live scores and the three-session date study stay unchanged.")
    move = st.selectbox("Move for session details", EVENT_MOVES, format_func=lambda v:f"{v:g}%", key="mw_move")
    rows = [r for r in comparison if r["move_pct"] == move]
    st.dataframe([{"Day":r["session"],"Side":r["side"],"Result":r["outcome"],"Alert ET":r["alert_et"],
                   "Event ET":r["event_et"],"Lead min":r["lead_minutes"],"Peak":r["peak_score"],
                   "Max move %":r["max_move_pct"],"1% in 30m":r["hit_30m"],"1.5% in 60m":r["hit_60m"],
                   "Source":r["source"]} for r in rows],hide_index=True,width="stretch")
    st.caption("Max move is the largest subsequent excursion in the warning direction from the alert close. "
               "30m and 60m use later highs or lows and require a full window. Blank means unavailable. "
               "Up to 15 complete sessions, one source per day, Schwab preferred. Archives lack volume, so the anchor is time-weighted.")
    day = st.selectbox("Inspect a session",list(sessions),key="mw_day_"+ctx.ticker)
    points = _cache(ctx,"replay",day,600,lambda:replay_tape(sessions,day))
    events = [r for r in rows if r["session"]==day]
    st.caption(f"On the price chart · Open diamond = first warning · Filled dot = first {move:g}% event. "
               "Events before the chart starts appear in the table only.")
    _chart(points,threshold,"warnings_replay",events)
    with st.expander("Minute-by-minute price scores"):
        st.dataframe(points,hide_index=True,width="stretch")
    with st.expander("Recorded worker and Movement Intelligence scans",key="mw_saved",on_change="rerun") as panel:
        if panel.open:
            actual = _cache(ctx,"observed",day,600,lambda:recorded(ctx.journal,ctx.ticker,day,ctx.now))
            if actual:
                st.caption("Worker observations · recorded after the strategy scan, including available adjustments")
                st.dataframe(actual,hide_index=True,width="stretch")
            else:
                st.caption("No recorded warning scores on this date. The chart above is a reconstruction.")
            prior = _cache(ctx,"movement",day,600,lambda:movement(ctx.journal,ctx.ticker,day,ctx.now))
            if prior:
                st.caption("Saved Movement Intelligence · original observation times and scopes. "
                           "Missing inputs stay blank. These observations do not change the price replay.")
                for e in events:
                    if e["alert_et"]:
                        scan = next((r for r in prior if r["Scan ET"][:5]==e["alert_et"]), None)
                        if scan:
                            st.write(f"{e['side']} replay at {e['alert_et']} ET · Recorded {scan['Movement']} "
                                     f"at {scan['Scan ET']} ET · {scan['Source']} · {scan['Scope']}")
                st.dataframe(prior,hide_index=True,width="stretch")
            else:
                st.caption("No verified movement snapshots for this date.")


def render(ctx, read, decision):
    signal, rows, daily = project(ctx,read,decision)
    stamp = signal["session"] + (f" · {signal['time']} ET" if signal["time"] else "")
    st.caption(f"{ctx.ticker} · {signal['mode']} · {stamp} · {ctx.scope} · Research only · Scores are not probabilities")
    structure = signal.get("structure")
    if structure:
        scope = "Last session" if signal["mode"].startswith("Historical") else "Session"
        st.subheader(f"{scope} · {structure['trend']} · {structure['phase']}")
        st.caption(f"Since {structure['since']} ET · Reviewed at {structure['at']} ET · {structure['spans']}")
        st.write(structure["session"])
        if structure["watch"]:
            st.info("Early watch · " + structure["watch"])
    if daily.get("backdrop"):
        st.write(daily["backdrop"])
        st.caption(daily["levels"])
    with st.expander("How the session trend changes"):
        st.write("The first 15 minutes set the opening range. The trend needs agreement "
                 "at two five-minute checks, including the session mean and, when available, "
                 "a 30- or 60-minute move. Conflicting evidence puts a trend under review. "
                 "A reversal passes through neutral. Daily returns provide separate context.")
        st.caption("Early watches flag a narrowing five-minute range near an unbroken level. "
                   "A touch, a break of the opposite edge, or the next checkpoint ends the watch. "
                   "Reviewed on completed minutes. No trade or alert is sent.")
    st.markdown("**Short-term pressure · completed moves**")
    _meters(signal)
    if not signal["available"]:
        st.info(signal["reason"])
    else:
        st.write(f"**{signal['pattern']}** · {signal['price']:,.2f} · {signal['anchor_label']} {signal['anchor']:,.2f}")
        opened, _ = rth_bounds(ctx.session)
        current = [r for r in rows if time_or_none(r["time_utc"]) >= opened]
        hi = max(r["high"] for r in current)
        lo = min(r["low"] for r in current)
        st.caption(f"From session high {signal['price']/hi-1:+.2%} · From low {signal['price']/lo-1:+.2%} · "
                   f"2% below high {hi*.98:,.2f} · 2% above low {lo*1.02:,.2f}")
    _timing(daily)
    section = st.segmented_control("Analysis", ["Evidence","Intraday chart","Backtest"], default="Evidence",key="mw_section")
    if section == "Backtest":
        try:
            _research(ctx)
        except Exception:
            st.warning("This journal read could not be verified. Live pressure and daily timing remain separate.")
    elif section == "Intraday chart":
        _live(ctx,signal,rows)
    else:
        _context(ctx,signal)

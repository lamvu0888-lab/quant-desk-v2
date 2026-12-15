"""Read-only chart comparisons for the Quant Desk workspace."""
from statistics import median

import plotly.graph_objects as go
import streamlit as st

from terminal_style import BLUE, TEAL, VIOLET, kpis, plot, style_chart

_FACTORS = {
    "regime": "5m trend efficiency", "ema": "EMA 9 vs 21", "vwap": "Price vs VWAP",
    "profile": "Price vs value area", "cvd": "Estimated CVD pressure",
    "flow": "Options flow", "gamma": "Dealer GEX",
}


def _clock(minutes):
    hour, minute = divmod(570 + int(minutes), 60)
    return f"{hour:02}:{minute:02}"


def _pct(value):
    return f"{value:+.3f}%" if value else "0.000%"


def _reading(key, v):
    if v is None:
        return "Unavailable"
    if key in ("cvd", "flow", "regime"):
        return f"{v:+.2f}"
    if key == "gamma":
        return "Positive" if v > 0 else "Negative" if v < 0 else "Zero"
    return "Above" if v > 0 else "Below" if v < 0 else "Inside" if key == "profile" else "At"


def _context(current, selected, matches):
    prior = selected["features"] if selected else {}
    rows = []
    for key, label in _FACTORS.items():
        count = sum(key in m["shared"] for m in matches)
        rows.append({"Factor": label, "Reference": _reading(key, current["features"].get(key)),
                     "Selected match": _reading(key, prior.get(key)), "Compared": f"{count} / {len(matches)}"})
    st.markdown("#### Market context")
    st.dataframe(rows, hide_index=True, width="stretch")
    st.caption("Compared counts matches that share this input with the reference. Signed values run from −1 to +1. "
               "CVD is an estimate, using futures for SPX. GEX describes exposure. Its sign does not predict direction.")
    st.caption("The options flow comparison uses signed pressure. Depending on the recording, it can use "
               "one-minute bins, five-minute bins or a blend. Older sessions may lack volume or dealer data.")


def _shape(row, interval):
    """Locate each completed close relative to the minute used to measure outcomes."""
    length = len(row["path"])
    return [(i-length+1)*interval - row["minute"] % interval for i in range(length)]


def _figure(current, matches, selected, interval, *, after=False, reveal=False):
    fig = go.Figure()
    style_chart(fig, height=285, hover="closest")
    field = "forward" if after else "path"
    x = list(range(16)) if after else _shape(current, interval)
    value = "%{y:+.3f}%" if after else "%{y:.2f} σ"

    def add(label, path, color, width, *, faint=False, dash="solid"):
        fig.add_trace(go.Scatter(x=x, y=path, name=label, mode="lines",
                                 line=dict(color=color, width=width, dash=dash),
                                 opacity=.32 if faint else 1, showlegend=not faint,
                                 hovertemplate=f"{label} · %{{x}} min<br>{value}<extra></extra>"))

    for m in matches:
        if m is not selected:
            add(m["day"], m[field], BLUE, 1.25, faint=True)
    if after and len(matches) > 1:
        add("Median", [median(v) for v in zip(*(m[field] for m in matches))], VIOLET, 2, dash="dot")
    if selected:
        add(selected["day"], selected[field], BLUE, 2.4)
    if not after or reveal:
        add("Replay outcome" if after else "Reference", current[field], TEAL, 2.8)
    fig.update_yaxes(automargin=True, ticksuffix="%" if after else " σ", nticks=6)
    fig.update_xaxes(showgrid=False, ticksuffix="m", dtick=5 if after or interval == 1 else 6,
                     tick0=x[-1] if not after else 0, automargin=True)
    fig.update_layout(margin=dict(l=8, r=16, b=48, t=12), legend=dict(y=-.20, font_size=11))
    return fig


def _outcomes(matches, baseline):
    rows = []
    for minutes in (5, 15):
        for group, label in ((matches, "Matched"), (baseline, "Same time")):
            values = [m["forward"][minutes] for m in group]
            rows.append({"Window": f"+{minutes}m", "Sample": label, "Sessions": len(values),
                         "Higher": sum(v > 0 for v in values), "Lower": sum(v < 0 for v in values),
                         "Flat": values.count(0), "Median": _pct(median(values)) if values else "—",
                         "Low": _pct(min(values)) if values else "—", "High": _pct(max(values)) if values else "—"})
    return rows


def _summary(matches, eligible):
    best = matches[0]
    cards = [("Matched sessions", f"{len(matches)} / {eligible}", "One window per prior day", ""),
             ("Top similarity", f"{best['score']:.1f} / 100", f"Shape correlation {best['corr']:.3f}", "")]
    for minutes in (5, 15):
        values = [m["forward"][minutes] for m in matches]
        above, below = sum(v > 0 for v in values), sum(v < 0 for v in values)
        cards.append((f"Median after {minutes}m", _pct(median(values)),
                      f"{above} higher · {below} lower · {values.count(0)} flat", ""))
    kpis(cards, small=True)


def _comparison(matches, baseline):
    changes = [m["forward"][15] for m in matches]
    higher = sum(v > 0 for v in changes)
    lower = sum(v < 0 for v in changes)
    if higher == lower:
        if len(matches) == 1:
            return "The only match finished unchanged after 15 minutes."
        return (f"After 15 minutes, {higher} matches finished higher, {lower} lower "
                f"and {changes.count(0)} unchanged.")
    sign = 1 if higher > lower else -1
    direction = "higher" if sign == 1 else "lower"
    count = sum(m["forward"][15]*sign > 0 for m in baseline)
    subject = "the only match" if len(matches) == 1 else f"{max(higher, lower)} of {len(matches)} matches"
    comparison = (f", versus {count} of {len(baseline)} at the same time of day." if baseline else
                  ". No prior day has a full 15 minutes remaining at the reference time.")
    return f"After 15 minutes, {subject} finished {direction}" + comparison


def _details(current, matches, selected, baseline):
    st.markdown("#### What happened next")
    st.dataframe(_outcomes(matches, baseline), hide_index=True, width="stretch")
    st.caption(f"Same time uses prior days at {_clock(current['minute'])} ET without a shape filter. "
               "Low and high are endpoint returns. These are underlying changes before costs, with no simulated options fills.")
    _context(current, selected, matches)
    with st.expander("All matches and scoring"):
        st.dataframe([{"Date": m["day"], "Close ET": _clock(m["minute"]), "Source": m["source"],
                       "Score": round(m["score"], 1), "Correlation": round(m["corr"], 3),
                       "Factors": f"{len(m['shared'])} / {len(_FACTORS)}",
                       "+5m": _pct(m["forward"][5]), "+15m": _pct(m["forward"][15])} for m in matches],
                     hide_index=True, width="stretch")
        st.write("Each day contributes at most one match within 30 minutes of the reference time. "
                 "Closes are centered and scaled by their own standard deviation. "
                 "Shape correlation must reach 0.70. Correlation contributes up to 70 points, "
                 "time proximity up to 10, and similarity across seven context factors up to 20. "
                 "Missing factors earn no points. Subsequent prices never affect the ranking.")
        st.caption("Historical charts use completed bars. Recorded context can arrive during the minute after a bar closes. "
                   "Historical data cannot establish the price or timing of a live fill.")


def render(ctx, read, decision):
    selected = st.session_state.pop("cm_from_plan", None)
    if ctx.ticker not in ("SPX", "SPY", "QQQ"):
        st.info("Select SPX, SPY or QQQ to compare chart patterns.")
        return
    if ctx.preview or ctx.paused:
        st.info("Chart matching needs a live connection. Preview and paused views skip journal reads.")
        return
    from chart_match_data import evaluate, prepare
    data = prepare(ctx, read, decision)
    if data["mode"] == "Unavailable":
        st.info(data["reason"])
        return
    replay = data["mode"] == "Replay"
    day, minute = data["day"], data["minute"]
    symbol = data["symbol"]
    if replay and selected and selected[0] == symbol and 30 <= selected[2] <= data["days"].get(selected[1], 0)-15:
        _, day, minute = selected
    with st.container(horizontal=True, vertical_alignment="bottom"):
        bars = st.segmented_control("Bar interval", ["1m", "3m"], default="1m", key="cm_interval") or "1m"
        interval = 3 if bars == "3m" else 1
        if replay:
            dates = list(data["days"])
            day = st.selectbox("Replay session", dates, index=dates.index(day), key="cm_day_"+symbol, width=168)
            first = 30 if interval == 3 else 20
            end = data["days"][day]
            if end < first:
                st.info("This session has too few completed bars.")
                return
            minute = st.selectbox("Replay close · ET", list(range(first, end+1)),
                                  index=max(0, min(minute, end-15) - first), format_func=_clock,
                                  key=f"cm_time_{symbol}_{day}_{interval}", width=154)
    result = evaluate(data, day, minute, interval)
    src = result.get("source") or data["source"]
    st.caption(f"{symbol} · {data['mode']} · {day} through {_clock(minute)} ET · {src} · Research only")
    if result.get("note"):
        st.caption(result["note"])
    if not result.get("current"):
        st.info(result["reason"])
        return result
    current, matches = result["current"], result["matches"]
    if minute % interval:
        st.caption(f"The last completed 3m candle closed at {_clock(minute-minute%interval)} ET. "
                   f"The comparison uses the {_clock(minute)} ET price for subsequent returns.")
    if not matches:
        st.info(result.get("reason") or "No earlier chart passed the matching criteria.")
        plot(_figure(current, [], None, interval), "cm_shape")
        _context(current, None, [])
        return result

    _summary(matches, result["eligible"])
    st.write(_comparison(matches, result["baseline"]))
    st.caption("Similarity describes chart resemblance. Small samples do not establish the chance of profit.")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        labels = {m["day"]: f"{m['day']} · {_clock(m['minute'])} ET · {m['score']:.1f} pts" for m in matches}
        pick = st.selectbox("Highlight a match", ["Top match", *labels], format_func=lambda d: labels.get(d, d),
                            key=f"cm_highlight_{symbol}_{day}_{interval}", width=302)
        selected = next((m for m in matches if m["day"] == pick), matches[0])
        reveal = replay and current.get("forward") is not None and st.toggle(
            "Reveal replay outcome", key=f"cm_reveal_{symbol}_{day}_{minute}_{interval}")
    st.caption(f"Selected · {labels[selected['day']]} · {selected['source']} · "
               f"{len(selected['shared'])} of {len(_FACTORS)} factors compared")
    left, right = st.columns(2)
    with left:
        st.markdown("**Price shape before the match**")
        plot(_figure(current, matches, selected, interval), "cm_shape")
        st.caption(f"{len(current['path'])} completed {bars} closes · σ measures distance from each window’s mean.")
    with right:
        st.markdown("**Next 15 minutes**")
        plot(_figure(current, matches, selected, interval, after=True, reveal=reveal), "cm_outcome")
        st.caption("Change from the matched close. Faint lines show the other matches." if not reveal else
                   f"Replay outcome · +5m {_pct(current['forward'][5])} · +15m {_pct(current['forward'][15])}")
    _details(current, matches, selected, result["baseline"])
    return result

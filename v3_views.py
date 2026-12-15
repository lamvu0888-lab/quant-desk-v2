"""Movement, research and contract workspaces. Read-only in Streamlit."""
from collections import Counter
from datetime import timedelta
import hashlib

import numpy as np
import plotly.graph_objects as go
import streamlit as st

from market_session import ET, active_session, calendar, rth_bounds
from option_quotes import option_rows, quote_status
from terminal_data import eastern_display, et_time, positive, time_or_none
from terminal_style import style_chart
from stable_plot import render_plot
from v3_options import YEAR, contract_spec, greeks, scenario, timeline
from v3_provenance import display_only
from session_diagnostics import public_wait_counts, reason_category


def movement_panel(ctx, plan, read=None):
    from movement_command import render
    render(ctx, plan, read)
    import os
    if os.getenv("TRADYTICS_RESEARCH_ENABLED") == "1":
        try:
            from tradytics_panel import panel
            panel(ctx, plan)
        except Exception:
            st.caption("Optional movement research unavailable.")



def detector_comparison(reports, ticker, horizon):
    """Headline uses the most recent session, including a session with no eligible observations."""
    relevant = [r for r in reports if ticker in r.get("payload", {})
                and not any(display_only(item) for item in (r, r["payload"], r["payload"][ticker]))]
    if not relevant:
        return None
    report = max(relevant, key=lambda r: r["scope"])
    ticker_report = report["payload"][ticker]
    horizon_data = next((h for h in ticker_report.get("horizons", ()) if h.get("horizon") == horizon), {})
    counts = horizon_data.get("outcomes", {})
    comparable = sum(counts.get(k, 0) for k in ("up", "down", "neither"))
    directional = counts.get("up", 0) + counts.get("down", 0)
    rows = []
    comparisons = horizon_data.get("comparison", {})
    for key, label in (("v3_ignition", "V3 ignition or expansion"), ("baseline_move_watch", "V2 movement watch")):
        metrics = comparisons.get(key)
        if metrics:
            rows.append({"name":label, "signals":metrics["warning_origins"], "correct":metrics["correct"],
                         "precision":metrics.get("precision"), "recall":metrics.get("recall"),
                         "lead":metrics.get("median_seconds_to_touch")})
    return {"session":report["scope"], "config":report["payload"].get("research_config") or {},
            "scans":ticker_report.get("recorded", 0),
            "comparable":comparable, "directional":directional, "ambiguous":counts.get("ambiguous", 0), "rows":rows}


def _forward_summary(ticker, day, result):
    st.write(f"{ticker} · {day} ET · {result['status']}")
    if "test_start" in result:
        st.caption(f"Frozen at {et_time(result.get('frozen_at'))} · "
                   f"test {result['test_start']} through {result['test_end']} ET · "
                   f"{result['session_coverage']}/{result['minimum_sessions']} sessions · "
                   f"{result['matched_windows']} nonoverlapping windows.")
    elif "development" in result:
        dev = result["development"]
        st.caption(f"Development evidence: {dev['sessions']}/{result['minimum_sessions']} sessions "
                   f"and {dev['windows']}/{result['minimum_windows']} nonoverlapping windows.")
    if "paired_interval95" in result:
        low, high = result["paired_interval95"]
        st.caption(f"Five-minute directional F1 · current {result['baseline_f1']:.1%}, "
                   f"test {result['candidate_f1']:.1%} · paired interval {low:+.1%} to {high:+.1%}.")


def completed_review_day(now):
    """For an active session, use the preceding closed day, not a partial replay."""
    day = active_session(now)
    return str(calendar().previous_session(str(day)).date() if now < rth_bounds(day)[1] else day)


@st.cache_data(ttl=45, max_entries=32, show_spinner=False)
def _trade_learning_rows(ticker, day, identity, _journal):
    out = {}
    for symbol, kind in (("DESK","v3_report"), (ticker,"v3_events"), ("DESK","v3_forward_shadow"),
                         (ticker,"paper_learning_review")):
        rows = _journal.records(symbol,kind,scope=day,limit=1)
        if rows:
            row = rows[0]
            if row.get("scope") == day and not display_only(row) and not display_only(row.get("payload")):
                out[kind] = row
    return out


def trade_learning_evidence(ctx):
    """Read-only: replayed price events, stored feed quality, and simulated fills remain distinct."""
    if ctx.preview or not ctx.journal:
        st.caption("Live worker history is required to see this review.")
        return
    from early_flow import STANDARD
    day = completed_review_day(ctx.now)
    journal = ctx.journal
    identity = hashlib.sha256(f"{journal.dsn}\0{journal.path}".encode()).hexdigest()
    try:
        observations = _trade_learning_rows(ctx.ticker,day,identity,journal)
    except Exception:
        st.caption("The worker journal could not be read.")
        return
    opened, closed = rth_bounds(day)
    def payload(kind):
        row = observations.get(kind,{})
        stamp = time_or_none(row.get("origin"))
        return row.get("payload",{}) if stamp and closed <= stamp <= ctx.now else {}
    def ticker_payload(kind):
        data = payload(kind).get(ctx.ticker,{})
        return data if not display_only(data) else {}
    st.caption(f"{ctx.ticker} · {day} ET · latest completed regular session")
    st.caption("Movement can warn after seven completed 1-minute cash bars. Both Standard and Early "
               "paper entry paths need at least ten contiguous 5-minute cash bars, normally 10:20 a.m. ET "
               "at the earliest. Other entry checks can require a longer wait.")
    report = ticker_payload("v3_report")
    replay = payload("paper_learning_review")
    if replay:
        from paper_learning import render_report
        with st.expander("Rejected setup replay",expanded=True):
            render_report(replay)
    event_set = payload("v3_events")
    windows = event_set.get("eligible_origins",0)
    if not report and not event_set:
        st.caption("No after-close movement review has been saved for this session yet.")
    elif not windows:
        st.caption("Not enough contiguous observed bars to assess missed moves. A data gap is not a miss.")
    else:
        events = []
        labels = ("early","late","wrong_direction","missed")
        for e in event_set.get("events",[]):
            origin, touch = time_or_none(e.get("origin")), time_or_none(e.get("touch"))
            if (not display_only(e) and e.get("symbol")==ctx.ticker and e.get("session")==day
                    and e.get("source") in ("Schwab","Webull","Tradytics")
                    and e.get("classification") in labels and e.get("direction") in (-1,1)
                    and origin and touch and opened <= origin < touch <= closed):
                events.append((touch,e))
        counts = Counter(e["classification"] for _,e in events)
        st.write(f"{counts['missed']} price events without a recorded warning · {counts['late']} late · "
                 f"{counts['wrong_direction']} wrong direction · {counts['early']} early")
        st.caption(f"{windows} evaluable windows · {event_set.get('ambiguous',0)} ambiguous touches excluded. "
                   "Missing bar intervals are not scored; feeds may overlap. These are not missed trades.")
        for touch,e in sorted(events,key=lambda item:item[0],reverse=True):
            if e["classification"] != "missed":
                continue
            reasons = sorted({reason_category(r) for r in e.get("blockers",[]) if isinstance(r,str) and r})
            context = ", ".join(reasons) if reasons else "No reason recorded"
            direction = "up" if e["direction"]==1 else "down"
            st.caption(f"{et_time(touch)} · {direction} on {e['source']} · "
                       f"recorded at the start of the move: {context}.")
            counts["displayed"] += 1
            if counts["displayed"] >= 2:
                break
    if report:
        horizons = (report.get("label_path_coverage") or {}).get("horizons", [])
        coverage = next((row for row in horizons if row.get("horizon") == 5), None)
        kli = (report.get("key_level_intelligence") or {}).get("cash_history_coverage")
        if coverage or kli:
            st.write("Five-minute price coverage")
            if coverage:
                st.caption(f"Movement · Scans cover {coverage['recorded']} of {coverage['eligible']} eligible windows. "
                           f"Provider changes interrupted {coverage['provider_switch_only']} windows. "
                           f"{coverage['missing_scans']} had missing scans. "
                           f"Same-provider archives cover {coverage['archive_only']} additional windows.")
            if kli:
                st.caption(f"Key Level Intelligence · Scans cover {kli['scan_complete']} of {kli['origins']} decisions. "
                           f"Same-provider archives cover {kli['archive_only']} additional windows.")
            st.caption("Archive-only windows are excluded from training and paper results.")
        buckets = public_wait_counts(report.get("wait_observations"))
        for key, label in (("directional_scans","Scan blockers"),("feed_health","Feed-health blockers")):
            group = buckets.get(key,{})
            top = sorted(group.get("categories",{}).items(),key=lambda item:(-item[1],item[0]))[:2]
            if top:
                categories = "; ".join(f"{reason} ({count})" for reason,count in top)
                st.caption(f"{label} · {group.get('observations',0)} observations · {categories}.")
        if buckets:
            st.caption("Reasons can overlap. They describe recorded checks, not lost fills.")
        books = report.get("paper",{})
        standard = books.get(STANDARD) or books.get("baseline")
        if standard and "entries" in standard:
            st.caption(f"Standard paper entries recorded: {standard['entries']}.")
        elif not standard and "paper" in report:
            st.caption("No standard paper entries recorded in this review.")
        else:
            st.caption("Standard paper entry count was not saved in this review.")
    forward = ticker_payload("v3_forward_shadow")
    if forward:
        st.markdown("**Automatic forward learning**")
        _forward_summary(ctx.ticker,day,forward)
    else:
        st.caption("No forward-learning update has been saved for this session.")
    st.caption("Paper research only. Nothing is applied to entries, sizing or risk.")


def learning(ctx):
    st.subheader("Movement comparison")
    if ctx.preview:
        st.info("Preview uses synthetic observations. Open Live to see the worker’s recorded performance.")
        return
    if not ctx.journal:
        st.info("Connect the worker’s shared journal to see recorded performance.")
        return
    reports = ctx.journal.records("DESK", "v3_report", limit=5)
    horizon = st.selectbox("Movement horizon", (3, 5, 10, 15), index=1, format_func=lambda n:f"{n} minutes",
                           key="movement_comparison_horizon")
    view = detector_comparison(reports, ctx.ticker, horizon)
    if view is None:
        st.info(f"Waiting for the first completed {ctx.ticker} research report.")
    elif not view["comparable"] or not view["rows"]:
        st.info(f"{ctx.ticker} · {view['session']} ET · No comparable {horizon}-minute outcomes yet.")
        st.caption(f"{view['scans']:,} scans recorded. Both methods need a complete future price window.")
    else:
        st.caption(f"{ctx.ticker} · {view['session']} ET · {view['comparable']:,} evaluated scans · "
                   f"{view['directional']:,} reached a price barrier · {view['ambiguous']:,} ambiguous scans excluded.")
        for column, row in zip(st.columns(2), view["rows"]):
            column.markdown(f"**{row['name']}**")
            if row["signals"]:
                hit = f"{row['precision']:.0%}" if row["precision"] is not None else "Unavailable"
                column.metric("Warnings in the correct direction", hit)
                column.caption(f"{row['correct']:,} correct out of {row['signals']:,} warning scans.")
            else:
                column.write("No directional warnings")
            if row["recall"] is not None:
                column.caption(f"Detected {row['recall']:.0%} of directional outcomes.")
            if row["lead"] is not None:
                column.caption(f"Median time from a correct scan to the price barrier: {row['lead']/60:.1f} min.")
        st.caption("Both methods use the same price window. Adjacent scans can describe the same move. Trade fills and P&L are tracked separately.")
    if view:
        config = view["config"]
        metadata = (f'{config["version"]} · {config["mode"]}' if config.get("version") and config.get("mode")
                    else "Unavailable for this archived report")
        st.caption(f"Recorded detector configuration · {metadata}")
    if view:
        latest = next((r["payload"].get(ctx.ticker,{}) for r in reports if r["scope"]==view["session"]), {})
        if latest.get("coverage"):
            st.caption(latest["coverage"] + ". Price events are not confirmed option fills.")
        books = latest.get("paper", {})
        for track, book in books.items():
            if "entries" in book:
                st.write(f"{track} paper book · {book['entries']} simulated {'entry' if book['entries']==1 else 'entries'} · "
                         f"{book.get('open',0)} still open · {book.get('closed',0)} closed · "
                         f"{book.get('unresolved',0)} unresolved · {book.get('skipped',0)} skipped")
        if any("entries" in book for book in books.values()):
            st.caption("Comparison books may copy the same entry. Counts are per book at report time, not additive.")
        if latest.get("wait_reasons") or any(book.get("skip_reasons") for book in latest.get("paper", {}).values()):
            with st.expander("Why setups waited or paper entries were skipped"):
                coverage = latest.get("wait_observations") or {}
                if coverage:
                    for key, name in (("directional_scans","directional scan records"), ("feed_health","feed-health records")):
                        bucket = coverage.get(key, {})
                        st.caption(f"{bucket.get('non_entry',0)} non-entry observations out of "
                                   f"{bucket.get('observations',0)} {name}.")
                st.caption("One observation can have several reasons. Counts are not individual missed trades.")
                for row in latest.get("wait_reasons", []):
                    st.write(f"{row['scans']} recorded observations: {row['reason']}")
                for track, book in latest.get("paper", {}).items():
                    for reason, count in book.get("skip_reasons", {}).items():
                        st.write(f"{track} paper book · {count} skipped: {reason}")
        results = latest.get("contract_selection") or {}
        if results:
            with st.expander("Did the selected contract outperform its alternatives?"):
                paired = results.get("paired_origins",0)
                advantage = results.get("median_selected_minus_median_alternative_usd")
                st.write(f"{paired} paired snapshots · {results.get('incomplete',0)} with incomplete quote coverage.")
                if paired and advantage is not None:
                    st.metric("Median advantage per contract", f"${advantage:+,.2f}")
                    st.caption("Compared with the median eligible alternative at the same decision and planned exit time, using recorded quotes, fees and exit slippage.")
                else:
                    st.caption("Waiting for timestamp-matched entry and exit quotes for the entire eligible set.")
                training = results.get("learning",{})
                if training:
                    st.caption(f"Ranking validation · {training.get('sessions',0)} sessions · {training.get('independent_origins',0)} nonoverlapping opportunities.")
    with st.expander("Automatic forward learning", expanded=False):
        training = ctx.journal.records("DESK", "v3_forward_shadow", limit=5)
        saved = next(((r["scope"], r["payload"][ctx.ticker]) for r in training
                      if ctx.ticker in r["payload"]), None)
        if saved:
            _forward_summary(ctx.ticker,*saved)
        else:
            st.caption("No forward test recorded for this ticker. Needs worker learning and ticker research access.")
        st.caption("Only unseen sessions are used to judge frozen candidates. Price outcomes, not option fills or profits. "
                   "Nothing is applied to entries, sizing or risk.")
    with st.expander("Independent price events"):
        for row in ctx.journal.records(ctx.ticker,"v3_events",limit=3):
            st.write(row["scope"])
            st.dataframe(eastern_display(row["payload"].get("events",[])),hide_index=True)
    for stage,label in (("report","Session coverage and outcomes"),("training","Rolling challenger diagnostics"),("feedback","OpenAI research proposals"),("replay","Retrospective proposal replay"),("discord","Daily summary delivery")):
        recent = reports if stage=="report" else ctx.journal.records("DESK","v3_"+stage,limit=5)
        with st.expander(label):
            if not recent:st.caption("No completed run in this journal.")
            for row in recent:
                st.write(row["scope"])
                st.json(eastern_display(row["payload"]),expanded=False)
    from v3_feedback import budget_status
    usage=budget_status(ctx.journal,ctx.now.astimezone(ET).date())
    if usage:st.dataframe(eastern_display(usage),hide_index=True)
    st.caption("After close · outcomes +15 min · training +30 min · aggregate feedback +45 min. Production promotion disabled.")


def intervals(now,end):
    previous=now
    gaps=[]
    for s in calendar().sessions_in_range(now.astimezone(ET).date().isoformat(),end.astimezone(ET).date().isoformat()):
        op,cl=rth_bounds(s.date())
        if cl<=now or op>=end:continue
        if op>previous:gaps.append((previous,min(op,end)))
        previous=max(previous,min(cl,end))
    if previous<end:gaps.append((previous,end))
    return gaps


PRICE_COLORS = {
    "premium": "#42e6a5", "delta": "#73b5ff", "gamma": "#ffb451",
    "iv": "#d6a3ff", "underlying": "#d5e1ef", "theta": "#ff858e",
    "vega": "#63e4ee", "vanna": "#efb8e1", "charm": "#eff49a",
}
AXIS_LABELS = {
    "premium": "Premium ($)", "delta": "Delta", "gamma": "Gamma", "iv": "IV (%)",
    "underlying": "Underlying ($)", "theta": "Theta ($/day)", "vega": "Vega ($/IV pt)",
    "vanna": "Vanna (Δ/IV pt)", "charm": "Charm (Δ/day)",
}


def chart_history(ctx, spec, row, feed):
    """Keep genuine, already-observed samples of this exact contract on the time axis."""
    from terminal_data import numeric, time_or_none
    from v3_provenance import live_record, simulated_feed

    points = {}

    def add(sample, available_at):
        if str(sample.get("contract", "")).replace(" ", "").upper() != spec.code:
            return
        at = time_or_none(sample.get("updated_at"))
        if not at or at > available_at or at > spec.last_trade:
            return
        bid, ask = positive(sample.get("bid")), positive(sample.get("ask"))
        if bid is None or ask is None or ask < bid:
            return
        point = {k: numeric(sample.get(k)) for k in ("delta", "gamma", "theta", "vega")}
        iv = positive(sample.get("iv"))
        point.update(at=at, premium=(bid + ask) / 2, iv=100 * iv if iv else None)
        points[at] = point

    if not ctx.preview and ctx.journal:
        rows = ctx.journal.records(ctx.ticker, "v3_scan", scope=str(ctx.session), limit=450)
        for record in reversed(rows):
            payload = record["payload"]
            origin = time_or_none(record.get("origin"))
            sig = payload.get("signal", {})
            if not live_record(record) or not origin or origin > ctx.now:
                continue
            if sig.get("symbol") != ctx.ticker or sig.get("session") != str(ctx.session):
                continue
            for sample in payload.get("quote_samples", ()):
                add(sample, origin)
    if (ctx.preview or not simulated_feed(feed)) and quote_status(
        row, feed, ctx.now, paused=ctx.paused, max_age=ctx.option_max_age
    ) == "Fresh quote":
        add(row, ctx.now)
    return [points[at] for at in sorted(points)]


def _plot_time_axis(fig, start, end):
    same_day = start.astimezone(ET).date() == end.astimezone(ET).date()
    divisions = 3 if same_day else 2
    ticks = [start + (end - start) * i / divisions for i in range(divisions + 1)]
    label_format = "%H:%M" if same_day else "%b %d" if end - start >= timedelta(days=3) else "%b %d<br>%H:%M"
    fig.update_xaxes(
        type="date", range=[start, end], tickvals=ticks,
        ticktext=[t.astimezone(ET).strftime(label_format) for t in ticks],
        tickangle=0, tickfont_size=10,
        title_text="Eastern time", title_standoff=4, title_font_size=10,
        showspikes=True, spikemode="across",
        spikesnap="cursor", spikethickness=1, spikecolor="#b0bdcc",
    )


def _display_values(values, scale):
    if scale is None:
        return values
    low, high = scale
    if low == high:
        return np.where(np.isfinite(values), 50., np.nan)
    return (values - low) * (100 / (high - low))


def _marker_labels(fig, shape_list, grouped_annotations, fraction):
    lane_ends = []
    for stamp, labels in sorted(grouped_annotations.items()):
        shape_list.append(dict(type="line", x0=stamp, x1=stamp, y0=0, y1=1, yref="paper",
                               line=dict(dash="dot", width=1, color="#92a9c2")))
        label = " / ".join(labels)
        position = fraction(stamp)
        # Reserve label room even in the narrowest supported plot. Anchor edge
        # labels inward and move overlapping time labels to a separate line.
        width = (7 + 6 * len(label)) / 200
        anchor = "left" if position < width / 2 else "right" if position > 1 - width / 2 else "center"
        left = position - (width if anchor == "right" else width / 2 if anchor == "center" else 0.)
        lane = next((i for i, right in enumerate(lane_ends) if left >= right), len(lane_ends))
        if lane == len(lane_ends):
            lane_ends.append(0.)
        lane_ends[lane] = left + width
        fig.add_annotation(x=stamp, xanchor=anchor, y=1, yanchor="bottom", yref="paper",
                           text=label, showarrow=False, yshift=3 + 15 * lane,
                           font=dict(size=10, color="#eaf2ff"))

    return len(lane_ends)


def _scenario_layout(fig, keys, data, normalize, shape_list, lanes, revision):
    style_chart(fig, 460, hover="x unified")
    fig.update_layout(
        shapes=shape_list, dragmode="zoom", uirevision=revision,
        margin=dict(t=34 + lanes*15, b=43 + 23*((len(keys)+1)//2), l=5, r=5),
        legend=dict(xref="container", x=.5, xanchor="center", yref="container", y=0, yanchor="bottom",
                    entrywidth=50, entrywidthmode="pixels", tracegroupgap=0, font=dict(size=10)),
        hoverlabel=dict(namelength=-1),
    )
    fig.update_yaxes(title_text="Relative scale 0–100" if normalize else None,
                     title_font_size=10, tickfont_size=10, automargin=True)
    if not normalize:
        # Short, color-matched unit labels keep four numeric scales legible on a
        # phone. The legend, full series name and exact native value stay in hover.
        fig.update_yaxes(tickprefix="$", nticks=4, tickformat=".4~g",
                         tickfont=dict(color=PRICE_COLORS["premium"]))
        for n, key in enumerate(keys[1:], 2):
            values = np.asarray(data[key], dtype=float)
            valid = values[np.isfinite(values)]
            span = np.ptp(valid) if valid.size else 0.
            digits = int(np.clip(1 - np.floor(np.log10(span)), 2, 5)) if span > 0 else 3
            fig.update_layout(**{f"yaxis{n}": dict(
                overlaying="y",side="right" if n % 2 == 0 else "left",anchor="free",
                autoshift=True, showgrid=False, zeroline=False, nticks=4,
                showticklabels=n<=4, tickfont=dict(size=9, color=PRICE_COLORS[key]),
                tickprefix={"delta":"Δ","gamma":"Γ","theta":"Θ"}.get(key,""), ticksuffix="%" if key=="iv" else "",
                tickformat=f".{digits}~f" if span>=.0001 else ".3~g", automargin=True,
            )})


def combined(spec, times, prices, remaining, stats, entry, qty, cost, normalize, session_only,
             arrival, extra, *, observed=None, preview=False, spread=0.):
    """A single absolute time axis. Observed and scenario traces never join."""
    keys = list(dict.fromkeys(["premium", "delta", "gamma", "theta", *extra]))
    data = {**stats, "underlying": prices}
    fig = go.Figure()
    samples = [point for point in (observed or []) if point["at"] <= times[0]]
    hist_t = []
    hist = {key: [] for key in keys}
    for point in samples:
        # A visible discontinuity signals a missing observation interval.
        if hist_t and point["at"] - hist_t[-1] > timedelta(minutes=2):
            hist_t.append(hist_t[-1] + timedelta(minutes=1))
            for series in hist.values():
                series.append(np.nan)
        hist_t.append(point["at"])
        for key in keys:
            item = point.get(key)
            hist[key].append(np.nan if item is None else item)

    start = min([times[0], *hist_t])
    gaps = intervals(start, times[-1])
    shape_list = [] if session_only else [
        dict(type="rect", x0=a, x1=b, y0=0, y1=1, yref="paper", layer="below",
             line_width=0, fillcolor="rgba(151,171,194,.10)") for a, b in gaps
    ]
    timestamps = [t.astimezone(ET).strftime("%b %d, %Y %H:%M %Z") for t in times]
    # After an AM-settled contract stops trading there is no executable exit bid.
    exit_concession = np.array([spread / 2 if at <= spec.last_trade and at < spec.expires else 0. for at in times])
    exit_values = np.maximum(0, data["premium"] - exit_concession)
    pnl = (exit_values - entry) * qty * spec.multiplier - 2 * cost * qty
    grouped_annotations = {}
    markers = [(times[0], "Now"), (arrival, "Target"), (spec.expires, "Expiry")]
    if spec.last_trade < spec.expires:
        markers.append((spec.last_trade, "Last trade"))
    for stamp, label in markers:
        if start <= stamp <= times[-1]:
            grouped_annotations.setdefault(stamp, []).append(label)
    def visible_seconds(stamp):
        elapsed = (stamp - start).total_seconds()
        if session_only:
            elapsed -= sum((min(stamp, b) - a).total_seconds() for a,b in gaps if a < stamp)
        return elapsed

    duration = max(1., visible_seconds(times[-1]))
    lanes = _marker_labels(fig, shape_list, grouped_annotations, lambda stamp: visible_seconds(stamp) / duration)

    for index, key in enumerate(keys):
        projected = np.asarray(data[key], dtype=float)
        actual = np.asarray(hist[key], dtype=float)
        finite = np.concatenate((projected[np.isfinite(projected)], actual[np.isfinite(actual)]))
        scale = (float(finite.min()), float(finite.max())) if normalize and finite.size else None
        axis = "y" if normalize or index == 0 else f"y{index+1}"
        label = AXIS_LABELS[key]
        hover = "%{customdata[0]}<br>" + label + " %{customdata[1]:.4g}"
        if key == "premium":
            hover += "<br>Theoretical P&L $%{customdata[2]:.2f}<br>Underlying $%{customdata[4]:.2f}<br>Remaining %{customdata[3]:.2f} h<br>Scenario IV %{customdata[5]:.2f}%"
        fig.add_scatter(
            x=times, y=_display_values(projected, scale), yaxis=axis,
            name=label, mode="lines", legendgroup=key, connectgaps=False,
            line=dict(dash="dash", color=PRICE_COLORS[key], width=2),
            customdata=list(zip(timestamps, projected, pnl, remaining * YEAR / 3600, prices, stats["iv"])),
            hovertemplate=hover + "<extra>Scenario</extra>",
        )
        if np.any(np.isfinite(actual)):
            qualifier = "Demo quote" if preview else "Observed quote"
            fig.add_scatter(
                x=hist_t, y=_display_values(actual, scale), yaxis=axis,
                name=qualifier + " · " + label, mode="lines+markers",
                legendgroup=key, showlegend=False, connectgaps=False,
                line=dict(dash="solid",color=PRICE_COLORS[key], width=2), marker_size=4,
                customdata=[(t.astimezone(ET).strftime("%b %d, %Y %H:%M %Z"), v) for t,v in zip(hist_t,actual)],
                hovertemplate="%{customdata[0]}<br>" + label + " %{customdata[1]:.4g}<extra>" + qualifier + "</extra>",
            )
    revision=repr(("time",spec.code,normalize,session_only,keys,times[0].astimezone(ET).date()))
    _scenario_layout(fig, keys, data, normalize, shape_list, lanes, revision)
    _plot_time_axis(fig, start, times[-1])
    fig.update_xaxes(rangebreaks=[dict(values=[a], dvalue=(b-a).total_seconds()*1000)
                                  for a,b in gaps] if session_only else [],
                     rangeslider_visible=False)
    return fig


def contracts(ctx):
    from contract_workspace import contracts as show_contracts
    show_contracts(ctx)


def comparison_label(ticker, spec, now, peers=()):
    day = spec.expires.astimezone(ET).date()
    days = (day - now.astimezone(ET).date()).days
    label = f"{ticker} {spec.strike:g} {spec.right.title()} · {days}DTE"
    if any(other.code != spec.code and other.strike == spec.strike and other.right == spec.right
           and other.expires.astimezone(ET).date() == day for other in peers):
        return f"{label} · {spec.settlement.split(' · ')[0]}"
    return label


def compare_contracts(ctx, dates, exp, side, primary_spec, primary_times, primary_stats,
                      spot, target, arrival, shift, rate, div, fee, custom, *, primary_entry=None, primary_spread=None, qty=1,
                      grid=None, evaluation=None, primary_eval_iv=None):
    from contract_sources import contract_chain

    if not st.toggle("Compare another strike or expiration", key="v3_compare"):
        return
    today = ctx.now.astimezone(ET).date()
    other_day = st.selectbox(
        "Comparison expiration", dates, index=dates.index(exp), key="v3_compare_expiry",
        format_func=lambda day: f"{(day-today).days}DTE · {day:%b %d, %Y}",
    )
    feed, source = contract_chain(ctx, other_day.isoformat(), side)
    entries = {}
    for row in option_rows(feed, ctx.ticker, other_day.isoformat()):
        if row.get("type") != side or quote_status(
            row, feed, ctx.now, max_age=ctx.option_max_age, paused=ctx.paused
        ) != "Fresh quote":
            continue
        try:
            other = contract_spec(row, ctx.ticker)
        except (ValueError, TypeError):
            continue
        if other.code != primary_spec.code and min(other.last_trade, other.expires) > ctx.now:
            entries[other.code] = other, row
    if not entries:
        st.info("No other fresh contract matches this side and expiration.")
        return
    peers = [primary_spec, *(spec for spec, row in entries.values())]
    selected = st.selectbox(
        "Comparison contract", sorted(entries, key=lambda key: abs(entries[key][0].strike-spot)),
        format_func=lambda key: comparison_label(ctx.ticker, entries[key][0], ctx.now, peers),
        key=f"v3_other_{primary_spec.code}_{other_day}",
    )
    other, row = entries[selected]
    from contract_calibration import calibrate_quote
    calibration=calibrate_quote(other,row,spot,ctx.chart_quote["at"],ctx.now,rate,div,ctx.option_max_age)
    fitted,iv_source=calibration.iv,calibration.basis
    if fitted is None or fitted+shift <= 0:
        st.info("The comparison contract has no usable IV for this scenario.")
        return
    try:
        times = timeline(ctx.now, other.expires, arrival=arrival)
        _, _, stats = scenario(other, ctx.now, times, spot, target, arrival, fitted,
                               fitted+shift, rate, div, custom)
    except ValueError as exc:
        st.info(str(exc))
        return
    field = st.selectbox("Comparison measure", ["premium","delta","gamma","iv","theta","vega"],
                         format_func=lambda k: AXIS_LABELS[k])
    chart = go.Figure()
    summaries = []
    for spec, axis, data, entry, width in (
        (primary_spec, primary_times, primary_stats, primary_entry, primary_spread),
        (other, times, stats, row["ask"], row["ask"] - row["bid"]),
    ):
        label = comparison_label(ctx.ticker, spec, ctx.now, peers)
        chart.add_scatter(
            x=axis, y=data[field], name=label, mode="lines", line=dict(dash="dash"),
            customdata=[x.astimezone(ET).strftime("%b %d %H:%M %Z") for x in axis],
            hovertemplate="%{customdata}<br>%{y:.4g}<extra>%{fullData.name}</extra>",
        )
        if arrival not in axis:
            summaries.append(f"{label} expires before the target time.")
        elif entry is not None and width is not None:
            mark = data["premium"][axis.index(arrival)]
            concession = width/2 if arrival<spec.expires else 0.
            pnl = ((max(0,mark-concession)-entry)*spec.multiplier-2*fee)*qty
            if arrival<=spec.last_trade:
                summaries.append(f"{label} · target premium ${mark:,.2f} · modeled P&L ${pnl:,.2f}")
            else:
                summaries.append(f"{label} · theoretical value ${mark:,.2f} after last trading.")
    style_chart(chart, 330)
    chart.update_yaxes(title=AXIS_LABELS[field])
    _plot_time_axis(chart, ctx.now, max(primary_spec.expires, other.expires))
    comparison_scope=(ctx.ticker,str(ctx.session),primary_spec.code,other.code,field,ctx.preview)
    render_plot(chart,"opc_compare_time",scope=comparison_scope,alt="Contract comparison over time")
    if grid is not None and evaluation and primary_eval_iv is not None and evaluation <= min(primary_spec.expires,other.expires):
        compare=go.Figure()
        iv_shift=0 if evaluation==ctx.now else shift
        for contract,sigma in ((primary_spec,primary_eval_iv),(other,fitted+iv_shift)):
            values=greeks(contract,grid,(contract.expires-evaluation).total_seconds()/YEAR,sigma,rate,div)[field]
            compare.add_scatter(x=grid,y=values,name=comparison_label(ctx.ticker,contract,ctx.now,peers),
                                mode="lines",line=dict(dash="dash"))
        style_chart(compare,300,hover="x unified")
        compare.update_xaxes(title="Underlying price ($)")
        compare.update_yaxes(title=AXIS_LABELS[field])
        render_plot(compare,"opc_compare_sweep",scope=comparison_scope,alt="Contract comparison by underlying price")
        st.caption(f"Both contracts evaluated at {evaluation.astimezone(ET):%b %d, %Y %H:%M %Z}.")
    elif evaluation and evaluation>min(primary_spec.expires,other.expires):
        st.caption("One contract expires before the common valuation time. Only the time comparison is available.")
    if summaries:
        st.write("  \n".join(summaries))
    st.caption(f"{source} · comparison starts from {iv_source} ({fitted:.1%}). Both contracts use the same underlying path and IV-point change.")

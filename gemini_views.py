"""Read-only Streamlit views for the shared paper experiment."""
import hashlib
import json
import os
from datetime import datetime, timezone

import streamlit as st

from gemini_advisor import BASELINE, SHADOW
from market_session import ET, session_state
from paper_plan_history import PRICE_SOURCES, display_plans, display_versions, historical_plan, observations_at
from terminal_data import eastern_display, et_time, time_or_none


@st.cache_data(ttl=10, max_entries=80, show_spinner=False)
def session_view(symbol, day, identity, _journal, now, *, include_worker=False):
    with _journal.connection() as db:
        attempt, published = display_plans(db, _journal.sql, symbol, day, now)
        versions = display_versions(db, _journal.sql, symbol, day, now)
        scans = observations_at(db, _journal.sql, symbol, "gemini_scan", day, now, 60)
        gates = observations_at(db, _journal.sql, symbol, "abc_plan_gate", day, now, 2)
        kind = "abc_futures_reference" if symbol == "SPX" else "abc_etf_reference"
        refs = observations_at(db, _journal.sql, symbol, kind, day, now, 4)
        result = attempt, published, scans, versions, gates, [r["payload"] for r in refs]
        if include_worker:
            # Read the single current heartbeat on the same connection. Validate its
            # timestamps against the exact display clock on every render, even on cache hits.
            row = db.execute("SELECT payload FROM qd25_observation WHERE id='paper:watchlist:health' "
                             "AND symbol='DESK' AND kind='paper_watchlist_health' AND scope='watchlist'").fetchone()
            try:
                health = json.loads(row[0]) if row else {}
            except (TypeError, ValueError):
                health = {}
            return (*result, health)
    return result


def _frame_summary(data, frame):
    view = (data or {}).get("frames",{}).get(frame,{})
    if not view.get("last_close"):
        return ""
    granularity = view.get("input_granularity") or data.get("input_granularity","")
    return (f"{frame}: {view['last_direction'].lower()} at {et_time(view['last_close'])} "
            f"({view['bars']}/{view['expected']} complete, from {granularity} data)")


def _frame_notes(label, minute=None, coarse=None):
    notes = []
    for frame in ("3m","5m","1h"):
        # Different intervals can legitimately close at different times. Prefer the
        # latest verified candle for each interval; never stitch the candle inputs.
        candidates = [x for x in (minute,coarse) if _frame_summary(x,frame)]
        if candidates:
            picked = max(candidates,key=lambda x:time_or_none(x["frames"][frame]["last_close"]))
            notes.append(_frame_summary(picked,frame))
        else:
            options = [(x or {}).get("frames",{}).get(frame,{}) for x in (minute,coarse)]
            partial = max((x for x in options if x.get("expected")), default={}, key=lambda x:x.get("bars",0))
            notes.append(f"{frame}: latest incomplete ({partial['bars']}/{partial['expected']} complete)"
                         if partial.get("bars") else f"{frame}: unavailable")
    st.caption(f"{label} · " + " · ".join(notes))


def _etf_reference(symbol, ref, saved):
    if not ref and not any(saved.get(k,{}).get("timeframes") for k in ("OVN","PRE")):
        return
    st.caption(f"{symbol} broker context only. Candle direction is not an entry signal. "
               "Overnight (8 p.m.–4 a.m. ET) and premarket (from 4 a.m. ET) are separate."
               + (f" Last worker check: {et_time(ref['observed_at'])}." if ref and ref.get("observed_at") else ""))
    for window,label in (("OVN","Overnight"),("PRE","Premarket")):
        live = (ref or {}).get("windows",{}).get(window,{})
        previous = saved.get(window,{})
        _frame_notes(label, live, previous.get("timeframes"))
        if live.get("reason"):
            st.caption(f"{label} minute check: {live['reason']}.")


def _futures_reference(ref):
    if not ref:
        return
    if ref.get("coverage") != "complete":
        st.caption("Overnight ES/MES reference unavailable or incomplete; not used for SPX levels.")
        return
    st.caption(f"Overnight futures context only · {ref['ticker']} · {ref['bars']}/{ref['expected']} completed 5m bars "
               f"through {et_time(ref['end'])} · low {ref['low']:,.2f}, high {ref['high']:,.2f}, "
               f"last {ref['close']:,.2f}. These are not SPX prices or entry signals.")
    if ref.get("timeframes"):
        _frame_notes("Futures overnight, from 6 p.m. ET",ref["timeframes"])


def _gate_panel(gates, symbol):
    for row in gates:
        data = row["payload"]
        st.write(f"{data['phase']} check · {et_time(row['origin'])} · {data['reason']}")
        if data.get("coverage"):
            st.caption(f"Cash session {data['cash_session']} · " + "; ".join(
                f"{src}: {item['bars']}/{item['expected']} bars ({item['status']})"
                for src, item in data["coverage"].items()))
        for provider in data.get("providers", []):
            quote, close = provider.get('quote_at'), provider.get('minute_close')
            st.caption(f"{provider['source']}: {' '.join(provider['reasons'])} "
                       f"Quote {et_time(quote) if quote else 'unavailable'} · "
                       f"minute close {et_time(close) if close else 'unavailable'}.")
        ref = data.get("cash_reference")
        if symbol == "SPX" and ref and ref.get("ticker") == symbol and ref.get("reference_only"):
            st.write(f"Provisional cash watch only · {ref['source']} · {ref['session']}")
            st.caption(f"A: watch above prior high {ref['high']:,.2f}. B: watch below prior low {ref['low']:,.2f}. "
                       "C: wait inside the range or after a failed break. Not a published plan or paper entry.")


def view_cutoff(at, live):
    # Live reruns in the same ten-second window share a snapshot. Historical callers use their exact instant.
    return at.replace(second=at.second - at.second % 10, microsecond=0) if live else at


@st.cache_resource(max_entries=1, show_spinner=False, on_release=lambda reader: reader.close())
def _advisory_reader(scope):
    from tradytics_advisory import AdvisoryReader
    from tradytics_shared import cached_advisory
    return AdvisoryReader(cached_advisory)


def _research_panel(ctx, plan, publication, at):
    from tradytics_advisory import WATCH, cached_notes, review_changes

    namespace = os.environ.get("TRADYTICS_CACHE_NAMESPACE", "").strip()
    if len(namespace) < 8 or ctx.ticker not in WATCH or session_state(at)["status"] != "OPEN":
        return
    # Public dashboards never receive the key, cache location or a user-controlled namespace.
    scope = hashlib.sha256(json.dumps([namespace, os.getenv("TRADYTICS_CACHE_DSN"),
                                      os.getenv("TRADYTICS_CACHE_PATH")]).encode()).hexdigest()
    state_key = f"_research_{scope}_{ctx.ticker}"
    revision = publication["id"] if publication else None
    review = review_changes(st.session_state.get(state_key), plan, ctx.ticker, at, revision)
    st.session_state[state_key] = review
    with st.expander("Tradytics · current research context"):
        st.caption("Separate live commentary. Excluded from saved plans, entry checks and exits.")
        if review:
            if review.changes:
                st.text(f"Confirmed changes at {et_time(review.close)} · " + " · ".join(review.changes))
            if review.readings:
                st.caption(f"Desk observation at {et_time(review.close)}")
                st.text(" · ".join(f"{label} {value}" for label, (value, _) in review.readings.items()))
            else:
                st.caption("No current observation available.")
            bias = ((publication or {}).get("context") or {}).get("bias")
            if bias in ("Bullish", "Bearish") and plan.get("bias") in ("Bullish", "Bearish"):
                relation = "agree" if plan["bias"] == bias else "disagree"
                st.caption(f"The current desk bias and published A/B/C bias {relation}.")
        notes = cached_notes(_advisory_reader(scope).poll(), at)
        if not notes:
            st.caption("No timely cached commentary available yet.")
        for note in notes:
            stamp = f"Written {et_time(note.written_at)} · " if note.written_at else ""
            # Third-party content is plain text. No markdown, links or prompt interpolation.
            st.text(f"{note.label} · {note.text}")
            st.caption(f"{stamp}Received {et_time(note.received_at)}")


def scenario_panel(ctx, plan=None, read=None, *, live=False):
    with st.expander("A/B/C paper plan", expanded=True):
        if ctx.preview or ctx.journal is None:
            st.caption("Live scenarios appear here when Quant Desk can read the workers’ shared journal.")
            return
        try:
            identity = hashlib.sha256(f"{ctx.journal.dsn}\0{ctx.journal.path}".encode()).hexdigest()
            observed = getattr(ctx, "now", None)
            at = observed or datetime.now(timezone.utc)
            day = observed.astimezone(ET).date() if observed and session_state(observed)["status"] == "PREMARKET" else ctx.session
            cutoff = view_cutoff(at, live)
            attempt, daily, scans, versions, gates, references, *worker = session_view(
                ctx.ticker, str(day), identity, ctx.journal, cutoff, include_worker=live)
        except Exception:
            st.caption("AI planning journal unavailable. Check the workers’ setup and the dashboard’s read access.")
            return
        if worker:
            from paper_scan_health import worker_permissions
            policy = worker_permissions(worker[0], ctx.ticker, at)
            st.caption(f"{ctx.ticker} · A/B/C paper entries {policy['abc_paper_entries']} · "
                       f"Worker check {et_time(policy['checked_at'])}")
        if (getattr(ctx, "ai_plans_enabled", False) and plan and read and plan.get("price_context_ready") and plan.get("symbol") == ctx.ticker
                and not plan.get("demo") and observed and session_state(observed)["status"]=="OPEN"):
            if st.button(f"Request A/B/C plan for {ctx.ticker}", key="request_abc_"+ctx.ticker):
                from gemini_strategy import ScenarioMonitor
                monitor = None
                try:
                    monitor = ScenarioMonitor(ctx.journal,webull=ctx.webull_store,schwab=ctx.schwab_store)
                    job = monitor.daily(plan,read,at)
                    st.caption(f"Plan {job['state']}. The configured AI worker handles queued requests." if job
                               else "The current market evidence is insufficient for an AI request.")
                    session_view.clear()
                except Exception:
                    st.warning("Could not queue this request. Verify the AI worker and dashboard journal write access.")
                finally:
                    if monitor:
                        monitor.close()
        if attempt:
            revision = f" · v{attempt['revision']}" if attempt["revision"] is not None else ""
            when = "created " if attempt["state"] == "unknown at cutoff" else ""
            st.write(f"**Latest attempt**{revision} · {attempt['state']} · {when}{et_time(attempt['at'])}")
            if attempt["state"] != "ready" and attempt["issue"]:
                st.info(attempt["issue"])
        else:
            st.caption("WAIT · No published plan or attempt recorded for this ticker and session.")
        historical = True
        if daily:
            source = (plan or {}).get("source")
            if (source not in PRICE_SOURCES or plan.get("symbol") != ctx.ticker or str(plan.get("session")) != str(day)
                    or not plan.get("price_context_ready")):
                source = None
            historical = historical_plan(attempt, daily, at, source)
            st.write("**Historical A/B/C plan**" if historical else "**Published A/B/C plan**")
            if not source:
                st.caption("Current cash source unverified.")
            elif daily["input"]["source"] != source:
                st.caption(f"The current cash scan uses {source}.")
            sample = daily["input"]
            st.caption(f"{sample['symbol']} · {sample['session']} · {sample['source']} snapshot "
                       f"{et_time(sample['as_of'])} · published {et_time(daily['at'])} · {daily['model']}")
            st.write(f"Version {sample.get('revision',1)} · {sample.get('stage','Daily')} · {sample.get('reason','')}")
            context = daily.get("context") or {}
            capture = context.get("morning_charts") or {}
            if sample.get("stage") == "Premarket" and capture:
                from morning_capture import FEEDS, INTERVALS
                if (capture.get("symbol") in FEEDS.get(ctx.ticker, ()) and capture.get("session") == sample["session"]
                        and capture.get("intervals") == list(INTERVALS) and time_or_none(capture.get("captured_at"))):
                    st.caption(f"TradingView · {capture['symbol']} · 7 charts included · 5m, 10m, 15m, 1h, 2h, 4h, 1D · "
                               f"last capture {et_time(capture['captured_at'])}. Capture time does not verify the last bar.")
                    if ctx.ticker == "SPX":
                        st.caption("Spreadex provides overnight context. All SPX plan levels come from cash data.")
                else:
                    st.caption("TradingView · No complete verified chart set used. This plan used the usual data feeds.")
            if context:
                st.write(f"{context['bias']} · {context['regime']} · {context['risk_factor']}")
            rows = [{"Scenario": name, "Setup": leg["setup"], "Trigger": leg.get("trigger"),
                     "Invalidation": leg.get("invalidation"), "Target": leg.get("target"),
                     "5m premium": leg["flow"] if leg["setup"] != "Wait" else None,
                     "Hold (min)": leg.get("hold_minutes"), "Rationale": leg["reason"]} for name, leg in daily["legs"].items()]
            st.dataframe(rows, hide_index=True, width="stretch")
            reviews = sample.get("prior_reviews", [])
            if reviews:
                st.caption(f"This plan received {len(reviews)} earlier paper reviews for {ctx.ticker}.")
                st.dataframe([{"Previous experiment": r["change"], "Evidence": r["finding"],
                               "Measurement": r["measure"]} for r in reviews], hide_index=True, width="stretch")
        if live and not getattr(ctx, "paused", False) and os.getenv("TRADYTICS_RESEARCH_ENABLED") == "1":
            try:
                _research_panel(ctx, plan, daily if daily and not historical else None, at)
            except Exception:
                st.caption("Optional Tradytics research unavailable.")
        if gates and (not attempt or attempt["state"] != "ready"):
            with st.expander("Last recorded worker input checks"):
                _gate_panel(gates, ctx.ticker)
        elif not daily and not attempt:
            st.caption("No worker diagnostic recorded for this session. The exact reason is unknown.")
        if ctx.ticker == "SPX" and references:
            latest = references[0]
            verified = next((r for r in references if r.get("coverage")=="complete"),latest)
            _futures_reference(verified)
            if verified is not latest:
                st.caption("The latest futures check was incomplete. The earlier verified window is shown.")
        elif ctx.ticker in ("SPY","QQQ"):
            _etf_reference(ctx.ticker, references[0] if references else None,
                           daily["input"].get("sessions",{}) if daily and daily["input"]["session"] == str(day) else {})
        if scans:
            items = []
            for row in scans:
                p = row["payload"]
                items.append({"Time ET": et_time(row["origin"]), "ABC paper": p["status"],
                              "Scenario": p.get("leg"), "Setup": p.get("setup"), "Score": p.get("score"),
                              "Paper checks": " ".join(p["reasons"]) or "Candidate sent to the paper simulator.",
                              "Original decision": p["baseline"], "Original checks": " ".join(p["baseline_reasons"]),
                              "Source": p["source"]})
            with st.expander("Recent decisions and checks"):
                st.dataframe(items, hide_index=True, width="stretch")
        if versions:
            with st.expander("Plan versions and session data"):
                for ident,state,raw,result in versions:
                    if state in ("unknown at cutoff", "deadline elapsed"):
                        st.write(f"{ident} · {state}")
                        continue
                    try:
                        request = json.loads(raw)
                        answer = json.loads(result) if state == "ready" and result else {}
                        if not isinstance(request, dict):
                            raise ValueError
                    except (TypeError, ValueError):
                        st.caption(f"{ident} · Unreadable saved revision")
                        continue
                    st.write(f"{ident} · {state} · {request.get('reason','Daily plan')}")
                    st.json(eastern_display({"snapshot":request.get("as_of"),"sessions":request.get("sessions",{}),
                             "scenarios":answer}))


def paper_comparison(trades, table, read_reviews, realized, today, shadow_halted, *, scoped=False):
    days = sorted({t["session"] for t in trades} | {str(today)}, reverse=True)
    day = st.selectbox("Comparison session (ET)", days)
    day_rows = [t for t in trades if t["session"] == day]
    if shadow_halted and day == str(today):
        st.warning("ABC paper book reached its daily loss stop.")
    summary = []
    for label in (BASELINE, SHADOW):
        cohort = [t for t in day_rows if t.get("track", BASELINE) == label]
        closed = [t for t in cohort if t["state"] == "CLOSED"]
        summary.append({"Paper strategy": "ABC paper" if label == SHADOW else label, "Filled": sum(bool(t.get("opened")) for t in cohort),
                        "Closed": len(closed), "Skipped": sum(t["state"] == "SKIPPED" for t in cohort),
                        "Unresolved": sum(t["state"] == "UNRESOLVED" for t in cohort),
                        "Net closed P/L ($)": round(sum(map(realized, closed)), 2) if closed else None,
                        "Win rate (%)": round(100 * sum(realized(t) > 0 for t in closed) / len(closed), 1) if closed else None})
    st.dataframe(summary, hide_index=True, width="stretch")
    st.caption("Each book has its own daily loss stop. Counts and net closed P/L use the entry session.")
    if day_rows:
        st.write("Entry timing, fills and skips")
        table(list(reversed(day_rows)), compare=True)
    try:
        reviews = read_reviews(day)
    except Exception:
        st.caption("AI reviews unavailable. Check the paper worker’s advisor setup and the dashboard’s journal access.")
        return
    index = {"review:" + t["id"]: t for t in day_rows}
    if scoped:
        reviews = [row for row in reviews if row[0] in index]
    if not reviews:
        st.caption("Reviews appear after a paper position has fully closed with verified exit fills.")
        return
    rows = []
    for ident, state, model, result, issue in reviews:
        trade = index.get(ident, {})
        answer = json.loads(result) if result else {}
        rows.append({"Exit ET": et_time(trade.get("closed")), "Ticker": trade.get("symbol"),
                     "Paper strategy": "ABC paper" if trade.get("track") == SHADOW else trade.get("track", BASELINE), "Setup": trade.get("plan", {}).get("setup"),
                     "Net P/L ($)": realized(trade) if trade else None, "Review": state, "Finding": answer.get("finding"),
                     "Proposed change": answer.get("change"), "Forward test": answer.get("experiment"),
                     "Measure": answer.get("measure"), "Model": model, "Issue": issue})
    st.write("Post-trade reviews")
    st.dataframe(rows, hide_index=True, width="stretch")
    st.caption("The next session plan can use the five most recent completed reviews from earlier sessions for this ticker.")

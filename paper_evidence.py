"""Session-scoped paper evidence and matched, observational volume-profile comparisons."""
from collections import Counter, defaultdict
from statistics import mean
import json
import time
from data_utils import DataError
from kli_review import MINUTE, target_before_stop, valid_bar

from chart_match_strategy import NAME as CHART_MATCH
from contract_recommendation import OUTSIDE_NEAR_MONEY
from contract_sources import BROKER_SOURCE_MISMATCH, SIMULATED_BROKER_QUOTE
from ema_trend import EMA_PULLBACK
from instrument_universe import OCC, root_matches
from live_chain import occ_info
from market_session import ET, rth_bounds
from option_quotes import EXECUTION_QUOTE_SECONDS
from paper_engine import ceil_minute, realized
from paper_scan_health import FILL_REASONS, STATUSES, AUDIT_TRACKS as TRACKS, _reasons, _stamp, ledger_evidence
from profile_books import PROFILE_BOOKS, PROFILE_KINDS
from structural_risk import MULTIPLE_SIZE_LIMITS, PRICE_REASONS, SIZE_REASONS
from terminal_data import numeric, time_or_none

EVENT = "paper_scan_event"
SETUPS = {*PROFILE_BOOKS, CHART_MATCH, EMA_PULLBACK, "Breakout and retest", "Breakout close", "Breakout watch", "Range reversal",
          "Range reversal watch", "VWAP reclaim", "VWAP rejection", "Liquidity sweep reclaim",
          "Liquidity sweep rejection", "Failed breakout and liquidity trap", "Early confirmed breakout",
          "Key level rejection", "Key level bounce"}
CAPACITY = FILL_REASONS | {"Waiting for a current paper worker heartbeat", "Paper risk ledger unavailable",
                           "Paper risk ledger unreadable"}
RANK_REASONS = CAPACITY | set(SIZE_REASONS.values()) | set(PRICE_REASONS.values()) | {MULTIPLE_SIZE_LIMITS, "Stale quote", "No quote timestamp", "Delayed quote", "Wide spread",
    BROKER_SOURCE_MISMATCH, SIMULATED_BROKER_QUOTE, OUTSIDE_NEAR_MONEY,
    "Expected net profit or target reward is nonpositive after spread and fees.",
    "Missing executable two-sided size.", "Option and underlying timestamps are too far apart.",
    "Insufficient target reward relative to stressed stop loss after costs.",
    "Target reward is below 1.35 times stressed stop loss after costs.",
    "Option quote delay is unverified or nonzero.", "Quote timestamp follows its receipt.",
    "Unsupported or mismatched contract specification.", "Duplicate or mismatched series.",
    "No valid midpoint IV from synchronized option and underlying observations.",
    "Waiting for an aligned directional plan with no active block.",
    "No usable broker option chain for the listed expirations.", "Waiting for a verified listing of expirations.",
    "Chain was not available at the decision timestamp.", "Broker option chain refresh on cooldown.",
    "Underlying cash quote expired during contract ranking.",
    "The modeled gain is within Monte Carlo sampling noise.",
    "Selected contract quote expired while evaluating this snapshot.", "Waiting for a current underlying quote.",
    "Spread exceeds the paper limit.", "Ask size cannot cover one contract.",
    "No verified remaining daily paper loss capacity.", "Spread or single-contract debit exceeds the paper limit.",
    "Insufficient completed price history for the shared path model."}


def safe_rank_counts(gates):
    """Allow only engine-owned labels, including archived sizing gates."""
    counts = Counter()
    if not isinstance(gates, dict):
        return {}
    for reason, count in gates.items():
        if type(count) is int and count > 0:
            counts[reason if reason in RANK_REASONS else "Other contract check"] += count
    return dict(counts.most_common())


def rank_counts(gates):
    return " · ".join(f"{count} × {reason}" for reason, count in safe_rank_counts(gates).items())


def _best_rejected_ratio(row):
    """Show modeled near-money evidence even for older, bounded audit samples."""
    if row.get("status") != "unavailable" or row.get("rank_mode") != "paper_atm":
        return None
    ratio = numeric(row.get("best_rejected_reward_risk"))
    if ratio is None:
        ratio = max((r for item in row.get("evaluated") or () if isinstance(item, dict)
                     and item.get("near_money") is True and item.get("eligible") is False
                     and (r := numeric(item.get("risk_reward"))) is not None), default=None)
    return round(ratio, 4) if ratio is not None else None


def _ranking_rows(db, sql, symbol, args, refs):
    # Read the private audit only when the user opens the per-session report.
    # Match both references to avoid attributing a neighboring scan or revision.
    if not refs:
        return []
    query = """SELECT id,origin,payload FROM qd25_observation WHERE symbol=? AND kind='paper_rank_attempt'
               AND origin>=? AND origin<? ORDER BY origin,id"""
    results = []
    for ident, ts, raw in db.execute(sql(query), args):
        if ident not in refs:
            continue
        audit = json.loads(raw)
        if (audit.get("scan_id"), ts) != refs[ident]:
            continue
        for family, row in audit["attempts"].items():
            if family not in TRACKS.values():
                continue
            code = row.get("selected_contract")
            if (not isinstance(code, str) or not (match := OCC.fullmatch(code))
                    or not root_matches(match[1], symbol, {"symbol": symbol})):
                code = None
            source = row.get("selected_source")
            results.append(dict(time_et=_et(ts), family="A/B/C paper" if family == TRACKS["abc"] else family,
                                status=row.get("status") if row.get("status") in
                                    ("developing", "qualified", "unavailable", "interrupted", "not ranked") else None,
                                selected=code, venue=source if source in ("Webull", "Schwab") else None,
                                best_recorded_rejected_rr=_best_rejected_ratio(row),
                                near_money_rejections=rank_counts(row.get("near_money_gates")) if
                                    "near_money_gates" in row else None,
                                all_rejections=rank_counts(row.get("evaluated_gates")),
                                evaluated=numeric(row.get("evaluated_count")),
                                omitted=numeric(row.get("omitted_evaluated_count"))))
    return results


def stages(plan, symbol, at):
    model = plan.get("model") or {}
    rank = plan.get("contract_recommendation") or {}
    quote = plan.get("option_quote") or {}
    selected = rank.get("selected") or {}
    code = selected.get("contract") or quote.get("contract") or plan.get("contract")
    try:
        if not isinstance(code, str) or not OCC.fullmatch(code) or not root_matches(occ_info(code)[0], symbol, {"symbol": symbol}):
            code = None
    except (DataError, ValueError):
        code = None
    # A displayed ATM contract and a ranked contract can come from different
    # venues and strikes. Keep each side and its size on the same observation.
    observation = selected or quote
    quote_at = time_or_none(observation.get("quote_at"))
    received_at = time_or_none(observation.get("received_at"))
    book = None
    if (code and observation.get("contract") == code and observation.get("source") in ("Webull", "Schwab", "Tradytics")
            and quote_at and quote_at <= at and (received_at is None or quote_at <= received_at <= at)):
        book = {k: numeric(observation.get(k)) for k in (
            "bid", "ask", "bid_size", "ask_size", "multiplier", "delay_minutes", "feed_delay_minutes")}
        book["received_at"] = _stamp(received_at)
    age = (at - quote_at).total_seconds() if quote_at else None
    reason = rank.get("reason") or plan.get("contract_reason")
    status = rank.get("status") or plan.get("contract_status")
    return {"setup": plan.get("setup") if plan.get("setup") in SETUPS else None,
            "footprint_enabled": plan.get("footprint_enabled") if type(plan.get("footprint_enabled")) is bool else None,
            "status": plan.get("status") if plan.get("status") in STATUSES else None,
            "direction": numeric(plan.get("direction")), "score": numeric(plan.get("score")),
            "entry_bar": _stamp(plan.get("entry_bar") or plan.get("reaction_at")),
            "target": numeric(plan.get("tp1")), "stop": numeric(plan.get("stop")),
            "hold": numeric(plan.get("hold")), "entry": numeric(plan.get("entry")),
            "model_tp1": numeric(model.get("p_tp1")), "baseline_tp1": numeric(model.get("baseline_p_tp1")),
            "stress_tp1": numeric(model.get("stress_p_tp1")), "model_sessions": numeric(model.get("sessions")),
            "contract": code, "selected": bool(code and (selected or plan.get("contract_status") == "qualified")),
            "quote_source": (selected or quote).get("source") if (selected or quote).get("source") in ("Webull", "Schwab", "Tradytics") else None,
            "quote_at": _stamp(quote_at), "quote_age_s": age,
            "quote_book": book, "quote_received_at": _stamp(received_at),
            "quote_within_window": 0 <= age < EXECUTION_QUOTE_SECONDS if age is not None else None,
            "rank": status if status in ("qualified", "developing", "unavailable") else None,
            "rank_gate": reason if reason in RANK_REASONS else (
                _reasons({"reasons": [reason]}, ("reasons",))[0] if reason and status == "unavailable" else None),
            "capacity_verified": rank.get("daily_capacity_verified") if rank else None,
            "capacity": numeric(rank.get("daily_capacity")), "capacity_at": _stamp(rank.get("capacity_checked_at")),
            "capacity_gate": rank.get("capacity_issue") if rank.get("capacity_issue") in CAPACITY else None}


def _et(value):
    at = time_or_none(value)
    return at.astimezone(ET).isoformat(timespec="seconds") if at else None


def session_report(db, sql, symbol, session):
    opened, closed = rth_bounds(session)
    kinds = (EVENT, "candidate", "early_paper_entry", "kli_paper_entry", "paper_entry_event",
             "chart_match_entry", "gemini_entry", *PROFILE_KINDS)
    query = f"""SELECT id,kind,origin,payload FROM qd25_observation WHERE symbol=?
        AND kind IN ({",".join("?" for _ in kinds)}) AND origin>=? AND origin<? ORDER BY origin,id"""
    args = (symbol, opened.isoformat(timespec="microseconds"), closed.isoformat(timespec="microseconds"))
    scans, candidates, queued = [], [], {}
    rank_refs, post_books, opening = {}, {}, []
    counts, gates = Counter(), Counter()
    for ident, kind, origin, raw in db.execute(sql(query), (symbol, *kinds, *args[1:])):
        p = json.loads(raw)
        at = time_or_none(origin)
        if kind == "paper_entry_event":
            if p.get("stage") in ("first_book", "qualified_book") and p.get("ref"):
                post_books[p["ref"], p.get("family"), p["stage"]] = (at,p)
        elif kind == EVENT:
            scans.append((at, p))
            if p.get("rank_attempt_id"):
                rank_refs[p["rank_attempt_id"]] = (ident, origin)
            for family, view in (p.get("opening_trend_diagnostics") or {}).items():
                if family in ("original", "early"):
                    opening.append(dict(time_et=_et(at), family=TRACKS[family], flow=view["confirmation"],
                                        score=view["score"], flow_wait=view["flow_wait"],
                                        other_checks=" · ".join(view["other_gates"])))
            kli = p.get("kli_opening_diagnostics") or {}
            if "shadow_setup_passed" in kli:
                opening.append(dict(time_et=_et(at), family=TRACKS["kli"], flow=kli["flow_condition"],
                                    score=p["stages"]["kli"]["score"], price_confirmed=kli["price_only_confirmed"],
                                    other_checks=" · ".join(kli.get("independent_blocks", [])),
                                    setup_only=kli["shadow_setup_passed"]))
            phases = dict(p["families"])
            if p.get("profile_default"):
                for family in PROFILE_KINDS:
                    phases.setdefault(family, p["profile_default"])
            for family, phase in phases.items():
                counts[(family, phase)] += 1
                reasons = set(p.get(family + "_reasons", []))
                if family in PROFILE_KINDS and family not in p["families"] and p.get("profile_reason"):
                    reasons.add(p["profile_reason"])
                for field in ("rank_gate", "capacity_gate"):
                    reasons.add(p.get("stages", {}).get(family, {}).get(field))
                gates.update((family, reason) for reason in reasons if reason)
            for family, ref in p.get("refs", {}).items():
                queued.setdefault(ref, (family, time_or_none(p.get("queued_at", {}).get(family)) or at, p))
        elif kind == "gemini_entry":
            plan = p.get("plan") or {}
            if (plan.get("standalone_abc") is True and plan.get("paper_producer") == "standalone"
                    and plan.get("symbol") == symbol and plan.get("session") == str(session)):
                queued[ident] = ("abc", at, {"stages": {"abc": stages(plan, symbol, at)}})
        elif kind in PROFILE_KINDS or kind == "chart_match_entry":
            if p.get("paper_producer") == "standalone" and p.get("paper_only") is True:
                family = "chart_match" if kind == "chart_match_entry" else kind
                queued.setdefault(ident, (family, at, {}))
        elif kind in ("early_paper_entry", "kli_paper_entry"):
            if (p.get("plan") or {}).get("paper_producer") == "standalone":
                family = "early" if kind == "early_paper_entry" else "kli"
                queued.setdefault(ident, (family, at, {}))
        elif p.get("paper_producer") == "standalone" and p.get("paper_only") is True:
            plan = {**p["plan"], "model": p.get("model") or p["plan"].get("model")}
            candidates.append({"time_et": _et(at), **stages(plan, symbol, at), "state": p.get("decision_status") if p.get("decision_status") in STATUSES else None,
                               "gates": _reasons(plan, ("blocks", "missing")), "queued": bool(p.get("entry_alert_id"))})
            if p.get("entry_alert_id"):
                queued.setdefault(p["entry_alert_id"], ("original", at, {}))
    # In a timestamp tie the candidate can sort before its scan. Prefer the matched scan for research.
    for at, scan in scans:
        for family, ref in scan.get("refs", {}).items():
            queued[ref] = (family, queued[ref][1], scan)
    ledger = {}
    for ident, updated, raw in db.execute(sql("SELECT id,updated,body FROM qd_paper_trade WHERE session=?"), (str(session),)):
        if ident in queued:
            ledger[ident] = (updated, raw)
    timelines, groups = [], defaultdict(list)
    for ref, (family, at, scan) in sorted(queued.items(), key=lambda item: (item[1][1], item[0])):
        row = ledger.get(ref)
        state = ledger_evidence(row, symbol, family, at, None)
        ts = time_or_none(state.get("opened_at"))
        trade = json.loads(row[1]) if row and ts else {}
        pnl = realized(trade) if state.get("position_state") == "CLOSED" and trade.get("fills") else None
        def book(stage):
            saved, event = post_books.get((ref, TRACKS[family], stage), (None, {}))
            observed = event.get("book") or {}
            market = time_or_none(observed.get("quote_at"))
            if (market and saved and at <= market <= saved and time_or_none(event.get("queued_at")) == at
                    and event.get("contract") and event.get("contract") == observed.get("contract")
                    and (not trade.get("contract") or trade["contract"] == event["contract"])):
                return observed
            return {}
        first, passed = book("first_book"), book("qualified_book")
        venue = trade.get("entry_quote_source")
        stage = scan.get("stages", {}).get(family, {})
        bar_at = time_or_none(stage.get("entry_bar"))
        delay = (at-bar_at).total_seconds() if bar_at and bar_at <= at else None
        timelines.append({"family": TRACKS[family], "reservation_id": ref, "queued_et": _et(at), "state": state["phase"],
                          "ledger": state.get("position_state"), "reason": state["blocker"],
                          "filled_et": _et(ts), "closed_et": _et(trade.get("closed")), "contract": state.get("contract") or stage.get("contract"),
                          "first_book_et":_et(first.get("quote_at")),
                          "first_book_venue":first.get("source") if first.get("source") in ("Webull","Schwab") else None,
                          "first_book_gate":first.get("gate") if first.get("gate") in (
                              "missing_ask","missing_size","ask_above_limit","wide_spread","size_or_capacity","passed","invalid_receipt","unverified_book") else None,
                          "first_passing_book_et":_et(passed.get("quote_at")),
                          "entry_source":venue if venue in ("Webull","Schwab") else None,
                          "quantity":numeric(trade.get("qty")),
                          "entry_ask": state.get("entry_ask"), "setup_to_queue_s": delay,
                          "queue_to_fill_s": (ts-at).total_seconds() if ts else None, "net_pnl": pnl})
        if family in ("chart_match", "abc"):
            if family == "abc":
                timelines[-1]["family"] = "A/B/C paper"
            timelines[-1].update({key: state.get(key) for key in ("entry_debit","estimated_risk","risk_limit")})
            continue
        if family in PROFILE_KINDS:
            continue
        profile = scan.get("session_profile") or {}
        for window in ("prior", "developing"):
            test = profile.get("tests", {}).get(family, {}).get(window) or {}
            support = test.get("supported")
            method = (profile.get(window) or {}).get("method")
            group = (TRACKS[family], stage.get("setup"), window, method, profile.get("instrument"))
            groups[group].append((support, pnl, delay))
    comparisons = []
    for (family, setup, window, method, instrument), rows in groups.items():
        known = [(passed, pnl) for passed, pnl, _ in rows if passed is not None and pnl is not None]
        delays = [d for _, _, d in rows if d is not None]
        kept_delays = [d for passed, _, d in rows if passed and d is not None]
        comparisons.append({"family": family, "setup": setup, "profile": window, "method": method,
                            "instrument": instrument, "mean_setup_to_queue_s": mean(delays) if delays else None,
                            "confirmed_mean_setup_to_queue_s": mean(kept_delays) if kept_delays else None, "reservations": len(rows), "matched_closed": len(known),
                            "baseline_net": round(sum(p for _, p in known), 2) if known else None,
                            "confirmed_subset_net": round(sum(p for passed, p in known if passed), 2) if known else None,
                            "excluded_winners": sum(not passed and p > 0 for passed, p in known),
                            "excluded_losers": sum(not passed and p < 0 for passed, p in known)})
    from profile_review import review
    try:
        research = review(symbol, session, scans, timelines)
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError):
        # A malformed optional study must never block the existing session review.
        research = None
    latest = {k: v for k,v in scans[-1][1].items() if k != "profile_shadow"} if scans else None
    return {"rankings": _ranking_rows(db, sql, symbol, args, rank_refs), "opening": opening,
            "latest_scan": latest, "profile_research": research, "setups": setup_review(scans), "scan_count": len(scans), "first_scan_et": _et(scans[0][0]) if scans else None,
            "last_scan_et": _et(scans[-1][0]) if scans else None, "candidates": candidates, "intents": timelines,
            "phases": [{"family": TRACKS[f], "phase": p, "scans": n} for (f,p), n in counts.items()],
            "gates": [{"family": TRACKS[f], "gate": g, "scans": n} for (f,g), n in gates.most_common()],
            "comparison": comparisons}


def setup_review(scans, *, future_bars=None):
    """Observe later cash bars for distinct frozen setups, without estimating option returns."""
    bars = {}
    # Historical bars supply labels only. They never replace frozen setup inputs,
    # change the decision clock, or fill a gap using another price provider.
    for source, rows in (future_bars or {}).items():
        if source not in ("Schwab", "Webull", "Tradytics"):
            continue
        for bar in rows:
            start = time_or_none(bar.get("time_utc"))
            if (start and not start.second and not start.microsecond and valid_bar(bar)
                    and not bar.get("forming") and bar.get("closed") is not False):
                bars[source, start+MINUTE] = {k:bar[k] for k in ("open","high","low","close")}
    historical = set(bars)
    setups = {}
    observations = defaultdict(list)
    for at, scan in scans:
        close = time_or_none(scan.get("bar_at"))
        source = scan.get("source")
        bar = scan.get("observed_bar")
        if source and close and close <= at and valid_bar(bar):
            key = source, close
            if key not in historical:
                if key in bars and bars[key] != bar:
                    bars[key] = None
                else:
                    bars[key] = bar
        for family, stage in scan.get("stages", {}).items():
            anchor = stage.get("entry_bar")
            side, target, stop, entry, hold = (stage.get(k) for k in ("direction", "target", "stop", "entry", "hold"))
            if not (source and anchor and stage.get("setup") and side in (1,-1) and entry and target and stop
                    and side*(target-entry) > 0 and side*(entry-stop) > 0 and hold and 1 <= hold <= 60):
                continue
            key = (source, family, stage["setup"], side, anchor, target, stop)
            setups.setdefault(key, (at, stage, scan))
            observations[key].append((at, scan.get("session_profile") or {}))
    rows = []
    for (source, family, setup, side, anchor, target, stop), (at, stage, scan) in setups.items():
        start = ceil_minute(at)
        deadline = at + int(stage["hold"])*MINUTE
        outcome = "insufficient coverage"
        covered = 0
        last_clear = at
        # An enclosing partial minute can rule out a touch. If it crosses a barrier,
        # its OHLC cannot locate the touch on either side of the decision/deadline.
        for i in range(int(stage["hold"])+1):
            end = start + i*MINUTE
            if end <= at or end-MINUTE >= deadline:
                continue
            observed = bars.get((source, end))
            if not observed:
                break
            result = target_before_stop([observed], side, target, stop)
            partial = end-MINUTE < at or end > deadline
            if not partial:
                covered += 1
            if result != "neither":
                outcome = "ambiguous partial minute" if partial else result
                break
            last_clear = min(end, deadline)
            if end >= deadline:
                outcome = "neither"
        profile = scan.get("session_profile") or {}
        tests = profile.get("tests", {}).get(family, {})
        delays = {}
        for window in ("prior", "developing"):
            method = (profile.get(window) or {}).get("method")
            if method and tests.get(window, {}).get("supported") is not None:
                for later, later_profile in observations[(source, family, setup, side, anchor, target, stop)]:
                    if later > last_clear:
                        break
                    if (later_profile.get("instrument") == profile.get("instrument")
                            and (later_profile.get(window) or {}).get("method") == method
                            and later_profile.get("tests", {}).get(family, {}).get(window, {}).get("supported") is True):
                        delays[window] = (later-at).total_seconds()
                        break
        rows.append({"time_et": _et(at), "family": TRACKS[family], "setup": setup, "state": stage.get("status"),
                     "gate": " · ".join(scan.get(family + "_reasons", [])),
                     "rank_gate": stage.get("rank_gate"), "capacity_gate": stage.get("capacity_gate"),
                     "contract": stage.get("contract"), "score": stage.get("score"),
                     "model_tp1": stage.get("model_tp1"), "baseline_tp1": stage.get("baseline_tp1"),
                     "quote_age_s": stage.get("quote_age_s"), "phase": scan["families"].get(family), "source": source, "target": target, "stop": stop,
                     "direction":side, "entry":stage["entry"], "hold_minutes":stage["hold"], "entry_bar_at":anchor,
                     "underlying_path": outcome, "complete_minutes": covered,
                     "prior_confirmation_delay_s": delays.get("prior"),
                     "developing_confirmation_delay_s": delays.get("developing"),
                     "prior_support": (tests.get("prior") or {}).get("supported"),
                     "developing_support": (tests.get("developing") or {}).get("supported"),
                     "prior_room_r": (tests.get("prior") or {}).get("room_r"),
                     "developing_room_r": (tests.get("developing") or {}).get("room_r"),
                     "profile_source": profile.get("instrument"), "profile_coverage": profile.get("coverage"),
                     "prior_method": (profile.get("prior") or {}).get("method"),
                     "developing_method": (profile.get("developing") or {}).get("method")})
    return rows


def review_panel(connect, symbol, day):
    from contextlib import closing
    import streamlit as st
    from paper_worker_report import _StatusReader
    key = symbol, day
    cached = st.session_state.get("paper_evidence_cache")
    if cached and cached[0] == key and time.monotonic() - cached[1] < 60:
        report = cached[2]
    else:
        with closing(connect()) as db:
            journal = _StatusReader(db)
            with journal.connection():
                if journal.dsn:
                    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                else:
                    db.execute("BEGIN")
                report = session_report(db, journal.sql, symbol, day)
        st.session_state["paper_evidence_cache"] = (key, time.monotonic(), report)
    st.caption(f"{symbol} · {report['scan_count']} saved worker scans · "
               f"{report['first_scan_et'] or '—'} to {report['last_scan_et'] or '—'}")
    if report.get("latest_scan"):
        last = report["latest_scan"]
        st.caption(f"Worker {last.get('scan_worker_revision') or '—'} · watchlist {last.get('scan_watchlist_revision') or '—'} · "
                   f"refresh {_et(last.get('scan_watchlist_refreshed_at')) or '—'}")
        if last.get("session_profile"):
            st.json(last["session_profile"], expanded=False)
    from profile_review import panel
    panel(st, report.get("profile_research"))
    if not report["scan_count"]:
        st.caption("Full scan history unavailable. Previously saved standalone candidates can still be inspected.")
    if report["rankings"]:
        st.caption("Rejection counts include separate venue evaluations before deduplication. "
                   "Omitted counts refer to individual books. Older scans may lack strike-group counts.")
        if any(row.get("best_recorded_rejected_rr") is not None for row in report["rankings"]):
            st.caption("Best recorded rejected R/R compares modeled target reward with stressed loss after costs "
                       "for near-money options. Historical samples can omit some quotes.")
    if report["opening"]:
        st.caption("Opening shadow checks preserve the recorded score. KLI tests the setup only. "
                   "Original and Early show other recorded blockers when the premium wait is set aside.")
    if report["intents"]:
        st.caption("First book means the first observed post-reservation quote reaching the entry checks. "
                   "Passing a quote check does not guarantee a fill. Blank fields indicate unobserved evidence.")
    for key, label in (("candidates", "Saved Original candidates"), ("intents", "Reservations and fills"),
                       ("rankings", "Option ranking attempts"), ("opening", "First 30 minutes • shadow checks"),
                       ("phases", "Strategy decisions"), ("gates", "Recorded blockers"),
                       ("setups", "Frozen setups and subsequent underlying price path"),
                       ("comparison", "Volume-profile comparison on matched paper fills")):
        if report[key]:
            st.write(label)
            st.dataframe(report[key], hide_index=True, width="stretch")
    if not report["intents"]:
        st.caption("No linked standalone reservations found in the available records.")


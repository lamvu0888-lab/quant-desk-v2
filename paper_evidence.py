"""Session-scoped paper evidence and matched, observational volume-profile comparisons."""
from collections import Counter, defaultdict
from statistics import mean
import json
import time
from data_utils import DataError
from kli_review import MINUTE, target_before_stop, valid_bar

from contract_sources import BROKER_SOURCE_MISMATCH, SIMULATED_BROKER_QUOTE
from ema_trend import EMA_PULLBACK
from instrument_universe import OCC, root_matches
from live_chain import occ_info
from market_session import ET, rth_bounds
from option_quotes import EXECUTION_QUOTE_SECONDS
from paper_engine import ceil_minute, realized
from paper_scan_health import FILL_REASONS, STATUSES, TRACKS, _reasons, _stamp, ledger_evidence
from structural_risk import MULTIPLE_SIZE_LIMITS, PRICE_REASONS, SIZE_REASONS
from terminal_data import numeric, time_or_none

EVENT = "paper_scan_event"
SETUPS = {EMA_PULLBACK, "Breakout and retest", "Breakout close", "Breakout watch", "Range reversal",
          "Range reversal watch", "VWAP reclaim", "VWAP rejection", "Liquidity sweep reclaim",
          "Liquidity sweep rejection", "Failed breakout and liquidity trap", "Early confirmed breakout",
          "Key level rejection", "Key level bounce"}
CAPACITY = FILL_REASONS | {"Waiting for a current paper worker heartbeat", "Paper risk ledger unavailable",
                           "Paper risk ledger unreadable"}
RANK_REASONS = CAPACITY | set(SIZE_REASONS.values()) | set(PRICE_REASONS.values()) | {MULTIPLE_SIZE_LIMITS, "Stale quote", "No quote timestamp", "Delayed quote", "Wide spread",
    BROKER_SOURCE_MISMATCH, SIMULATED_BROKER_QUOTE,
    "Waiting for an aligned directional plan with no active block.",
    "No usable broker option chain for the listed expirations.", "Waiting for a verified listing of expirations.",
    "Chain was not available at the decision timestamp.", "Broker option chain refresh on cooldown.",
    "Underlying cash quote expired during contract ranking.",
    "Selected contract quote expired while evaluating this snapshot.", "Waiting for a current underlying quote.",
    "No verified remaining daily paper loss capacity.", "Spread or single-contract debit exceeds the paper limit.",
    "Insufficient completed price history for the shared path model."}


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
    query = """SELECT id,kind,origin,payload FROM qd25_observation WHERE symbol=?
        AND kind IN ('paper_scan_event','candidate','early_paper_entry','kli_paper_entry') AND origin>=? AND origin<? ORDER BY origin,id"""
    args = (symbol, opened.isoformat(timespec="microseconds"), closed.isoformat(timespec="microseconds"))
    scans, candidates, queued = [], [], {}
    counts, gates = Counter(), Counter()
    for ident, kind, origin, raw in db.execute(sql(query), args):
        p = json.loads(raw)
        at = time_or_none(origin)
        if kind == EVENT:
            scans.append((at, p))
            for family, phase in p["families"].items():
                counts[(family, phase)] += 1
                reasons = set(p.get(family + "_reasons", []))
                for field in ("rank_gate", "capacity_gate"):
                    reasons.add(p.get("stages", {}).get(family, {}).get(field))
                gates.update((family, reason) for reason in reasons if reason)
            for family, ref in p.get("refs", {}).items():
                queued.setdefault(ref, (family, time_or_none(p.get("queued_at", {}).get(family)) or at, p))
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
        trade = json.loads(row[1]) if row and state.get("position_state") == "CLOSED" else {}
        pnl = realized(trade) if isinstance(trade.get("fills"), list) and trade["fills"] else None
        stage = scan.get("stages", {}).get(family, {})
        bar_at = time_or_none(stage.get("entry_bar"))
        delay = (at-bar_at).total_seconds() if bar_at and bar_at <= at else None
        timelines.append({"family": TRACKS[family], "queued_et": _et(at), "state": state["phase"],
                          "ledger": state.get("position_state"), "reason": state["blocker"],
                          "filled_et": _et(ts), "contract": state.get("contract") or stage.get("contract"),
                          "entry_ask": state.get("entry_ask"), "setup_to_queue_s": delay,
                          "queue_to_fill_s": (ts-at).total_seconds() if ts else None, "net_pnl": pnl})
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
    return {"latest_scan": scans[-1][1] if scans else None, "setups": setup_review(scans), "scan_count": len(scans), "first_scan_et": _et(scans[0][0]) if scans else None,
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
    if not report["scan_count"]:
        st.caption("Full scan history unavailable. Previously saved standalone candidates can still be inspected.")
    for key, label in (("candidates", "Saved Original candidates"), ("intents", "Reservations and fills"),
                       ("phases", "Strategy decisions"), ("gates", "Recorded blockers"),
                       ("setups", "Frozen setups and subsequent underlying price path"),
                       ("comparison", "Volume-profile comparison on matched paper fills")):
        if report[key]:
            st.write(label)
            st.dataframe(report[key], hide_index=True, width="stretch")
    if not report["intents"]:
        st.caption("No linked standalone reservations found in the available records.")

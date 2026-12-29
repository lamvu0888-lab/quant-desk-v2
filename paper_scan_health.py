"""A compact, display-only account of the standalone worker's last scan."""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import psycopg
from chart_match_strategy import NAME as CHART_MATCH
from gemini_advisor import SHADOW
from market_session import ET
from profile_books import PROFILE_KINDS
from paper_plan_history import PRICE_SOURCES, display_plans, historical_plan, observations_at
from cash_pair import CASH_STATES
from instrument_universe import FEATURES, OCC, is_security, root_matches
from live_chain import occ_info

from data_utils import DataError, utc
from terminal_data import numeric, time_or_none

KIND = "paper_scan_health"
SCOPE = "latest"
MAX_AGE = timedelta(minutes=3)
WAITING = {
    "no_watchlist": "No verified paper watchlist is available to this scan.",
    "stale_watchlist": "The worker could not verify current watchlist access; new paper entries are paused.",
    "no_prices": "No provider returned readable matching cash price inputs.",
    "invalid_plan": "This scan did not produce a usable live evaluation.",
    "scan_error": "The worker could not finish the scan. Check the paper worker logs.",
    "evaluated": "Worker checked this ticker. A qualified setup is not a fill.",
}
FLOW = {
    "Aligned": "Tradytics flow and the completed 5-minute price candle match.",
    "Flow late": "Tradytics flow is behind the latest completed 5-minute candle.",
    "Waiting for matching price close": "Tradytics flow has not matched a completed price candle.",
    "Feed unavailable": "Tradytics options flow is unavailable.",
    "Reported delay": "Tradytics options flow reports a delay.",
    "Waiting for flow": "No completed Tradytics options-flow window yet.",
    "Paused": "Options-flow polling was paused.",
}
DEALER_STATES = {
    "Verified", "Paused", "Provider error", "Waiting for data", "Delayed or stale",
    "Invalid exposure metadata", "Invalid model or receipt time", "Invalid exposure as-of time",
    "Wrong exposure session", "Missing or stale observation time", "Missing or unexpected exposure unit",
    "Exposure scope mismatch", "Invalid or stale model spot time", "Invalid exposure rows",
    "Invalid or mismatched exposure row", "Duplicate strike in response",
}
SOURCES = PRICE_SOURCES
STATUSES = {"WAIT", "AVOID", "GET READY", "ENTER LONG", "ENTER SHORT",
            "WAITING FOR KEY LEVEL", "APPROACHING KEY LEVEL", "REACTION DEVELOPING",
            "REVERSAL WATCH", "BREAKOUT WATCH", "LIQUIDITY TRAP WATCH", "PAPER CANDIDATE",
            "EARLY PAPER CANDIDATE", "EARLY MOVE DETECTED", "MANAGE", "EXIT"}


def _stamp(value):
    at = time_or_none(value)
    return utc(at).isoformat() if at else None


# Only canonical text can leave the worker. Source/library errors may include URLs,
# identifiers or account data, even when they are included in a strategy's reasons.
REASONS = {
    "target reward is below 1.35 times stressed stop loss": "Target reward is below 1.35 times stressed stop loss after costs.",
    "stale quote": "Stale quote",
    "ten contiguous": "Ten contiguous five-minute bars and a readable price regime required",
    "recent completed 1-minute": "Recent completed one-minute candles missing",
    "recent completed 3-minute": "Recent completed three-minute candles missing",
    "recent completed 5-minute": "Recent completed five-minute candles missing",
    "warm up": "EMA warm-up incomplete",
    "tradable minutes": "Insufficient session time",
    "fresh completed": "Fresh completed cash candles required",
    "setup candle close or later": "Quote precedes setup close",
    "kli cash quote exceeds 30 seconds": "KLI cash quote exceeds 30 seconds",
    "nearest listed expiration": "Nearest listed option expiration unavailable",
    "cash quote": "Verified cash quote required",
    "regular-session price": "Fresh regular-session price required",
    "fresh webull price": "Fresh Webull quote required",
    "schwab": "Schwab cash source did not pass verification",
    "matching completed 5-minute": "Synchronized five-minute price and flow required",
    "session flow": "Insufficient session flow or candles",
    "price and options flow disagree": "Price trend and options premium direction disagree",
    "recent breakout failed": "Breakout failed back inside the range",
    "rejected the range edge": "Range rejection opposes setup direction",
    "no longer confirms the completed": "Cash quote no longer confirms completed entry candle",
    "completed candle confirming": "Completed entry trigger candle required",
    "too far beyond the trigger": "Price too extended from the trigger",
    "ai target-room review": "ChatGPT marks this strategy unsuitable for the current regime/hour",
    "ai target-room geometry": "Verified room cannot meet the current ChatGPT target requirements",
    "ai target-room hour/session": "ChatGPT review expired before fill",
    "ai target-room regime or watchlist": "ChatGPT regime or watchlist permission changed before fill",
    "r from entry": "Structural level limits remaining reward",
    "less than 1r of headroom": "Expected-move band leaves less than 1R headroom",
    "regular-session cash quote": "Fresh regular-session cash quote required",
    "range reversals retain": "Range reversal requires standard confirmation",
    "current regular-session price": "Current regular-session quote and latest closed minute required",
    "price polling is paused": "Cash price polling paused",
    "directional 5-minute": "Five-minute EMA trend not confirmed",
    "same direction on two": "Two consecutive five-minute price closes not aligned",
    "options-flow intervals": "Two completed options-flow intervals did not confirm",
    "options-flow confirmation": "Directional options flow not confirmed",
    "consecutive aligned 1m": "Three aligned one-minute premium bins above floor required",
    "three synchronized observed": "Three matching directional footprint minutes required",
    "confirmed directional 5m": "Directional five-minute trend required",
    "directional momentum outside": "Directional momentum outside the range required",
    "aligned 3m and 1m": "One- and three-minute timing not aligned",
    "accelerating 1m": "Accelerating one-minute momentum required",
    "entry trigger and hold": "One-minute trigger and hold required",
    "entry trigger": "Entry trigger not confirmed",
    "confirmed favorable swing": "Structural stop requires a confirmed swing",
    "protective stop is invalid": "Structural stop invalid or wider than 2.25 ATR",
    "directional price momentum": "Directional five-minute momentum required",
    "held break": "Sustained move or held break required",
    "still being tracked": "Prior paper setup is still active",
    "distinct setup": "Previously recorded setup",
    "cooldown": "Duplicate setup or ticker cooldown",
    "awaiting a directional reaction": "Directional reaction at a pre-existing zone not confirmed",
    "verified key levels": "Verified level and positive ATR required",
    "minimum strength": "No zone meets minimum strength",
    "contiguous completed reaction": "Contiguous reaction candles required",
    "structural reward/risk": "Insufficient target room, risk/reward or holding time",
    "extended from the level": "Entry extended from zone or stop",
    "lost the trigger": "Trigger or structural stop invalidated",
    "synchronized completed directional": "Selected price/flow confirmation window not satisfied",
    "directional momentum and breakout participation": "Opening fallback needs two closes, momentum and breakout participation when applicable",
    "opening exception": "Opening fallback requires two closes, observed footprint and momentum",
    "opposes the reaction": "Observed footprint opposes the setup",
    "breakout needs participation": "Breakout participation missing",
    "reversal needs": "Opposing pressure or momentum has not turned",
    "review the executable option premium": "Executable option premium requires review",
    "exact-expiry": "Executable exact-expiry quote required",
    "contract": "Contract selection, liquidity or executable quantity gate",
    "reward/risk": "Insufficient reward/risk or premium review required",
    "both price-path models estimate negative expectancy": "Both price-path models have negative upper expectancy bounds",
    "price-path": "Price-path forecast gate",
    "negative realized": "Historical net expectancy gate",
    "differ materially": "Probability models disagree",
    "premium requires": "Executable option premium requires review",
    "daily a/b/c plan pending": "A/B/C plan publication pending",
    "no published plan": "No published plan for this symbol and session",
    "completed after plan publication": "Fresh completed trigger after publication required",
    "scenario trigger": "Scenario trigger not cleared",
    "calls for": "Detected setup differs from published scenario",
    "distinct eligible cash levels": "Fewer than three eligible cash levels",
    "cash history": "Incomplete verified cash history",
    "could be read": "No verified cash source",
    "cash quote and completed": "Matching cash quote and completed candles required",
    "plan window closed": "Plan window closed before queuing",
    "complete this exact-symbol": "Exact-symbol scan incomplete",
    "same-source": "Matching verified quote and candle source required",
    "same source": "Matching verified quote and candle source required",
    "eligible executable option": "Executable option not qualified",
    "qualified executable option": "Executable option or verified risk capacity missing",
    "evidence score below": "Evidence below the strategy entry minimum",
    "unavailable": "Required verified input unavailable",
}
# Ledger reasons are engine-owned literals. Match exact phrases or the known
# compound timeout prefix; do not display unrecognized provider messages.
FILL_REASONS = {
    "Invalid standalone A/B/C paper authorization or contract risk check",
    "Standalone ABC comparison disabled or scenario ID missing",
    "New chart match paper entries are paused", "Another position is open for this chart match and ticker",
    "New profile paper entries are paused", "Another position is open for this profile setup and ticker",
    "Waiting for fresh watchlist permission for this ticker", "Fill window elapsed without fresh watchlist permission",
    "Watchlist permission changed during paper fill verification", "Waiting for the originating ticker and cash price provider",
    "Waiting for a paper fill", "Paper trading disabled for ticker", "Synthetic data excluded from paper execution",
    "Daily paper loss stop", "Invalid Trade Plan or unsupported option root", "Opening broker-confirmation entry window elapsed",
    "Underlying no longer inside entry setup", "Scenario reward/risk fell below the minimum at fill time",
    "WAIT for a structural stop and stressed exact-contract valuation", "Opening broker-confirmation entry window elapsed during lookup",
    "Ranked contract expired during executable quote verification", "Entry window elapsed during lookup",
    "Waiting for current underlying price", "Waiting for a fresh post-alert executable quote on the ranked contract",
    "Waiting for executable bid and ask size on the selected contract",
    "Executable ask exceeds the ranked entry limit", "Executable spread exceeds the 20% maximum",
    "Insufficient executable size or available contract slots", "Open positions consume the two-contract limit",
    "Dollar-risk, executable size or debit budget cannot cover a contract", "New KLI paper entries are paused",
    "An active account strategy already holds this ticker", "Another Gemini paper position is open for this ticker",
    "Scenario superseded before the paper fill", "Waiting for verified market data", "Webull or market feed temporarily unavailable",
    "Waiting for fresh executable bid marks on open paper positions", "Open paper risk consumes the remaining daily loss capacity",
    "Open positions consume the account debit or two-contract limit", "Ranked contract or originating market quote has expired",
    "No qualified live-data contract recommendation for this setup", "Ranked series has reached its last tradable time",
    "Only a scenario was available when the paper ledger size was checked", "The approved contract scenario differs from the current Trade Plan",
    "Ranked contract identity, quote or quantity is invalid", "Ranked OCC identity or contract specifications are inconsistent",
}
TRACKS = {"original": "Original", "early": "Early 3m", "kli": "Key Level Intelligence"}
PAPER_TRACKS = {**TRACKS, **PROFILE_KINDS, "chart_match": CHART_MATCH}
# A/B/C records comparison decisions separately from the baseline scan families.
AUDIT_TRACKS = {**PAPER_TRACKS, "abc": SHADOW}
INTENTS = "paper_scan_last_intent"
DB_ERRORS = (sqlite3.Error, psycopg.Error, OSError, ValueError)


def _choice(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def _reasons(record, fields):
    if not record:
        return []
    labels = []
    for field in fields:
        rows = record.get(field) or []
        for value in ([rows] if isinstance(rows, str) else rows):
            if not isinstance(value, str):
                continue
            label = next((label for fragment, label in REASONS.items() if fragment in value.lower()), None)
            match = re.fullmatch(r"Evidence(?: score)? (\d{1,3})/100 is below (\d{1,3})\.", value)
            if match and 0 <= int(match[1]) < int(match[2]) <= 100:
                label = f"Evidence score {int(match[1])}/{int(match[2])} required"
            label = label or "Strategy gate unclassified"
            if label not in labels:
                labels.append(label)
    score, minimum = numeric(record.get("score")), numeric(record.get("entry_minimum"))
    if score is not None and minimum is not None and 0 <= score < minimum <= 100:
        message = f"Evidence score {score:g}/{minimum:g} required"
        if message not in labels:
            labels.append(message)
    return labels[:6]


def _diagnostics(plan):
    feeds = {}
    for interval in ("1m","5m"):
        row = (plan.get("flow_diagnostics") or {}).get(interval)
        if not isinstance(row, dict):
            continue
        feeds[interval] = {k: _stamp(row.get(k)) for k in ("expected_close","latest_close","received_at","price_close")}
        feeds[interval].update(source=_choice(row.get("source"), {"Tradytics"}), interval=interval,
            required=numeric(row.get("required")), available=numeric(row.get("available")),
            state=_choice(row.get("status"), {"fresh","late","stale","missing","delayed","disabled","quota_blocked","error","mismatched"}),
            confirmation=_choice(row.get("confirmation"), {"confirmed","contrary","mixed","below_floor","missing_bins","not_evaluated","no_direction","floor_unavailable"}))
    return feeds


def _opening_diagnostics(kli, plan, source, now):
    from kli_engine import MODES, opening_fallback_window
    from market_session import rth_bounds
    from v3_provenance import display_plan

    raw = kli.get("opening_diagnostics")
    if (not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1
            or not now or time_or_none(kli.get("scan_at")) != now
            or kli.get("symbol") not in ("SPX", "SPY", "QQQ") or kli["symbol"] != plan.get("symbol")
            or source not in SOURCES or source != kli.get("source") or source != plan.get("source")
            or display_plan(kli) or display_plan(plan)):
        return None
    day = now.astimezone(ET).date()
    if kli.get("session") != str(day) or not opening_fallback_window(now, rth_bounds(day)):
        return None
    stage = _choice(raw.get("stage"), {"cash_inputs", "looking_for_reaction", "reaction_matched", "confirmation_evaluated"})
    if not stage:
        return None
    evidence = {"version": 1, "stage": stage}
    if stage == "confirmation_evaluated":
        direction = ("missing", "flat", "aligned", "opposing")
        evidence.update(flow_5m=_choice(raw.get("flow_5m"), direction),
                        net_5m=numeric(raw.get("net_5m")), flow_floor=numeric(raw.get("flow_floor")),
                        standard_mode=_choice(raw.get("standard_mode"), MODES))
        for key, parse in (("net_1m", numeric), ("flow_1m", lambda value: _choice(value, direction))):
            values = raw.get(key)
            if isinstance(values, list) and len(values) == 3:
                evidence[key] = [parse(v) for v in values]
        for key in ("standard_confirmed", "all_flow_missing", "no_flow_exception_available", "two_closes_held",
                    "directional_momentum", "breakout_participation", "price_only_confirmed", "footprint_confirmed",
                    "fallback_confirmed"):
            evidence[key] = raw.get(key) if type(raw.get(key)) is bool else None
        if type(raw.get("shadow_setup_passed")) is bool:
            evidence.update(shadow_setup_passed=raw["shadow_setup_passed"],
                            flow_condition=_choice(raw.get("flow_condition"), {
                                "missing", "opposing", "uncalibrated", "partial", "aligned", "mixed"}),
                            minimum_score=numeric(raw.get("minimum_score")), min_reward_r=numeric(raw.get("min_reward_r")),
                            reward_r=numeric(raw.get("reward_r")))
            allowed = ("cash_source", "trigger_or_stop", "extended", "target_room", "footprint", "score")
            if isinstance(raw.get("independent_blocks"), list):
                evidence["independent_blocks"] = [k for k in allowed if k in raw["independent_blocks"]]
    return evidence


def _opening_trend(plan, modes, source, now, feeds):
    """Remove only the recorded flow wait from the reason list, never from a live decision."""
    from early_flow import FLOW_WAITS
    from kli_engine import opening_fallback_window
    from market_session import rth_bounds
    from v3_provenance import display_plan
    if (not now or source not in ("Schwab", "Webull") or plan.get("source") != source or display_plan(plan)
            or plan.get("symbol") not in ("SPX", "SPY", "QQQ") or time_or_none(plan.get("detected")) != now
            or plan.get("session") != str(now.astimezone(ET).date())
            or not opening_fallback_window(now, rth_bounds(now.astimezone(ET).date()))):
        return None
    evidence = {}
    for family, interval, reasons, waits in (
        ("original", "5m", [*(plan.get("blocks") or []), *(plan.get("missing") or [])],
         FLOW_WAITS | {"Waiting for two aligned 5m premium closes."}),
        ("early", "1m", modes.get("reasons") or [],
         {"Three consecutive aligned 1m net premium bins above the participation floor required."}),
    ):
        checks = feeds.get(interval) or {}
        # Keep contrary or mixed flow explicit even when the floor is unavailable.
        blocked = [r for r in reasons if r not in waits]
        evidence[family] = dict(confirmation=checks.get("confirmation"),
                                flow_wait=len(blocked) < len(reasons),
                                other_gate_count=len(blocked),
                                other_gates=_reasons({"reasons":blocked}, ("reasons",)),
                                score=numeric(plan.get("score")), minimum_score=numeric(plan.get("entry_minimum")))
    return evidence


FUTURE_PRICE = {"Aligned completed candles", "Waiting for two matching completed futures candles",
                "Webull rejected the candle request","Waiting for verified zero-delay Webull candles",
                *(f"Webull HTTP 403 · {stage}" for stage in ("price", "candles", "contracts", "snapshot"))}
FUTURE_FOOTPRINT = {"Webull denied footprint access","Waiting for a verified contract",
                    "Waiting for three matching finalized footprint minutes","Observed footprint confirmed",
                    "Disabled · no footprint subscription"}


def _schwab_peer(plan, sig, now):
    """Record prices and signed samples independently. Never promote a sample to footprint."""
    from schwab_futures import SOURCE
    if plan.get("symbol") != "SPX" or not now:
        return {}
    end = now.replace(second=0, microsecond=0)
    ret = sig.get("cross_market") or {}
    proxy = plan.get("futures_cvd") or {}
    result = {}
    if (ret.get("source") == "Schwab" and ret.get("shadow") is True
            and time_or_none(ret.get("at")) == end and numeric(ret.get("change_pct")) is not None):
        result["price"] = _choice(ret.get("method"), {"streamed futures bars", "sampled futures return"})
    primary = _choice(proxy.get("primary"), {"ES", "MES"})
    leg = (proxy.get("legs") or {}).get(primary) or {}
    if (primary and proxy.get("source") == SOURCE and proxy.get("shadow") is True
            and time_or_none(proxy.get("at")) == end == time_or_none(leg.get("time"))
            and numeric(leg.get("cvd")) is not None and proxy.get("transport") in ("Level One", "REST")):
        result.update(cvd=proxy["transport"], primary=primary, at=end.isoformat())
    return result


def summary(phase, *, attempts=(), source=None, plan=None, early=None, kli=None,
            evaluated=False, early_error=False, kli_error=False, read=None, now=None, abc_enabled=None):
    # Never expose raw exceptions, provider payloads, prices, contracts or credentials
    # in the public dashboard. Translate existing scanner results into fixed labels.
    cash = []
    for check in attempts[:3]:
        name = check.get("source")
        if name not in SOURCES:
            continue
        reasons = check.get("reasons") or []
        joined = " ".join(reasons).lower()
        codes = check.get("cash_codes") or []
        if "worker_source_unconfigured" in codes:
            status = "Cash source unconfigured on paper worker"
        elif "worker_source_not_selected" in codes:
            status = "Cash source not selected on paper worker"
        elif not reasons:
            status = "Verified quote and cash candles"
        elif "candle close or later" in joined:
            status = "Cash quote is behind the setup candle"
        else:
            candles = "candle" in joined or "five-minute cash bar" in joined
            quotes = "quote" in joined or "webull price" in joined or "current tradytics regular-session price" in joined
            status = ("Cash quote and completed candles not verified" if quotes and candles else
                      "Completed cash candles not verified" if candles else
                      "Cash quote not verified" if quotes else "Cash inputs not verified")
        cash.append({"source": name, "status": status, "quote": _stamp(check.get("quote_at")),
                     "candle": _stamp(check.get("minute_close")), "quote_received_at": _stamp(check.get("quote_received_at")),
                     "bar_received_at": _stamp(check.get("bar_received_at")), "latest_5m_close": _stamp(check.get("latest_5m_close")),
                     "expected_minute_close": _stamp(check.get("expected_minute_close")),
                     "contiguous_1m": numeric(check.get("contiguous_1m")), "setup_lag_seconds":numeric(check.get("setup_lag_seconds")),
                     "quote_state": _choice(check.get("quote_state"), CASH_STATES),
                     "candle_state": _choice(check.get("candle_state"), CASH_STATES)})
        retained = [name for name in ("quote", "history") if name in (check.get("cooldown_cache_used") or [])]
        if retained:
            cash[-1]["cooldown_cache_used"] = retained
    plan = plan or {}
    timing = plan.get("feed_timing") or {}
    modes = (early or {}).get("confirmation_modes") or {}

    def status(value):
        return value if value in STATUSES else None

    data_reasons = plan.get("data_reasons") or []
    current = {"original": early or {}, "early": modes, "kli": kli or {}}
    family_phases = {}
    refs = {}
    for name, observation in current.items():
        intent = observation.get("paper_intent_id")
        prefix = {"original": "entry:", "early": "early-paper:", "kli": "kli-entry:kli-scan:"}[name]
        if (isinstance(intent,str) and intent.startswith(prefix)
                and re.fullmatch(r"[a-zA-Z0-9_:+ .()/%|\-]{1,256}", intent)):
            refs[name] = intent
        unavailable = (phase != "evaluated" or not observation or (not evaluated if name != "kli" else kli_error))
        blocked_data = (bool(data_reasons) if name != "kli" else
                        bool(observation.get("data_reasons")) or
                        any("same-source" in reason for reason in (observation.get("reasons") or [])))
        family_phases[name] = ("candidate queued" if name in refs else "data not ready" if phase == "no_prices" else "not scanned" if unavailable
                               else "data not ready" if blocked_data else "setup rejected")
    sig = plan.get("movement_v3") or {}
    futures = plan.get("futures_feed_status") or sig.get("futures_feed_status") or {}
    footprint = {root: {"price": _choice(v.get("price"), FUTURE_PRICE),
                        "footprint": _choice(v.get("footprint"), FUTURE_FOOTPRINT)}
                 for root in ("ES","MES") if isinstance(v := futures.get(root), dict)}
    pressure = {}
    for key, row in (plan.get("pressure_diagnostics") or {}).items():
        if not (isinstance(row, dict) and (key in ("ES","MES") or is_security(key) and key == plan.get("symbol"))):
            continue
        pressure[key] = {k: _stamp(row.get(k)) for k in ("expected_close","latest_close","received_at")}
        pressure[key].update(source="Webull", state=_choice(row.get("status"), {"aligned","missing","late","denied","unverified","error","disabled"}),
                             confirmed_minutes=numeric(row.get("confirmed_minutes")))
    cvd = plan.get("cvd_proxy") or {}
    schwab_peer = _schwab_peer(plan, sig, now)
    if not cvd and plan.get("symbol") == "SPX":
        cvd = {"quality":"sampled" if schwab_peer.get("cvd") else "unavailable", "close":schwab_peer.get("at")}
    stage_data = {}
    if now and (evaluated or kli):
        from paper_evidence import stages
        symbol = plan.get("symbol")
        if symbol:
            for family, record in current.items():
                if family == "early" and record:
                    record = {**{k: early.get(k) for k in ("setup", "direction", "entry_bar", "score", "entry", "tp1", "stop", "hold")}, **record}
                if record:
                    stage_data[family] = stages(record, symbol, now)
    independent = {}
    for root, record in ((read or {}).get("independent_footprints") or {}).items():
        if root in ("ES", "MES"):
            independent[root] = {"state": record["status"], "confirmed_minutes": record["confirmed_minutes"],
                                 "received_at": _stamp(record["received_at"]), "latest_close": _stamp(record["latest_close"])}
    result = {"target_room_review": (plan or {}).get("target_room_review"), "stages": stage_data, "independent_footprints": independent, "phase": phase if phase in WAITING else "scan_error",
            "queued_at": {f: _stamp((kli or {}).get("observed_at") if f == "kli" else now) for f in refs},
            "bar_at": _stamp((kli or {}).get("bar_at")),
            "observed_bar": {k: numeric(v) for k,v in ((kli or {}).get("ohlcv") or {}).items()
                             if k in ("open","high","low","close")},
            "families":family_phases, "refs":refs, "abc_enabled":abc_enabled is True,
            "setup_at":_stamp(plan.get("bar")), "entry_bar_at":_stamp(plan.get("entry_bar")),
            "feeds":_diagnostics(plan), "footprint":footprint, "pressure":pressure,
            "schwab_peer":schwab_peer,
            "cvd_quality":_choice(cvd.get("quality"), {"footprint","estimated","sampled","unavailable"}),
            "cvd_at":_stamp(cvd.get("close")), "source": source if source in SOURCES else None, "cash": cash,
            "flow": timing.get("flow_state") if timing.get("flow_state") in FLOW else None,
            "flow_at": _stamp(timing.get("flow_at")),
            "original": status((early or {}).get("status")) if evaluated else None,
            "early": status(modes.get("status")) if evaluated else None,
            "kli": status((kli or {}).get("status")),
            "original_reasons": _reasons(early, ("paper_suppression","blocks", "missing")) if evaluated else [],
            "early_reasons": _reasons(modes, ("reasons",)) if evaluated else [],
            "kli_reasons": _reasons(kli, ("paper_suppression","reasons", "missing")),
            "original_early_error": early_error, "kli_error": kli_error}
    if dealer_state := _choice(timing.get("dealer_state"), DEALER_STATES):
        result["dealer"] = {"state": dealer_state, "model_at": _stamp(timing.get("dealer_model_at")),
                            "received_at": _stamp(timing.get("dealer_received_at")),
                            "age_seconds": numeric(timing.get("dealer_age"))}
    if phase == "evaluated" and evaluated and not early_error and early:
        trend = _opening_trend(early, modes, source, now, result["feeds"])
        if trend:
            result["opening_trend_diagnostics"] = trend
    if phase == "evaluated" and not kli_error and kli and kli.get("opening_diagnostics"):
        opening = _opening_diagnostics(kli, plan, source, now)
        if opening:
            result["kli_opening_diagnostics"] = opening
    return result


def save(journal, rows):
    """Keep one scan and the latest confirmed reservation per family and ticker."""
    if not rows:
        return
    sql = journal.sql("""INSERT INTO qd25_observation(id,symbol,kind,scope,origin,payload)
        VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET origin=excluded.origin,payload=excluded.payload
        WHERE qd25_observation.origin <= excluded.origin""")
    with journal.connection() as db:
        for symbol, at, payload in rows:
            ts = utc(at).isoformat(timespec="microseconds")
            # Never enlarge the latest/public worker status or change reservations.
            context = payload.get("_entry_context_v1")
            if "_entry_context_v1" in payload:
                payload = {k: v for k, v in payload.items() if k != "_entry_context_v1"}
            view = payload.get("_profile_view")
            if view:
                payload = {k: v for k, v in payload.items() if k != "_profile_view"}
            shadow = payload.get("_profile_shadow")
            if "_profile_shadow" in payload:
                payload = {k: v for k, v in payload.items() if k != "_profile_shadow"}
            attempts = payload.get("_paper_rank_attempts")
            if attempts:
                payload = {k: v for k, v in payload.items() if k != "_paper_rank_attempts"}
                from paper_evidence import safe_rank_counts
                families = dict(payload.get("families") or {})
                counts = {}
                for key, track in PAPER_TRACKS.items():
                    rank = attempts.get(track) or {}
                    if rank.get("evaluated_gates") and "paper" in (payload.get("scan_grants") or ()):
                        counts[key] = {k:safe_rank_counts(rank.get(k)) for k in ("near_money_gates","evaluated_gates")}
                    if (families.get(key) == "setup rejected" and rank.get("entry_status") in ("ENTER LONG", "ENTER SHORT")
                            and rank.get("status") == "unavailable" and not rank.get("selected_contract")):
                        families[key] = "option ranking rejected"
                if families:
                    payload["families"] = families
                if counts:
                    payload["rank_counts"] = counts
            db.execute(sql, (f"{KIND}:{symbol}", symbol, KIND, SCOPE, ts,
                             json.dumps({**payload, "profile_view": view} if view else payload, allow_nan=False, separators=(",", ":"))))
            if "paper" in (payload.get("scan_grants") or ()) and payload.get("phase") != "stale_watchlist":
                from paper_evidence import EVENT
                from paper_rank_audit import KIND as RANK_ATTEMPT
                session = str(at.astimezone(ET).date())
                ident = f"{EVENT}:{symbol}:{ts}"
                audit_id = f"{RANK_ATTEMPT}:{symbol}:{ts}"
                event = {**payload, "rank_attempt_id": audit_id} if attempts else payload
                # The latest status is overwritten on every scan. Keep the same
                # live profile snapshot for source and continuity audits later.
                if view:
                    event = {**event, "profile_view": view}
                if shadow and payload.get("phase") == "evaluated":
                    event = {**event, "profile_shadow": shadow}
                if context and payload.get("phase") == "evaluated":
                    from entry_context_archive import attach
                    event = attach(event, context)
                if journal._insert(db, ident, symbol, EVENT, session, at, event) and attempts:
                    journal._insert(db, audit_id, symbol, RANK_ATTEMPT, session, at,
                                    {"scan_id": ident, "attempts": attempts})
            for family, ident in (payload.get("refs") or {}).items():
                if family in PAPER_TRACKS:
                    reserved = time_or_none((payload.get("queued_at") or {}).get(family)) or at
                    db.execute(sql,(f"{INTENTS}:{symbol}:{family}",symbol,INTENTS,family,
                                    utc(reserved).isoformat(timespec="microseconds"),json.dumps({"ref":ident})))


def latest(journal, symbol, now):
    row = next(iter(journal.records(symbol, KIND, scope=SCOPE, limit=1)), None)
    at = time_or_none(row["origin"]) if row else None
    if not at or at > now:
        return None, None, False
    return at, row["payload"], now - at <= MAX_AGE


def _ledger(journal, symbol, family, ident, queued, now):
    result = {"phase":"candidate queued", "queued_at":_stamp(queued), "at":None, "blocker":None}
    try:
        with journal.connection() as db:
            row = db.execute(journal.sql("SELECT updated,body FROM qd_paper_trade WHERE id=?"),(ident,)).fetchone()
    except DB_ERRORS:
        return {**result,"blocker":"Paper ledger unavailable; fill state unverified"}
    return ledger_evidence(row, symbol, family, queued, now)


def ledger_evidence(row, symbol, family, queued, now):
    result = {"phase": "candidate queued", "queued_at": _stamp(queued), "at": None, "blocker": None}
    if not row:
        return result
    updated = time_or_none(row[0])
    try:
        trade = json.loads(row[1])
    except (TypeError, ValueError):
        trade = None
    if not isinstance(trade, dict):
        return {**result, "blocker":"Paper ledger record unverified"}
    if (not updated or (updated < queued or now is not None and updated > now) or trade.get("symbol") != symbol
            or trade.get("track","Original") != AUDIT_TRACKS[family]
            or (family == "abc" and ((trade.get("plan") or {}).get("standalone_abc") is not True
                or time_or_none(trade.get("origin")) != queued))):
        return {**result,"blocker":"Paper ledger identity or timestamp unverified"}
    result["at"] = _stamp(updated)
    state = trade.get("state")
    if state == "PENDING" or state == "SKIPPED":
        result["phase"] = "fill rejected" if state == "SKIPPED" else "candidate queued"
        reason = trade.get("reason") or ""
        timed = reason.startswith("Fill window elapsed")
        code = reason.removeprefix("Fill window elapsed · ")
        detail = _choice(code, FILL_REASONS)
        result["blocker"] = ("Fill window elapsed" + (f" · {detail}" if detail else "")) if timed else (
            detail or "Paper ledger blocker unclassified")
    elif state in ("OPEN","CLOSED") or (family in ("chart_match", "abc") and state == "UNRESOLVED"):
        opened = time_or_none(trade.get("opened"))
        ask = numeric(trade.get("entry_ask"))
        contract = trade.get("contract") or ""
        if not isinstance(contract, str) or not OCC.fullmatch(contract):
            contract = ""
        try:
            root, _, _, strike = occ_info(contract)
            valid_series = strike > 0 and root_matches(root, symbol, {"symbol":symbol})
        except (ValueError, DataError):
            valid_series = False
        if valid_series and ask is not None and ask > 0 and opened and queued <= opened <= updated:
            result.update(phase="filled", opened_at=_stamp(opened), position_state=state, contract=contract, entry_ask=ask)
            if type(trade.get("qty")) is int and trade["qty"] > 0:
                result["quantity"] = trade["qty"]
            if trade.get("entry_quote_source") in ("Schwab", "Webull"):
                result["entry_source"] = trade["entry_quote_source"]
            if family in ("chart_match", "abc"):
                # These are the actual simulated fill terms, not the proposed quantity or debit.
                for key, field in (("cost","entry_debit"), ("risk_limit","risk_limit"),
                                   ("estimated_risk","estimated_risk")):
                    value = numeric(trade.get(key))
                    if value is not None and value > 0:
                        result[field] = value
                if state == "UNRESOLVED":
                    result["blocker"] = "Unresolved paper exit"
        else:
            result["blocker"] = "Fill evidence unverified"
    else:
        result["blocker"] = "Fill evidence unverified"
    return result


def _permissions(journal, symbol, now):
    rows = journal.records("DESK","paper_watchlist_health",scope="watchlist",limit=1)
    return worker_permissions(rows[0]["payload"] if rows else {}, symbol, now)


def worker_permissions(row, symbol, now):
    """Describe the current worker only. A published plan never proves execution is on."""
    row = row if isinstance(row, dict) else {}
    state = _choice(row.get("status"), {"ready","retrying","unavailable"})
    checked = time_or_none(row.get("checked_at"))
    until = time_or_none(row.get("valid_until"))
    verified = bool(state in {"ready","retrying"} and checked and until and checked <= now <= until and row.get("authenticated") is True)
    revision = row.get("revision")
    worker_revision = row.get("worker_revision")
    grants = row.get("grants")
    scopes_known = verified and isinstance(grants,dict) and all(isinstance(grants.get(k),list) for k in ("monitor","paper"))
    allowed = None if not scopes_known else symbol in grants["paper"] and symbol in grants["monitor"]
    current = [f for f in FEATURES if isinstance(grants.get(f),list) and symbol in grants[f]] if scopes_known else None
    entries = "unverified"
    if scopes_known:
        symbols = row.get("abc_comparison_symbols")
        if row.get("abc_scheduler") is False or row.get("abc_comparison_entries") is False:
            entries = "disabled"
        elif (row.get("abc_scheduler") is True and row.get("abc_comparison_entries") is True
              and isinstance(symbols, list) and isinstance(grants.get("ai"), list)):
            entries = "enabled" if allowed and "ai" in current and symbol in symbols else "not authorized"
    return {"status":("stale" if until and until < now else state or "unverified"), "verified":verified,
            "abc_paper_entries":entries,
            "authenticated":row.get("authenticated") is True,
            "worker_revision":worker_revision if isinstance(worker_revision,str) and re.fullmatch(r"[a-f0-9]{40}",worker_revision) else None,
            "revision":revision if isinstance(revision,str) and re.fullmatch(r"[a-f0-9]{7,64}",revision) else None,
            "paper_allowed":allowed,"grants":current,
            **{k:_stamp(row.get(k)) for k in ("last_success_at","checked_at","valid_until","next_attempt_at")}}


def _publication(journal, symbol, now, source):
    session = str(now.astimezone(ET).date())
    result = {"state":"no job observed","updated_at":None,"attempt_created_at":None,"attempt_deadline":None,"last_published_at":None,"gate":None,"gate_at":None,
              "published_source":None,"matches_current_cash_source":None, "attempt_revision": None,
              "published_revision": None, "published_session": None, "historical": None, "legs": {}}
    with journal.connection() as db:
        gates = observations_at(db, journal.sql, symbol, "abc_plan_gate", session, now, 1)
    if gates and (at := time_or_none(gates[0]["origin"])) and at <= now:
        result["gate_at"] = _stamp(at)
        result["gate"] = next(iter(_reasons(gates[0]["payload"],("reason",))),"Plan gate unclassified")
    try:
        with journal.connection() as db:
            attempt, published = display_plans(db, journal.sql, symbol, session, now)
    except DB_ERRORS:
        return {**result,"state":"job table unavailable"}
    if attempt:
        result["state"] = {"ready":"published", "working":"processing", "queued":"queued", "retry":"retry pending",
                           "unknown at cutoff":"unknown at cutoff", "deadline elapsed":"deadline elapsed", "failed":"failed", "expired":"expired", "superseded":"superseded"}.get(attempt["state"],"unverified")
        stamp_key = {"unknown at cutoff": "attempt_created_at", "deadline elapsed": "attempt_deadline"}.get(attempt["state"], "updated_at")
        result[stamp_key] = _stamp(attempt["at"])
        result["attempt_revision"] = attempt["revision"]
    if published:
        data = published["input"]
        result.update(published_source=data["source"], published_session=data["session"],
                      published_revision=data.get("revision", 1), last_published_at=_stamp(published["at"]),
                      matches_current_cash_source=source == data["source"] if source else None,
                      historical=historical_plan(attempt, published, now, source))
        # Keep the public worker evidence limited to validated setups and numeric levels.
        result["legs"] = {name: {key: leg[key] for key in ("setup", "invalidation", "trigger", "target") if key in leg}
                          for name, leg in published["legs"].items()}
    return result


def _family_status(journal, symbol, now, at, p, keys):
    refs = p.get("refs") or {}
    families = {}
    for key in keys:
        phase = (p.get("families") or {}).get(key,"not scanned" if not at else "unverified")
        blockers = p.get(key+"_reasons") or []
        if key in PROFILE_KINDS and key not in (p.get("families") or {}):
            phase = p.get("profile_default", "not scanned")
            if p.get("profile_evaluation_error"):
                phase, blockers = "data not ready", ["Profile evaluation unavailable"]
            elif p.get("profile_reason"):
                blockers = [p["profile_reason"]]
        if phase == "not scanned" or phase == "data not ready" and p.get("phase")=="no_prices":
            if p.get("phase") in WAITING and p["phase"] != "evaluated":
                blockers = [WAITING[p["phase"]]]
            elif p.get({"kli":"kli_error", "chart_match":"chart_match_error"}.get(key,"original_early_error")):
                blockers = ["Strategy evaluation could not finish"]
        record = {"phase":phase, "status":p.get(key), "blockers":blockers, "last_intent":None}
        counts = (p.get("rank_counts") or {}).get(key)
        if counts:
            from paper_evidence import rank_counts
            record["near_money_rejections"] = rank_counts(counts.get("near_money_gates"))
            record["all_rejections"] = rank_counts(counts.get("evaluated_gates"))
        latest_ref = journal.records(symbol,INTENTS,scope=key,limit=1)
        if latest_ref:
            latest_row = latest_ref[0]
            queued = time_or_none(latest_row["origin"])
            ident = latest_row["payload"]["ref"]
            if queued and queued <= now and queued.astimezone(ET).date() == now.astimezone(ET).date():
                fill = _ledger(journal,symbol,key,ident,queued,now)
                record["last_intent"] = fill
                if refs.get(key)==ident:
                    record["phase"] = fill["phase"]
                    if fill.get("blocker"):
                        record["blockers"] = [fill["blocker"]]
        if key == "chart_match" and key not in (p.get("families") or {}) and not record["last_intent"]:
            continue  # A worker scan from before this book existed has no chart evidence.
        if (key not in PROFILE_KINDS or "profile_default" in p or key in (p.get("families") or {})
                or record["last_intent"] or p.get("profile_evaluation_error")):
            families[key] = record
    return families


def chart_match_status(journal, symbol, now):
    """Read a single scan, its chart reservation and the linked ledger row only."""
    at, payload, recent = latest(journal, symbol, now)
    p = payload or {}
    return {"at": _stamp(at), "recent": recent, "source": p.get("source"),
            "chart_match_review": p.get("chart_match_review") or {},
            "families": _family_status(journal, symbol, now, at, p, ("chart_match",))}


def worker_status(journal, symbol, now):
    """Read-only, JSON-safe status. No calls to broker, LLM, or table initialization."""
    at, payload, recent = latest(journal,symbol,now)
    p = payload or {}
    families = _family_status(journal, symbol, now, at, p, PAPER_TRACKS)
    scan_grants = p.get("scan_grants")
    scan_revision = p.get("scan_watchlist_revision")
    scan_worker = p.get("scan_worker_revision")
    from target_room_ai import public_review
    permission = _permissions(journal, symbol, now)
    return {"scan_started_at":_stamp(p.get("scan_started_at")),
            "abc_comparison_status":_choice(p.get("abc_comparison_status"), {
                "disabled", "not authorized", "outside planning window", "data not ready", "waiting",
                "candidate queued", "evaluation error"}),
            "scan_grants":[f for f in FEATURES if f in scan_grants] if isinstance(scan_grants,(list,tuple)) else None,
            "scan_watchlist_revision":scan_revision if isinstance(scan_revision,str) and re.fullmatch(r"[a-f0-9]{7,64}",scan_revision) else None,
            "scan_worker_revision":scan_worker if isinstance(scan_worker,str) and re.fullmatch(r"[a-f0-9]{40}",scan_worker) else None,
            **{k:p.get(k) for k in ("phase","source","cash","flow","flow_at","feeds","setup_at","entry_bar_at","footprint",
                                      "pressure","cvd_quality","cvd_at","schwab_peer","abc_enabled","independent_footprints","dealer")},
            "target_room_review": public_review(p.get("target_room_review"), now, permission),
            "at":_stamp(at), "recent":recent, "families":families, "permissions":permission,
            "abc":_publication(journal, symbol, now, p.get("source") if recent and at.astimezone(ET).date() == now.astimezone(ET).date() else None)}


def panel(ctx):
    import streamlit as st

    if ctx.preview or ctx.journal is None:
        return
    with st.expander("Paper worker status", on_change="rerun", key="paper_scan_health_view") as detail:
        if not detail.open:
            return
        try:
            data = worker_status(ctx.journal,ctx.ticker,ctx.now)
        except DB_ERRORS:
            st.caption("The dashboard could not verify the paper worker or ledger status.")
            return
        render_status(data)


def render_status(data):
    import streamlit as st
    from terminal_data import et_time

    if data["at"]:
        st.caption(f"Last check {et_time(data['at'])} · {'Recent' if data['recent'] else 'Historical; current scanning unverified'}")
        st.write(WAITING.get(data["phase"],"Scan status unverified."))
    else:
        st.caption("No standalone worker scan has been verified for this ticker.")
    policy = data["permissions"]
    scope = {True:"enabled",False:"disabled"}.get(policy["paper_allowed"],"unverified")
    st.caption(f"Watchlist {policy['status']} · current permission {'verified' if policy['verified'] else 'unverified'} · "
               f"paper {scope} · revision {(policy['revision'] or '—')[:12]} · last successful refresh {et_time(policy['last_success_at'])}")
    grants = data.get("scan_grants")
    st.caption(f"Scan started {et_time(data.get('scan_started_at'))} · grants {', '.join(grants) if grants else ('none' if grants == [] else 'unverified')} · "
               f"watchlist {(data.get('scan_watchlist_revision') or '—')[:12]} · scan build {(data.get('scan_worker_revision') or '—')[:12]} · "
               f"heartbeat build {(policy.get('worker_revision') or '—')[:12]}")
    review = data.get("target_room_review") or {}
    if review:
        active = review.get("state") == "active" and data.get("recent")
        st.caption(f"ChatGPT target room · {review.get('state', 'unverified')} · hour {review.get('hour_et', '—')} ET · "
                   f"observed {et_time(review.get('as_of'))} · valid until {et_time(review.get('valid_until'))} · paper experiment")
        answer = review.get("answer") or {}
        if answer:
            st.caption(f"AI regime {answer.get('regime')} · confidence {answer.get('confidence')}/100 · "
                       + ("Current paper guidance" if active else "Historical or uncertain; baseline applies"))
            st.dataframe([{"Strategy": key, "Action": row["action"], "Min TP1 R": row["minimum_room_r"],
                           "Desired TP1 R": row["tp1_r"], "Desired TP2 R": row["tp2_r"], "Reason": row["reason"]}
                          for key, row in answer.get("strategies", {}).items()], hide_index=True)
    for row in data["cash"] or []:
        name = row["source"] + (" (selected)" if data["source"]==row["source"] else "")
        st.caption(f"{name} · {row['status']} · quote {et_time(row['quote'])} received {et_time(row.get('quote_received_at'))} · "
                   f"1m close {et_time(row['candle'])} received {et_time(row.get('bar_received_at'))} · "
                   f"latest 5m close {et_time(row.get('latest_5m_close'))} · quote {row.get('quote_state') or 'unverified'}, "
                   f"candles {row.get('candle_state') or 'unverified'} · contiguous minutes {row.get('contiguous_1m') if row.get('contiguous_1m') is not None else '—'}")
        if row.get("cooldown_cache_used"):
            labels = {"quote": "cash quote", "history": "completed candles"}
            inputs = [labels[key] for key in row["cooldown_cache_used"] if key in labels]
            if inputs:
                st.caption(f"Schwab refresh rate limited · verified cached {' and '.join(inputs)} at the original timestamps.")
    st.caption(f"Evaluated setup close {et_time(data['setup_at'])} · entry bar {et_time(data['entry_bar_at'])}")
    dealer = data.get("dealer") or {}
    if state := _choice(dealer.get("state"), DEALER_STATES):
        st.caption(f"Tradytics gamma · {state} · model {et_time(dealer.get('model_at'))} · "
                   f"received {et_time(dealer.get('received_at'))}")
    if data["flow"] in FLOW and not data["feeds"]:
        st.caption(f"{FLOW[data['flow']]} Latest flow close {et_time(data['flow_at'])}.")
    for interval, feed in (data["feeds"] or {}).items():
        st.caption(f"{feed['source'] or 'Unverified source'} {interval} · {feed['state'] or 'unverified'} · expected close {et_time(feed['expected_close'])} · "
                   f"last close {et_time(feed['latest_close'])} received {et_time(feed['received_at'])} · "
                   f"confirmation {feed['confirmation'] or 'unverified'}")
    for ticker, feed in (data["pressure"] or {}).items():
        st.caption(f"Webull {ticker} footprint · {feed['state'] or 'unverified'} · last close {et_time(feed['latest_close'])} · "
                   f"received {et_time(feed['received_at'])} · expected {et_time(feed['expected_close'])} · matching minutes {feed['confirmed_minutes'] if feed['confirmed_minutes'] is not None else '—'}")
    for root, feed in (data.get("independent_footprints") or {}).items():
        st.caption(f"Webull {root} footprint endpoint · {feed['state']} · {feed['confirmed_minutes']} matching minutes · "
                   f"received {et_time(feed['received_at'])}")
    quality = {"footprint":"observed signed footprint", "estimated":"estimated from candles",
               "sampled":"Schwab estimated from sampled trades · research only",
               "unavailable":"unavailable"}.get(data["cvd_quality"],"unavailable")
    st.caption(f"CVD provenance · {quality} · latest close {et_time(data['cvd_at'])}"
               + (" · footprint entitlement unverified" if not data["pressure"] else ""))
    if peer := data.get("schwab_peer"):
        st.caption(f"Schwab peer price · {peer.get('price') or 'unavailable'} · "
                   f"Estimated CVD · {peer.get('primary','')} {peer.get('cvd') or 'unavailable'}")
    for root, diagnostic in (data["footprint"] or {}).items():
        st.caption(f"{root} futures · {diagnostic['price'] or 'price unverified'} · {diagnostic['footprint'] or 'footprint unverified'}")
    for key, rec in data["families"].items():
        st.write(f"**{PAPER_TRACKS[key]}** · {rec['phase']}" + (f" · {rec['status']}" if rec["status"] else ""))
        if rec["blockers"]:
            st.caption(" · ".join(rec["blockers"]))
        if rec.get("near_money_rejections"):
            st.caption("ATM and adjacent OTM · " + rec["near_money_rejections"])
        if rec.get("all_rejections") and rec.get("all_rejections") != rec.get("near_money_rejections"):
            st.caption("All evaluated venue rejections · " + rec["all_rejections"])
        if last := rec["last_intent"]:
            st.caption(f"Latest reservation {et_time(last['queued_at'])} · {last['phase']}" + (f" · {last['blocker']}" if last.get("blocker") else "")
                       + (f" · {last['entry_source']}" if last.get("entry_source") else "")
                       + (f" · {last['quantity']} ×" if last.get("quantity") else "")
                       + (f" · {last['contract']} at {last['entry_ask']:.2f} · {et_time(last['opened_at'])}" if last.get("contract") else ""))
    abc = data["abc"]
    st.caption(f"A/B/C paper entries · {policy.get('abc_paper_entries', 'unverified')}"
               + (f" · Last scan {et_time(data['at'])} · {data['abc_comparison_status']}"
                  if data.get('abc_comparison_status') and data.get('at') else ""))
    rev = f" · v{abc['attempt_revision']}" if abc["attempt_revision"] is not None else ""
    when = f"created {et_time(abc['attempt_created_at'])}" if abc["attempt_created_at"] else et_time(abc["attempt_deadline"] or abc["updated_at"])
    st.write(f"**Latest A/B/C attempt**{rev} · {abc['state']} · {when}")
    if abc["last_published_at"]:
        label = "Historical A/B/C plan" if abc["historical"] else "Published A/B/C plan"
        st.write(f"**{label}** · {abc['published_session']} · v{abc['published_revision']} · "
                 f"{et_time(abc['last_published_at'])} · {abc['published_source']}")
        if abc["matches_current_cash_source"] is False:
            st.caption("The current cash scan uses a different source.")
        elif abc["matches_current_cash_source"] is None:
            st.caption("Current cash source unverified.")
        st.dataframe([{"Scenario": name, "Setup": leg["setup"], "Trigger": leg.get("trigger"),
                       "Invalidation": leg.get("invalidation"), "Target": leg.get("target")}
                      for name, leg in abc["legs"].items()], hide_index=True, width="stretch")
    if abc["gate"]:
        st.caption(f"Latest planning check · {et_time(abc['gate_at'])} · {abc['gate']}")
    st.caption("Plan publication and qualified candidates are not fills. Fill status comes from the matching paper ledger entry.")


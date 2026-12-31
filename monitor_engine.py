"""Monitoring lifecycle shared across worker polling cycles."""
from __future__ import annotations

from instrument_universe import FEATURES
import hashlib
from copy import deepcopy
from datetime import timedelta

from data_utils import utc
from dealer_hedging import hedge_change, hedge_scenarios, level_crossings
from decision_engine import ENTRY_STATES
from decision_flow import apply_model_gate, build_decision, finalize_contract, get_hedge, model_summary
from desk_analytics import FIVE_MINUTES, MINUTE, candles_on
from early_flow import EARLY
import paper_scan_timing as timing
from ema_trend import TREND_ALERT_AGE, ema_trend
from market_session import ET, session_state
from movement_detector import ENTRY_COOLDOWN, MIN_ENTRY_SCORE, early_price_move
from research_journal import plan_scope
from terminal_data import feed_has_delay, positive
from v3_provenance import display_plan, simulated_context
from trade_validation import paper_records, performance, settle_candidates, settle_hedges


def event_id(*parts):
    return ":".join(str(part) for part in parts)


def semantic_key(plan):
    """Ignore minor quote, target and score movement during the same setup."""
    status = plan["status"]
    if status in (*ENTRY_STATES, "GET READY", "AVOID", "EXIT"):
        return [status, plan.get("direction"), plan.get("setup")]
    return [status]


def strategy_record(plan):
    """Keep captured chain samples in the research journal only."""
    from v3_movement import enabled
    excluded = {"v3_quote_samples"}
    if not enabled("RECORD"):
        excluded.update(("movement_v3","v3_contracts"))
    summary = {k:v for k,v in plan.items() if k not in excluded}
    if rec := summary.get("contract_recommendation"):
        summary["contract_recommendation"] = {k:v for k,v in rec.items() if k not in ("alternatives","candidates","diagnostics")}
    return summary


def notification(plan, status=None):
    return {**strategy_record(plan), "status": status or plan["status"], "triggered_at_utc": plan["detected"],
            "state": plan["status"], "notes": "Analysis and paper tracking only.",
            "explanation": (plan.get("blocks") or plan.get("missing") or plan.get("evidence") or
                            ["Await the next completed price and flow observations."])[0]}


def tracked_entry(payload):
    """Allow exits for pre-upgrade entries and newly reserved alerts."""
    return payload["decision_status"] in ENTRY_STATES and (
        "entry_alert_id" not in payload or bool(payload["entry_alert_id"]))


def price_alert(journal, ctx, read):
    """Observe price before the option, quote and model checks for a paper entry."""
    if (simulated_context(ctx, read) or not read.get("bars_ready", True) or read["bars"].error or feed_has_delay(read["bars"])
            or session_state(ctx.now)["status"] != "OPEN"):
        return None
    source = getattr(ctx, "price_provider", "Tradytics")
    scope = str(ctx.session)
    trend = ema_trend(read["candles"], ctx.session, ctx.now)
    if trend and trend["new"] and ctx.now - utc(trend["bar"]) < TREND_ALERT_AGE:
        recent = journal.records(ctx.ticker, "ema_trend", scope=scope, limit=1)
        if not recent or recent[0]["payload"]["direction"] != trend["direction"]:
            ident = event_id("ema921", ctx.ticker, scope, trend["bar"])
            payload = {**trend, "symbol": ctx.ticker, "status": "EMA TREND", "source": source,
                       "triggered_at_utc": ctx.now.isoformat(), "scope": scope,
                       "explanation": "Two completed 3m closes confirm the EMA 9/21 trend."}
            if journal.insert(ident, ctx.ticker, "ema_trend", scope, ctx.now, payload):
                return ident, payload

    move = early_price_move(read["candles"], ctx.session, ctx.now)
    if not move:
        return None
    recent = journal.records(ctx.ticker, "move_watch", scope=scope, limit=12)
    if any(row["payload"].get("direction") == move["direction"] and
           ctx.now - utc(row["origin"]) < timedelta(minutes=15) for row in recent):
        return None
    ident = event_id("move", ctx.ticker, scope, move["bar"])
    payload = {**move, "symbol": ctx.ticker, "status": "MOVE WATCH", "source": source,
               "triggered_at_utc": ctx.now.isoformat(),
               "scope": scope, "quote_verified": False,
               "explanation": "Price move watch. Check the live quote and Trade Plan for confirmation."}
    return (ident, payload) if journal.insert(ident, ctx.ticker, "move_watch", scope, ctx.now, payload) else None


def check_entry_evidence(plan):
    """Apply the same stateless price/flow/evidence requirements to worker and diagnostic reads."""
    box = plan.get("range_reversal")
    price_confirmed = box.get("follow_through", False) if box else plan["movement"]["price_confirmed"]
    # Ranked builds run the exact-series quote check after the model check. A
    # bad ATM quote must never exclude a valid, risk-qualified strike or expiry.
    option_ready = plan.get("rank_contracts") or (plan.get("option_quote") or {}).get("ready")
    if plan["status"] in ENTRY_STATES and (
            plan["score"] < MIN_ENTRY_SCORE or not price_confirmed or not option_ready
            or not plan["flow_confirmation"]["confirmed"] or plan["data_reasons"]):
        plan["status"] = "GET READY"
        for condition, reason in ((not price_confirmed, "Waiting for confirmed price structure."),
                                  (not option_ready, "Waiting for an executable exact-expiry option quote."),
                                  (plan["score"] < MIN_ENTRY_SCORE, f"Evidence below {MIN_ENTRY_SCORE}/100."),
                                  (not plan["flow_confirmation"]["confirmed"], "Waiting for two aligned 5m premium closes.")):
            if condition:
                plan["missing"].append(reason)



def dry_run_decision(ctx, read):
    plan, _ = build_decision(ctx, read, defer_contract=True)
    monitored_quote = plan.get("option_quote") or {}
    if plan.get("rank_contracts"):
        check_entry_evidence(plan)
        if plan["status"] in ENTRY_STATES:
            plan = apply_model_gate(plan, model_summary(read["candles"], plan, ctx.now))
        plan = finalize_contract(ctx, plan, read)
    return plan, monitored_quote


def process_scan(journal, ctx, read, *, check_move=True):
    plan, _ = build_decision(ctx, read, warm_options=False, defer_contract=True)
    return _process_scan(journal, ctx, read, plan, getattr(ctx, "monitor_features", FEATURES),
                         check_move=check_move, paper_only=False)


def process_paper_scan(journal, ctx, read, *, flags, plan=None, still_allowed=None, entry_ready=None):
    """Use the incumbent Original and Early gates with no external delivery dependency.

    Callers provide the persisted watchlist permissions for this ticker. A prebuilt
    point-in-time plan is copied, so the independent KLI and A/B/C paths still
    get their original, unmodified evidence.
    """
    if journal is None or not {"monitor", "paper"}.issubset(flags or ()):
        return plan
    if plan is None:
        plan, _ = build_decision(ctx, read, warm_options=False, defer_contract=True)
    if (plan.get("symbol") != ctx.ticker or plan.get("session") != str(ctx.session)
            or plan.get("source") != ctx.price_provider or getattr(ctx, "paused", False)):
        return plan
    _, processed = _process_scan(journal, ctx, read, deepcopy(plan),
                                 tuple(flag for flag in flags if flag != "discord"),
                                 check_move=False, paper_only=True, still_allowed=still_allowed,
                                 entry_ready=entry_ready)
    return processed


def _process_scan(journal, ctx, read, plan, flags, *, check_move, paper_only, still_allowed=None, entry_ready=None):
    if display_plan(plan) or simulated_context(ctx, read):
        plan["demo"] = True
        return [], plan
    if still_allowed is not None and not still_allowed():
        return [], plan
    plan["monitor_features"] = list(flags)
    scope, symbol, now = plan_scope(plan), ctx.ticker, ctx.now
    market_open = session_state(now)["status"] == "OPEN"
    alerts = []
    if not paper_only:
        for event in journal.records(symbol,"paper_management",scope=str(ctx.session),limit=24):
            if timedelta(0) <= now-utc(event["origin"]) <= timedelta(minutes=2):
                alerts.append((event["id"],event["payload"]))
    def step(stage, fn, *args, **kwargs):
        if paper_only:
            return timing.timed(symbol, stage, fn, *args, **kwargs)
        return fn(*args, **kwargs)

    entry_alert = None
    # Candles must be usable for outcomes even when options flow is missing.
    if (read.get("bars_usable", True) and not read["bars"].error and not feed_has_delay(read["bars"]) and read["candles"]
            and not (read["bars"].snapshot and read["bars"].snapshot.meta.get("sandbox"))):
        for event, outcome in step("candidate_settle", settle_candidates, journal, symbol, read["candles"], now):
            payload = event["payload"]
            if tracked_entry(payload) and outcome.get("r") is not None:
                original = payload["plan"]
                finished = {**original, "status": "EXIT", "detected": now.isoformat(), "bar": outcome["at"],
                            "outcome": outcome, "price": outcome["price"], "model": payload["model"]}
                if payload.get("entry_alert_id"):
                    finished["entry_alert_id"] = payload["entry_alert_id"]
                # Keep the recorded outcome through outages. Send promptly during
                # the session and during the close-out pass.
                exit_id = event_id("exit", event["id"])
                exited = {**notification(finished), "semantic": ["EXIT", finished["direction"], finished["setup"]],
                          "quality": ["data", False], "explanation": f"Tracked setup closed by {outcome['state'].lower()}."}
                inserted = step("exit_decision", journal.insert, exit_id, symbol, "decision", plan_scope(finished), now, exited)
                if (inserted and not paper_only and payload.get("paper_producer") != "standalone"
                        and now - utc(outcome["at"]) <= FIVE_MINUTES):
                    alerts.append((exit_id, exited))
        step("hedge_settle", settle_hedges, journal, symbol, read["candles"], now)
    if not market_open:
        return alerts, plan

    sig = plan.get("movement_v3") or {}
    if sig.get("preview") is False and sig.get("at") and sig.get("price") and not plan.get("data_reasons"):
        features = sig.get("features") or {}
        sample = {k: features.get(k) for k in ("net_pressure","footprint_pressure","velocity","sweep","vwap_distance")}
        sample.update(at=sig["at"], source=sig.get("source"), failed=sig.get("state")=="FAILED MOVE",
                      ema=((plan.get("ema") or {}).get("3m") or {}).get("direction"), regime=plan.get("regime"))
        step("exit_pressure", journal.insert, event_id("exit-pressure", symbol, sig["at"]), symbol, "exit_pressure", str(ctx.session), now, sample)

    move_alert = price_alert(journal, ctx, read) if check_move else None
    if move_alert:
        alerts.append(move_alert)

    modes = plan.get("confirmation_modes") or {}
    if "paper" in flags and modes.get("status") == "EARLY PAPER CANDIDATE":
        early = {**plan, "status": "ENTER LONG" if plan["direction"] > 0 else "ENTER SHORT"}
        prior_early = step("early_last", journal.records, symbol, "early_paper_entry", scope=scope, limit=1)
        if not prior_early or now - utc(prior_early[0]["origin"]) >= ENTRY_COOLDOWN:
            comparable = step("early_history", journal.records, symbol, "candidate",
                              scope=scope, limit=1200, settled=True)
            validation = performance(paper_records(comparable, before=now, hold=early["hold"], setup=early["setup"]))
            early = apply_model_gate(early, model_summary(read["candles"], early, now), validation)
            if early["status"] in ENTRY_STATES:
                early = finalize_contract(ctx, early, read, track=EARLY)
            if paper_only:
                modes["model"] = early.get("model")
                modes["contract_recommendation"] = strategy_record(early).get("contract_recommendation")
            if early["status"] in ENTRY_STATES:
                if still_allowed is not None and not still_allowed():
                    return alerts, plan
                ident = event_id("early-paper", scope, symbol, early["entry_bar"])
                frozen = strategy_record(early)
                if paper_only:
                    frozen["paper_producer"] = "standalone"
                if not step("early_reserve", journal.record_early, ident, symbol, scope, now, frozen, ENTRY_COOLDOWN):
                    modes.update(status="GET READY", reasons=["Early paper setup already recorded or in cooldown."])
                elif paper_only:
                    timing.committed(entry_ready, ident)
                    modes["paper_intent_id"] = ident
            else:
                modes.update(status=early["status"], reasons=early["blocks"] or early["missing"])
        else:
            modes.update(status="GET READY", reasons=["Early paper ticker cooldown."])

    prev = step("decision_last", journal.records, symbol, "decision", scope=scope, limit=1)
    prior = prev[0]["payload"] if prev and prev[0]["payload"].get("session") == str(ctx.session) else {}
    before_key = prior.get("semantic")
    active = [event for event in step("active_candidates", journal.records, symbol, "candidate", scope=scope, pending=True, limit=8)
              if tracked_entry(event["payload"])]
    if active:
        plan["active_paper"] = True
        plan["status"] = "WAIT"
        plan["missing"].insert(0, "A prior paper setup is still being tracked.")
    box = plan.get("range_reversal")
    check_entry_evidence(plan)
    if plan["status"] in ENTRY_STATES:
        last = step("candidate_last", journal.records, symbol, "candidate", scope=scope, limit=1)
        prior_candidate = last[0]["payload"]["plan"] if last else {}
        if prior_candidate.get("entry_bar") == plan["entry_bar"]:
            prior_status = last[0]["payload"]["decision_status"]
            plan["status"] = prior_status if prior_status in ("AVOID", "GET READY") else "WAIT"
            plan["missing"].append("Waiting for a distinct setup after the last recorded candidate.")
        else:
            prior_rows = step("original_history", journal.records, symbol, "candidate",
                              scope=scope, limit=1200, settled=True)
            matching = paper_records(prior_rows, before=now, hold=plan["hold"], setup=plan["setup"])
            validation = performance(matching)
            model = model_summary(read["candles"], plan, now)
            plan = apply_model_gate(plan, model, validation)
            passed_model = plan["status"] in ENTRY_STATES
            plan = finalize_contract(ctx, plan, read)
            if still_allowed is not None and not still_allowed():
                return alerts, plan
            candidate = {**plan, "origin": now.isoformat()}
            # A quote can arrive on the next scan of this same completed bar. Reserve
            # its candidate ID only once the required series is actually eligible.
            awaiting_contract = passed_model and plan.get("rank_contracts") and plan["status"] not in ENTRY_STATES
            if model.get("p_tp1") is not None and not awaiting_contract:
                candidate_id = event_id("candidate", scope, symbol, candidate["entry_bar"])
                signal_bar = box["rejection_at"] if box else plan["bar"]
                alert_id = event_id("entry", scope, symbol, signal_bar, plan["setup"])
                is_entry = plan["status"] in ENTRY_STATES
                payload = {"plan": strategy_record(candidate), "model": model, "decision_status": plan["status"],
                           "paper_only": paper_only or ("paper" in flags and "discord" not in flags)}
                if paper_only:
                    payload["paper_producer"] = "standalone"
                inserted, reserved = step("original_reserve", journal.record_candidate, candidate_id, symbol, scope, now, payload,
                                                               alert_id=alert_id if is_entry else None,
                                                               cooldown=ENTRY_COOLDOWN)
                if reserved:
                    entry_alert = alert_id
                    if paper_only:
                        timing.committed(entry_ready, alert_id)
                        plan["paper_intent_id"] = alert_id
                elif inserted and is_entry:
                    plan["paper_suppression" if paper_only else "discord_suppression"] = "10-minute ticker/setup cooldown."

    if "contract_recommendation" not in plan:
        plan = finalize_contract(ctx, plan, read)
    if plan["price_context_ready"]:
        prior_hedge = step("hedge_last", journal.records, symbol, "hedge", scope=scope, limit=4)
        preceding = next((row for row in prior_hedge if utc(row["origin"]) <= utc(plan["bar"]) - FIVE_MINUTES
                          and utc(row["origin"]).astimezone(ET).date() == ctx.session
                          and utc(plan["bar"]) - utc(row["origin"]) <= 3 * FIVE_MINUTES), None)
        current_bars = candles_on(read["buckets"], ctx.session)
        if preceding and len(current_bars) >= 2:
            old_levels = preceding["payload"]["snapshot"]["levels"]
            crosses = level_crossings(current_bars[-2]["close"], current_bars[-1]["close"], old_levels)
            direction = plan["direction"]
            if direction and plan["flow_confirmation"]["confirmed"]:
                plan["aligned_crossings"] = [cross for cross in crosses
                                             if cross["direction"] == ("above" if direction > 0 else "below")]

        current = next((row for row in prior_hedge if row["payload"].get("bar") == plan["bar"]), None)
        if not current:
            snapshot, _ = get_hedge(ctx, read["gamma_feed"])
            if snapshot:
                move = positive(read["regime"].get("atr"))
                left = session_state(now)["minutes_left"] - 1
                scenarios = hedge_scenarios(snapshot, plan["price"], move, left)
                if scenarios and (snapshot["complete"] or now - utc(plan["bar"]) >= 2 * MINUTE):
                    step("hedge_write", journal.insert, event_id("hedge", scope, symbol, plan["bar"]), symbol, "hedge", scope, now,
                                   {"bar": plan["bar"], "spot": plan["price"], "snapshot": snapshot, "scenarios": scenarios})
        else:
            snapshot = current["payload"]["snapshot"]
        if snapshot:
            neutral = hedge_change(snapshot, 0, 0, 5, base_price=plan["price"])["total"]
            plan["dealer_pressure"] = neutral
            if neutral is not None:
                plan["dealer_note"] += f". Flat spot/IV scenario {neutral:+,.0f} hedge-equivalent units in 5m"

    semantic = semantic_key(plan)
    reason_key = ["data", bool(plan["data_reasons"])]
    if plan.get("active_paper"):
        semantic = before_key or semantic
    if before_key != semantic or prior.get("quality") != reason_key:
        fingerprint = hashlib.sha256(repr((semantic, reason_key)).encode()).hexdigest()[:10]
        decision_id = event_id("decision", scope, symbol, now.isoformat(), fingerprint)
        payload = {**notification(plan), "semantic": semantic, "quality": reason_key}
        step("decision_write", journal.insert, decision_id, symbol, "decision", scope, now, payload)
    # The standalone scheduler collects its existing paper-review evidence
    # separately; do not create even a possible Discord transition here.
    if not paper_only and ("history" in flags or "discord" in flags) and plan.get("movement_v3"):
        from v3_movement import enabled, record, scan_key, transition
        try:
            sig = plan["movement_v3"]
            ident = record(journal, ctx, read, plan) if "history" in flags else None
            # Flow can arrive just after a completed price bar. Preserve its first
            # observation for research and still journal an updated lifecycle state.
            if ident is None and enabled("RECORD") and sig.get("price") is not None and sig.get("at"):
                ident = scan_key(ctx, sig)
            notice = transition(journal, ctx, plan, ident) if ident else None
            if notice:
                alerts.append(notice)
        except Exception as exc:
            print(f"V3 recording unavailable ({type(exc).__name__}).", flush=True)
    if entry_alert and not paper_only:
        alerts.append((entry_alert, notification(plan)))
    return alerts, plan

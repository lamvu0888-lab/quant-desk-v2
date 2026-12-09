"""Record KLI decisions and paper intents from the monitored point-in-time workspace."""
from datetime import timedelta
from hashlib import sha256
import json

from market_session import rth_bounds, session_state
from movement_detector import ENTRY_COOLDOWN
from paper_engine import ENTRY, clock
from terminal_data import feed_has_delay, time_or_none
from v3_provenance import display_plan, simulated_context


def _iso(value):
    instant = time_or_none(value)
    return instant.isoformat() if instant else None


def _closed_bar(read, now):
    close = time_or_none(read.get("minute_close"))
    bars = read.get("bars")
    if not (close and close <= now and read.get("bars_ready") and bars and not bars.error
            and not feed_has_delay(bars) and read.get("candles")):
        return None
    row = read["candles"][-1]
    if (row.get("forming") or row.get("closed") is False
            or time_or_none(row.get("time_utc")) != close - timedelta(minutes=1)):
        return None
    return {k: row.get(k) for k in ("open", "high", "low", "close", "volume")}


def record_scan(journal, ctx, read, original, flags, *, allow_ai=False, get_now=clock, still_allowed=None):
    if (not journal or not {"history", "paper", "ai"}.intersection(flags)
            or "monitor" not in flags or session_state(ctx.now)["status"] != "OPEN"
            or display_plan(original) or simulated_context(ctx, read)):
        return
    from kli_engine import build_kli, opening_fallback_window
    plan = build_kli(ctx, read, original)
    if display_plan(plan):
        return
    captured = max(ctx.now, get_now())
    symbol, session = ctx.ticker, str(ctx.session)
    scope = ctx.scope
    bar_at = _iso(read.get("minute_close"))
    keys = ("status", "score", "setup", "direction", "atr", "zone", "evidence", "confirmations",
            "market_context", "gamma_environment", "regime", "flow", "cvd", "reasons", "missing", "data_reasons",
            "entry", "trigger", "stop", "tp1", "tp2", "hold", "version", "reaction_at", "confirmation_mode",
            "opening_fallback", "rule_version", "footprint_enabled")
    summary = {k: plan.get(k) for k in keys}
    if plan.get("opening_diagnostics"):
        summary["opening_diagnostics"] = plan["opening_diagnostics"]
    # Store a compact zone description; historical reaction paths can be reconstructed from closed bars.
    zone_fields = ("id", "price", "low", "high", "as_of", "strength", "families", "sources", "explanation",
                   "distance_points", "distance_pct", "distance_atr")
    summary["zone"] = {k:v for k,v in (plan.get("zone") or {}).items() if k in zone_fields}
    summary["frozen_zones"] = [{k:v for k,v in zone.items() if k in zone_fields}
                               for zone in plan.get("zones", [])[:24]]
    summary.update(symbol=symbol, session=session, scope=scope, source=ctx.price_provider, bar_at=bar_at,
                   observed_at=captured.isoformat(), scan_at=ctx.now.isoformat(),
                   price=plan.get("spot"), quote_at=_iso(original.get("quote_at")),
                   flow_at=_iso(original.get("flow_at")), ohlcv=_closed_bar(read, ctx.now),
                   original_status=original.get("status"), original_entry_bar=_iso(original.get("entry_bar")),
                   abc_status=None)
    # ABC evaluation runs asynchronously. Never treat a queued or previous-minute plan as a match.
    if "ai" in flags:
        checks = journal.records(symbol, "gemini_scan", scope=session, limit=1)
        if checks and time_or_none(checks[0]["origin"]) == ctx.now:
            abc = checks[0]["payload"]
            if abc.get("source") == ctx.price_provider and _iso(abc.get("entry_bar")) == summary["original_entry_bar"]:
                summary["abc_status"] = abc.get("status")
    zone_id = summary["zone"].get("id")
    # Distinct decisions in the same bar survive when gates change or a contract becomes eligible.
    fingerprint = [symbol, session, scope, ctx.price_provider, bar_at or ctx.now.replace(second=0,microsecond=0).isoformat(),
                   zone_id, summary["status"], summary["setup"], summary["direction"],
                   summary["confirmations"], summary["opening_fallback"], summary["missing"], summary["reasons"], summary["original_status"]]
    scan_id = "kli-scan:" + sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
    ranking = plan.get("contract_recommendation") or {}
    selected = ranking.get("selected") or {}
    summary["contract"] = selected.get("contract")
    summary["contract_status"] = ranking.get("status")
    summary["contract_reason"] = ranking.get("reason")
    if ranking:
        summary["contract_recommendation"] = {k: ranking.get(k) for k in (
            "status", "reason", "capacity_checked_at", "daily_capacity_verified", "daily_capacity", "capacity_issue")}
        summary["contract_recommendation"]["selected"] = {k: selected.get(k) for k in (
            "contract", "source", "quote_at", "received_at", "bid", "ask", "bid_size", "ask_size",
            "delay_minutes", "multiplier")} if selected else None
    eligible = ("paper" in flags and plan.get("status") in ENTRY and selected and ranking.get("status") == "qualified"
                and session_state(captured)["status"] == "OPEN" and captured-ctx.now < timedelta(seconds=90)
                and (not plan.get("opening_fallback") or opening_fallback_window(captured,rth_bounds(ctx.session))))
    with journal.connection() as db:
        if still_allowed is not None and not still_allowed():
            return
        inserted = journal._insert(db, scan_id, symbol, "kli_scan", session, captured, summary)
        if inserted and eligible and journal._claim_entry_window(db, symbol, "KLI", captured, ENTRY_COOLDOWN):
            from monitor_engine import strategy_record
            frozen = strategy_record({**plan, "monitor_features":sorted(flags), "kli_scan_id":scan_id})
            frozen.pop("zones", None)
            if getattr(ctx, "paper_risk_clock", None):
                frozen["paper_producer"] = "standalone"
            ident = "kli-entry:"+scan_id
            if journal._insert(db, ident, symbol, "kli_paper_entry", session, captured,
                               {"plan":frozen, "scan_id":scan_id}):
                summary["paper_intent_id"] = ident
        elif eligible:
            summary["paper_suppression"] = "Duplicate observation or ticker cooldown."
    if ("history" in flags and ranking.get("candidates") and time_or_none(ranking.get("arrival"))
            and captured < time_or_none(ranking["arrival"])):
        from rank_research import record_kli_rank
        record_kli_rank(journal, ctx, plan, scan_id)
    if allow_ai and "ai" in flags:
        from kli_ai import observe
        observe(journal, symbol, captured, plan, ai_enabled=True, original=original)
    return summary

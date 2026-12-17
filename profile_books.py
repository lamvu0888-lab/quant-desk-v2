"""Identities shared by the standalone producer, paper ledger and read-only views."""
import os

PROFILE_KINDS = {
    "profile_value_entry": "Value area reversal",
    "profile_retest_entry": "Breakout retest",
    "profile_acceleration_entry": "Low-volume acceleration",
    "profile_sweep_entry": "Liquidity sweep reversal",
}
PROFILE_BOOKS = tuple(PROFILE_KINDS.values())


def profile_entries_enabled():
    """Pause reservations and pending entries without disabling exit management."""
    return os.getenv("QD_PROFILE_PAPER_ENTRIES", "true").strip().lower() in ("1", "true", "yes")


def valid_profile_intent(symbol, track, payload, origin):
    return track in PROFILE_BOOKS and valid_atm_intent(symbol, track, payload, origin, "Profile")


def valid_atm_intent(symbol, track, payload, origin, family):
    """Verify common price, quote and capacity conditions for one-contract entries."""
    from contract_recommendation import MAX_RELATIVE_SPREAD, _near_money_strike
    from cash_pair import CASH_SOURCES
    from option_quotes import EXECUTION_QUOTE_SECONDS, spread_fraction
    from paper_engine import valid_plan
    from paper_limits import DAILY_STOP, FEE, MAX_DEBIT
    from ranked_position import approved_series
    from terminal_data import numeric, positive, time_or_none
    from v3_provenance import display_only

    try:
        plan = payload["plan"]
        rec = plan["contract_recommendation"]
        selected = rec["selected"]
        at, ranked, quoted, received = map(time_or_none, (
            origin, rec["origin"], selected["quote_at"], selected["received_at"]))
        bar, cash = map(time_or_none, (plan["entry_bar"], plan["quote_at"]))
        if (plan["source"] not in CASH_SOURCES or plan["hold"] != 15 or not bar <= cash <= ranked <= at
                or bar != at.replace(second=0, microsecond=0) or (at-cash).total_seconds() >= EXECUTION_QUOTE_SECONDS
                or symbol not in ("SPY", "QQQ", "SPX")
                or payload.get("paper_only") is not True or payload.get("paper_producer") != "standalone"
                or plan.get("paper_producer") != "standalone" or plan["strategy_family"] != family
                or plan["symbol"] != symbol or plan["setup"] != track or plan["confirmed"] is not True
                or set(plan["monitor_features"]) != {"monitor", "paper"} or not valid_plan(plan)
                or any(display_only(item) or item.get("simulated") for item in (payload, plan, rec, selected))
                or not positive(plan["structural_risk"]["buffer"]) or plan["structural_risk"]["stop"] != plan["stop"]
                or rec["capacity_track"] != track or rec["daily_capacity_verified"] is not True
                or rec["strategy_only"] is not True or rec["mode"] != "paper_atm"
                or selected["source"] not in ("Webull", "Schwab") or selected["quantity"] != 1
                or selected["eligible"] is not True or numeric(selected["delay_minutes"]) != 0
                or not positive(selected["risk_per_contract"])
                or not all(size and size.is_integer() for size in map(positive, (selected["bid_size"], selected["ask_size"])))
                or not quoted <= received <= ranked <= at
                or not _near_money_strike(symbol, rec["spot"], selected["strike"], plan["direction"])
                or spread_fraction(selected) > MAX_RELATIVE_SPREAD):
            return False
        trade = dict(symbol=symbol, plan=plan, origin=origin)
        spec, issue = approved_series(trade, at)
        return bool(not issue and selected["ask"] * spec.multiplier + FEE <= MAX_DEBIT
                    and selected["risk_per_contract"] <= min(abs(DAILY_STOP), rec["daily_capacity"]))
    except (KeyError, TypeError, AttributeError, ArithmeticError, ValueError):
        return False

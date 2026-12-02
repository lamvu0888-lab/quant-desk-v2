"""Queue display plans and record research without generating paper entries or alerts."""
from decision_flow import build_decision
from discord_monitor import monitor_dte
from market_session import ET, active_session, rth_bounds, session_state
from paper_engine import clock
from terminal_views import Desk, read_workspace, route_price
from v3_provenance import display_plan
from webull_feed import price_source
from datetime import timedelta

SYMBOLS = ("SPY", "SPX", "QQQ")


def planning_window(now):
    state = session_state(now)["status"]
    if state == "PREMARKET":
        bounds = rth_bounds(now.astimezone(ET).date())
        return state if bounds and now >= bounds[0] - timedelta(minutes=30) else None
    if state == "OPEN":
        close = rth_bounds(active_session(now))[1]
        if now < close - timedelta(minutes=5):
            return state
    return None


def history_symbols(journal):
    rows = journal.records("DESK", "watch_permissions", scope="watchlist", limit=1)
    allowed = rows[0]["payload"].get("history", ()) if rows else SYMBOLS
    return tuple(s for s in SYMBOLS if s in allowed)


def scan_plans(scenarios, store, webull, schwab, preference="Auto", now_fn=clock, *, review_journal=None):
    now = now_fn()
    window = planning_window(now)
    if window == "PREMARKET":
        if scenarios:
            scenarios.premarket(SYMBOLS, now)
        return
    if session_state(now)["status"] != "OPEN" or not (window == "OPEN" or review_journal is not None):
        return
    recorded = history_symbols(review_journal) if review_journal is not None else ()
    for symbol in SYMBOLS:
        now = now_fn()
        if session_state(now)["status"] != "OPEN":
            break
        queue = scenarios is not None and planning_window(now) == "OPEN"
        if not queue and symbol not in recorded:
            continue
        try:
            dte = monitor_dte(store, symbol, active_session(now), now, schwab)
            source = price_source(symbol, preference, webull, schwab)
            # Desk consumes supplied Webull quote/history snapshots; it doesn't fetch
            # them for a primary Webull route as part of route_price().
            prices_by_symbol = webull.prices([symbol]) if source == "Webull" and webull else {}
            ctx = Desk(symbol, now, store, False, False, dte, True, source,
                       webull_store=webull, webull_prices=prices_by_symbol.get(symbol), schwab_store=schwab)
            ctx.expiry_waiting = dte is None
            ctx, prices = route_price(ctx, preference)
            read = read_workspace(ctx, prices=prices)
            plan, *_ = build_decision(ctx, read, warm_options=False, defer_contract=True)
            if plan.get("symbol") != symbol or display_plan(plan):
                continue
            if symbol in recorded:
                try:
                    from v3_movement import record
                    record(review_journal, ctx, read, plan, paper_review=True)
                except Exception as exc:
                    print(f"Paper research recording unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if queue and plan.get("price_context_ready"):
                scenarios.daily(plan, read, now)
        except Exception as exc:
            print(f"Paper A/B/C planning unavailable for {symbol} ({type(exc).__name__}).", flush=True)


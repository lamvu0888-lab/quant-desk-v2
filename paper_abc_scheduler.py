"""Queue display plans, record research and produce independent KLI paper-only intents."""
from dataclasses import replace
import time

from decision_flow import build_decision, price_quote_issues
from discord_monitor import monitor_dte
from market_session import ET, active_session, rth_bounds, session_state
from paper_engine import clock
from paper_scan_health import save as save_scan_health, summary as scan_health
from terminal_views import Desk, read_price, read_workspace
from v3_provenance import display_plan, simulated_feed
from terminal_data import time_or_none, chart_buckets
from data_utils import field
from webull_feed import price_source
from datetime import timedelta

from instrument_universe import DEFAULT_MONITORED as SYMBOLS, is_security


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


def context_window(now):
    if session_state(now)["status"] != "PREMARKET":
        return False
    bounds = rth_bounds(now.astimezone(ET).date())
    return bool(bounds and bounds[0]-timedelta(minutes=35) <= now < bounds[0])


def watch_permissions(journal):
    rows = journal.records("DESK", "watch_permissions", scope="watchlist", limit=1)
    payload = rows[0]["payload"] if rows else {}
    return payload if isinstance(payload, dict) else {}


def permitted_symbols(journal, feature, *, settings=None):
    if settings is None:
        settings = watch_permissions(journal)
    allowed = settings.get(feature)
    return tuple(dict.fromkeys(s for s in allowed if is_security(s))) if isinstance(allowed,list) else ()


def history_symbols(journal):
    return permitted_symbols(journal, "history")


def _cash_gate(ctx, prices):
    """Same-source price/clock contract as build_decision; flow is NOT a plan prerequisite."""
    quote = ctx.quote()
    issues = price_quote_issues(ctx, quote, setup_close=prices.get("minute_close"))
    if ctx.price_provider == "Schwab" and getattr(ctx.schwab_quote, "error", None):
        status = ctx.schwab_quote.error.status
        allowed = {"ACCESS DENIED","AUTH REQUIRED","AUTH UNAVAILABLE","COOLDOWN","DELAYED","NO QUOTE",
                   "NO SESSION","SYMBOL UNAVAILABLE","UNAVAILABLE","READ ERROR"}
        issues = ["Schwab cash quote: " + (status if status in allowed else "unavailable") + "."]
    if not prices.get("bars_ready") or simulated_feed(prices.get("bars")):
        issues.append(f"Waiting for fresh completed {ctx.price_provider} cash candles.")
    elif not issues:
        bars5 = chart_buckets(prices["candles"], 5)
        last = time_or_none(bars5[-1]["time_utc"]) + timedelta(minutes=5) if bars5 else None
        if not last or last.astimezone(ET).date() != ctx.session or not timedelta(0) <= ctx.now-last <= timedelta(minutes=7):
            issues.append("No recent completed five-minute cash bar.")
    q = time_or_none(field(quote, "price_at", "time"))
    m = prices.get("minute_close")
    return {"source":ctx.price_provider, "reasons":issues, "quote_at":q.isoformat() if q else None,
            "minute_close":m.isoformat() if m else None}


def _pick_pair(base, preference, now_fn, *, pause=time.sleep):
    """Bounded cache reread. Never splice two providers or reuse memoized quote state."""
    sources = [base.price_provider]
    if preference == "Auto":
        sources.extend(name for name, store in (("Schwab",base.schwab_store), ("Webull",base.webull_store),
                                                ("Tradytics",base.store)) if store and name != base.price_provider)
    attempts = {}
    first = None
    for delay in (0, .4, .8, 1.6):
        if delay:
            # All stores coalesce in-flight work. Never force a refresh or create a second AI job.
            if not any((base.webull_store,base.schwab_store,base.store)):
                break
            pause(delay)
        for source in sources:
            try:
                snap = None
                if source == "Webull" and base.webull_store:
                    snap = base.webull_store.prices([base.ticker]).get(base.ticker)
                candidate = replace(base, price_provider=source, webull_prices=snap, now=now_fn())
                pair = read_price(candidate)
                gate = _cash_gate(candidate, pair)
                attempts[source] = gate
                if not gate["reasons"]:
                    if source != base.price_provider:
                        candidate.price_fallback = f"Preferred {base.price_provider} cash pair did not pass the plan checks."
                    return candidate, pair, list(attempts.values())
                if first is None or source == base.price_provider:
                    first = (candidate, pair)
            except Exception:
                attempts[source] = {"source":source,"reasons":["Cash price inputs could not be read."]}
    ctx, prices = first or (base, None)
    return ctx, prices, list(attempts.values())


def paper_closeout(now):
    bounds = rth_bounds(now.astimezone(ET).date())
    return bool(bounds and bounds[1] <= now <= bounds[1] + timedelta(minutes=20))


def scan_plans(scenarios, store, webull, schwab, preference="Auto", now_fn=clock, *,
               review_journal=None, watchlist=None):
    now = now_fn()
    if scenarios is not None:
        scenarios.drain()
    settings = watch_permissions(review_journal) if review_journal is not None else {}
    ai_symbols = permitted_symbols(review_journal, "ai", settings=settings) if review_journal is not None else SYMBOLS
    window = planning_window(now)
    if window == "PREMARKET":
        if scenarios:
            scenarios.premarket(ai_symbols, now)
        return
    if scenarios is not None and context_window(now):
        scenarios.prewarm(ai_symbols,now)
        return
    paper_enabled = review_journal is not None and watchlist is not None and watchlist.ready()
    closeout = paper_enabled and paper_closeout(now)
    if not closeout and (session_state(now)["status"] != "OPEN" or not (window == "OPEN" or review_journal is not None)):
        return
    recorded = permitted_symbols(review_journal, "history", settings=settings)
    permitted_paper = set(permitted_symbols(review_journal, "paper", settings=settings))
    monitored = permitted_symbols(review_journal, "monitor", settings=settings)
    # Paper can generate KLI when Discord is suspended. Never enroll from defaults,
    # and use the same journal scan IDs and ticker/setup cooldown as Discord.
    kli_symbols = tuple(s for s in monitored if s in permitted_paper or s in recorded)
    scan_symbols = tuple(s for s in kli_symbols if s in permitted_paper) if closeout else (
        *kli_symbols, *ai_symbols, *recorded)
    diagnostics = []
    for symbol in dict.fromkeys(scan_symbols):
        now = now_fn()
        if not (paper_closeout(now) if closeout else session_state(now)["status"] == "OPEN"):
            break
        queue = not closeout and scenarios is not None and symbol in ai_symbols and planning_window(now) == "OPEN"
        if not queue and symbol not in recorded and symbol not in kli_symbols:
            continue
        report = not closeout and symbol in kli_symbols and symbol in permitted_paper
        phase = ("no_watchlist" if watchlist is None else "stale_watchlist"
                 if not paper_enabled else "evaluated")
        attempts, source, plan, original, kli = (), None, None, None, None
        original_error = kli_error = False
        try:
            dte = monitor_dte(store, symbol, active_session(now), now, schwab)
            source = price_source(symbol, preference, webull, schwab)
            ctx = Desk(symbol, now, store, False, False, dte, True, source,
                       webull_store=webull, schwab_store=schwab)
            ctx.expiry_waiting = dte is None
            if symbol in kli_symbols:
                ctx.journal = review_journal
            ctx, prices, attempts = _pick_pair(ctx, preference, now_fn)
            if symbol in kli_symbols:
                # _pick_pair clones Desk; attach non-dataclass flags to the selected instance.
                permitted_here = symbol in permitted_paper and (watchlist is None or watchlist.allows(symbol))
                ctx.monitor_features = ("monitor",) + (("paper",) if permitted_here else ()) + (
                    ("history",) if symbol in recorded else ()) + (("ai",) if symbol in ai_symbols else ())
            now = ctx.now
            source = ctx.price_provider
            if not (paper_closeout(now) if closeout else session_state(now)["status"] == "OPEN"):
                report = False
                continue
            queue = queue and planning_window(now) == "OPEN"
            if prices is None:
                if phase == "evaluated":
                    phase = "no_prices"
                if queue:
                    scenarios.planner_wait(symbol, str(active_session(now)), "Regular", now,
                                           "No cash price source could be read.", providers=attempts)
                continue
            read = read_workspace(ctx, prices=prices, include_flow=False) if closeout else read_workspace(ctx, prices=prices)
            plan, *_ = build_decision(ctx, read, warm_options=False, defer_contract=True)
            if plan.get("symbol") != symbol or display_plan(plan):
                if phase == "evaluated":
                    phase = "invalid_plan"
                plan = None
                continue
            if (paper_enabled and symbol in kli_symbols and "paper" in ctx.monitor_features
                    and watchlist.allows(symbol)):
                try:
                    from monitor_engine import process_paper_scan
                    original = process_paper_scan(review_journal, ctx, read, flags=ctx.monitor_features, plan=plan)
                except Exception as exc:
                    original_error = True
                    print(f"Original/Early paper scan unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if closeout:
                continue
            if symbol in recorded:
                try:
                    from v3_movement import record
                    record(review_journal, ctx, read, plan, paper_review=True)
                except Exception as exc:
                    print(f"Paper research recording unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if symbol in kli_symbols:
                try:
                    from kli_worker import record_scan
                    flags = ctx.monitor_features
                    if watchlist is not None and not watchlist.allows(symbol):
                        flags = tuple(flag for flag in flags if flag != "paper")
                        if phase == "evaluated":
                            phase = "stale_watchlist"
                    kli = record_scan(review_journal, ctx, read, plan, flags, allow_ai=False, get_now=now_fn)
                except Exception as exc:
                    kli_error = True
                    print(f"Paper KLI recording unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if queue and plan.get("price_context_ready") and any(not p["reasons"] for p in attempts):
                scenarios.daily(plan, read, now)
            elif queue:
                scenarios.planner_wait(symbol, str(active_session(now)), "Regular", now,
                                       "No verified cash quote and completed candle pair for this scan.",
                                       providers=attempts)
        except Exception as exc:
            if phase == "evaluated":
                phase = "scan_error"
            if queue:
                scenarios.planner_wait(symbol, str(active_session(now)), "Regular", now,
                                       "The worker could not complete this exact-symbol price scan.")
            print(f"Paper A/B/C planning unavailable for {symbol} ({type(exc).__name__}).", flush=True)
        finally:
            if report:
                try:
                    diagnostics.append((symbol, now, scan_health(
                        phase, attempts=attempts, source=source, plan=plan, early=original,
                        kli=kli, evaluated=original is not None and not display_plan(original),
                        early_error=original_error, kli_error=kli_error)))
                except Exception as exc:
                    print(f"Paper scan status unavailable ({type(exc).__name__}).", flush=True)
    if diagnostics:
        try:
            save_scan_health(review_journal, diagnostics)
        except Exception as exc:
            print(f"Paper scan status could not be saved ({type(exc).__name__}).", flush=True)

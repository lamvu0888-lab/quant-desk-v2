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
from terminal_data import time_or_none, chart_buckets, completed_boundary, first_listed_dte, listed_dtes
from tradytics_feed import Feed
from cash_pair import clocks, cash_structure_issue
from schwab_feed import current_spx_pair_during_cooldown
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
        allowed = {"ACCESS DENIED","AUTH REQUIRED","AUTH UNAVAILABLE","AUTH RESPONSE","TOKEN STORE","COOLDOWN","DELAYED","NO QUOTE",
                   "NO SESSION","SYMBOL UNAVAILABLE","UNAVAILABLE","READ ERROR"}
        issues = ["Schwab cash quote: " + (status if status in allowed else "unavailable") + "."]
    width = timedelta(minutes=5)
    bars5 = chart_buckets(prices.get("candles", []), 5)
    last = time_or_none(bars5[-1]["time_utc"]) + width if bars5 else None
    expected = completed_boundary(ctx.now,ctx.session,width)
    diagnostic = clocks(ctx,prices,last,expected)
    if not prices.get("bars_ready") or simulated_feed(prices.get("bars")):
        issues.append(f"Waiting for fresh completed {ctx.price_provider} cash candles.")
    elif expected is None:
        issues.append("No recent completed five-minute cash bar.")
    elif issue := cash_structure_issue(last, expected, prices.get("minute_close"), ctx.now):
        issues.append(issue)
    q = time_or_none(field(quote, "price_at", "time"))
    m = prices.get("minute_close")
    return {"source":ctx.price_provider, "reasons":issues, "quote_at":q.isoformat() if q else None,
            "minute_close":m.isoformat() if m else None, **diagnostic}


def _pick_pair(base, preference, now_fn, *, pause=time.sleep):
    """Bounded cache reread. Never splice two providers or reuse memoized quote state."""
    sources = [base.price_provider]
    if preference == "Auto":
        sources.extend(name for name, store in (("Schwab",base.schwab_store), ("Webull",base.webull_store),
                                                ("Tradytics",base.store)) if store and name != base.price_provider)
    attempts = {}
    first = fallback = None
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
                retained = ()
                if (source == "Schwab" and base.ticker == "SPX" and getattr(base, "paper_cash_scan", False)
                        and not candidate.preview and not candidate.paused):
                    views = current_spx_pair_during_cooldown(candidate.schwab_quote, candidate.schwab_bars, candidate.now)
                    if views:
                        retained = [name for name, feed in zip(("quote", "history"), views) if feed.cooldown_after_success]
                        candidate.schwab_quote, candidate.schwab_bars = views
                pair = read_price(candidate)
                gate = _cash_gate(candidate, pair)
                if retained:
                    gate["cooldown_cache_used"] = retained
                attempts[source] = gate
                # Before the first 5m close, a verified 1m pair can serve the KLI
                # opening check. The A/B/C gate keeps its missing-5m reason.
                opening_pair = (gate["reasons"] == ["No recent completed five-minute cash bar."]
                                and gate.get("expected_5m_close") is None and gate.get("quote_state") == "READY"
                                and gate.get("candle_state") in {"READY", "LAGGING"}
                                and session_state(candidate.now)["status"] == "OPEN")
                # A cache read starts its refresh asynchronously. A lagging minute
                # is a fallback, not a reason to stop before that refresh finishes.
                lagging = gate.get("candle_state") == "LAGGING"
                if (not gate["reasons"] or opening_pair) and not lagging:
                    if source != base.price_provider:
                        candidate.price_fallback = f"Preferred {base.price_provider} cash pair did not pass the plan checks."
                    return candidate, pair, list(attempts.values())
                if (not gate["reasons"] or opening_pair) and lagging:
                    if fallback is None or pair["minute_close"] > fallback[1]["minute_close"]:
                        fallback = (candidate, pair)
                if first is None or source == base.price_provider:
                    first = (candidate, pair)
            except Exception:
                attempts[source] = {"source":source,"reasons":["Cash price inputs could not be read."]}
    ctx, prices = fallback or first or (base, None)
    return ctx, prices, list(attempts.values())


def warm_paper_inputs(watchlist, webull, schwab, store, now):
    """Refresh authorized broker caches between scans, using their shared pacing."""
    if not watchlist or not watchlist.ready() or session_state(now)["status"] != "OPEN":
        return
    grants = {symbol: grant for symbol in SYMBOLS
              if (grant := watchlist.capture(symbol)) and {"monitor", "paper"}.issubset(grant.features)}
    # Batch the ETF cash reads so the three-ticker worker shares its request budget.
    tickers = [symbol for symbol, grant in grants.items()
               if watchlist.current(grant) and (symbol != "SPX" or not schwab)]
    prices = {}
    if webull and tickers:
        try:
            prices = webull.prices(tickers)
        except Exception as exc:
            print(f"Paper Webull cache unavailable ({type(exc).__name__}).", flush=True)
    session = active_session(now)
    for symbol, grant in grants.items():
        def read(method, *args, **kwargs):
            if not watchlist.current(grant):
                return Feed()
            try:
                return method(*args, **kwargs)
            except Exception as exc:
                print(f"Paper broker cache unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                return Feed()

        if schwab:
            if symbol == "SPX":
                from schwab_futures import request_feed
                read(request_feed, schwab)
                stream = getattr(schwab, "__dict__", {}).get("paper_stream")
                if stream:
                    read(stream.start, session, lambda g=grant: watchlist.current(g))
            read(schwab.get, "quote", symbol=symbol)
            read(schwab.get, "history", symbol=symbol)
            listing = read(schwab.get, "option_expirations", symbol=symbol)
        else:
            listing = Feed()
        # Reuse the scanner's listing preference without another Tradytics request.
        cached = read(store.get, "expirations", symbol=symbol, paused=True) if store else Feed()
        if first_listed_dte(cached, symbol, session, now) is not None:
            listing = cached
        if first_listed_dte(listing, symbol, session, now) is None:
            continue
        dates = listed_dtes(listing, session)[:2]
        ctx = Desk(symbol, now, store, False, False, None, True,
                   price_source(symbol, "Auto", webull, schwab),
                   webull_store=webull, schwab_store=schwab, webull_prices=prices.get(symbol))
        spot = read(lambda: ctx.chart_quote)
        for days in dates:
            expiry = (session + timedelta(days=days)).isoformat()
            if webull and isinstance(spot, dict):
                chain = read(webull.options, symbol, expiry, spot["price"], now)
                if tape := getattr(watchlist, "__dict__", {}).get("paper_tape"):
                    read(tape.discover, symbol, expiry, spot["price"], chain, now)
            if schwab:
                for right in ("call", "put"):
                    chain = read(schwab.get, "option_chain", symbol=symbol, expiry=expiry, right=right)
                    if isinstance(spot, dict) and (tape := getattr(watchlist, "__dict__", {}).get("paper_tape")):
                        read(tape.discover, symbol, expiry, spot["price"], chain, now)


def _settle_paper_flow(ctx, now_fn, *, pause=time.sleep):
    """Start the two native refreshes, then sample their cache without scheduling more work."""
    intervals = ("5m", "1m")
    for interval in intervals:
        ctx.timeline(interval=interval)
    # Taking a new clock on each read allows a refresh received during this scan.
    # The final cash decision clock is taken after the immutable flow observations.
    for delay in (0, .1, .25, .65):
        if delay:
            pause(delay)
        cached = replace(ctx, now=now_fn(), paused=True)
        flows = {interval: cached.timeline(interval=interval) for interval in intervals}
        if not any(feed.loading for feed in flows.values()):
            break
    return flows


def _worker_routes(ticker, preference, schwab, attempts):
    """Explain absent SPX cash routes using only worker-local configuration state."""
    if ticker != "SPX":
        return attempts
    if not schwab:
        # Retry failures can only describe a configured feed. Absence of the
        # client ID/secret pair prevents constructing any Schwab reader here.
        missing = {"source": "Schwab", "cash_codes": ["worker_source_unconfigured"],
                   "quote_state": "NOT CONFIGURED", "candle_state": "NOT CONFIGURED",
                   "reasons": ["Schwab cash source is not configured on this worker."]}
        return [missing, *(check for check in attempts if check.get("source") != "Schwab")]
    if preference not in ("Auto", "Schwab") and all(c.get("source") != "Schwab" for c in attempts):
        return [*attempts, {"source": "Schwab", "cash_codes": ["worker_source_not_selected"],
                            "reasons": ["Worker route preference did not select Schwab."]}]
    return attempts


def paper_closeout(now):
    bounds = rth_bounds(now.astimezone(ET).date())
    return bool(bounds and bounds[1] <= now <= bounds[1] + timedelta(minutes=20))


def scan_plans(scenarios, store, webull, schwab, preference="Auto", now_fn=clock, *,
               review_journal=None, watchlist=None, comparison_entries=False, stopping=None, target_room_enabled=False,
               entry_ready=None):
    if stopping is not None and stopping.is_set():
        return
    now = now_fn()
    # A persisted permission row alone may outlive the GitHub setting that
    # created it. Only the locally refreshed watchlist can authorize new work.
    if scenarios is not None:
        scenarios.drain()
        scenarios.ai_allowed = lambda symbol: bool((stopping is None or not stopping.is_set()) and watchlist
                                                   and watchlist.allows(symbol, "ai"))
    initial = watchlist.permissions() if watchlist else {}
    if not initial:
        if review_journal is not None and session_state(now)["status"] == "OPEN":
            saved = watch_permissions(review_journal)
            monitored = permitted_symbols(review_journal, "monitor", settings=saved)
            paper = permitted_symbols(review_journal, "paper", settings=saved)
            phase = "no_watchlist" if watchlist is None else "stale_watchlist"
            save_scan_health(review_journal, [(s, now, scan_health(phase)) for s in monitored if s in paper])
        return
    ai_symbols = initial.get("ai", ())
    window = planning_window(now)
    if window == "PREMARKET":
        if scenarios and ai_symbols:
            scenarios.premarket(ai_symbols, now)
        return
    if scenarios is not None and context_window(now):
        if ai_symbols:
            scenarios.prewarm(ai_symbols,now)
        return
    paper_enabled = review_journal is not None
    closeout = paper_enabled and paper_closeout(now)
    if not closeout and (session_state(now)["status"] != "OPEN" or not (window == "OPEN" or paper_enabled)):
        return
    recorded = initial.get("history", ())
    permitted_paper = set(initial.get("paper", ()))
    monitored = initial.get("monitor", ())
    kli_symbols = tuple(s for s in monitored if s in permitted_paper or s in recorded)
    scan_symbols = tuple(s for s in kli_symbols if s in permitted_paper) if closeout else (
        *kli_symbols, *ai_symbols, *recorded)
    diagnostics = []
    for symbol in dict.fromkeys(scan_symbols):
        if stopping is not None and stopping.is_set():
            break
        now = now_fn()
        if not (paper_closeout(now) if closeout else session_state(now)["status"] == "OPEN"):
            break
        grant = watchlist.capture(symbol)
        if grant is None:
            break
        flags = grant.features
        if "monitor" not in flags or not {"paper", "history", "ai"}.intersection(flags):
            continue
        started_at = now
        # A fresh 304 for the same policy extends the lease. Any intervening revision,
        # permission change, revocation or expiry invalidates this entire calculation.
        def still_allowed(grant=grant):
            return (stopping is None or not stopping.is_set()) and watchlist.current(grant)

        queue = not closeout and scenarios is not None and "ai" in flags and planning_window(now) == "OPEN"
        compare = (comparison_entries is True and scenarios is not None and paper_enabled
                   and symbol in SYMBOLS and {"monitor", "paper", "ai"}.issubset(flags))
        comparison_status = ("disabled" if comparison_entries is not True or scenarios is None else
                             "not authorized" if not compare else "outside planning window" if not queue else
                             "data not ready")
        scan_kli = paper_enabled and ("paper" in flags or "history" in flags)
        if not queue and not scan_kli:
            continue
        report = not closeout and scan_kli and "paper" in flags
        phase = "evaluated"
        attempts, source, plan, original, kli = (), None, None, None, None
        rank_attempts = {}
        read = None
        original_error = kli_error = False
        try:
            dte = monitor_dte(store, symbol, active_session(now), now, schwab)
            source = price_source(symbol, preference, webull, schwab)
            ctx = Desk(symbol, now, store, False, False, dte, True, source,
                       webull_store=webull, schwab_store=schwab)
            ctx.expiry_waiting = dte is None
            ctx.paper_cash_scan = report
            if scan_kli:
                ctx.journal = review_journal
            native_flow = None
            if scan_kli and not closeout and store is not None and is_security(symbol):
                if "paper" in flags and symbol in SYMBOLS and getattr(ctx, "expiry", None):
                    # Start background broker caches before freezing the decision clock.
                    try:
                        if getattr(ctx, "has_webull_options", False):
                            ctx.option_chain(ctx.expiry, provider="Webull")
                        if schwab:
                            for right in ("call", "put"):
                                schwab.get("option_chain", symbol=symbol, expiry=ctx.expiry, right=right, paused=False)
                    except Exception as exc:
                        print(f"Paper quote prefetch unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                native_flow = _settle_paper_flow(ctx, now_fn)
                if not still_allowed():
                    phase = "stale_watchlist"
                    continue
            ctx, prices, attempts = _pick_pair(ctx, preference, now_fn)
            attempts = _worker_routes(symbol, preference, schwab, attempts)
            if not still_allowed():
                phase = "stale_watchlist"
                continue
            if scan_kli:
                ctx.paper_risk_clock = now_fn
                ctx.paper_atm_selection = symbol in SYMBOLS
                # _pick_pair clones Desk; attach non-dataclass flags to the selected instance.
                ctx.monitor_features = tuple(feature for feature in flags if feature in ("monitor", "paper", "history", "ai", "ml"))
                if report and symbol in SYMBOLS:
                    ctx.paper_rank_attempts = rank_attempts
            if report and symbol == "SPX" and getattr(getattr(schwab, "client", None), "supports_futures_proxy", False) is True:
                # Pin before the other strategies run. A later refresh may postdate this decision.
                try:
                    ctx.profile_quotes = schwab.get("futures_proxy", paused=True)
                except Exception:
                    ctx.profile_quotes = None
                stream = getattr(schwab, "__dict__", {}).get("paper_stream")
                if stream:
                    try:
                        ctx.profile_stream = stream.window(ctx.now)
                        if callable(getattr(type(stream), "sampled_feed", None)):
                            ctx.futures_stream_feed = stream.sampled_feed(ctx.now)
                    except Exception:
                        print("Schwab futures snapshot unavailable.", flush=True)
            ctx.target_room_revision = grant.revision if target_room_enabled and {"paper", "ai"}.issubset(flags) else None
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
            if native_flow is not None:
                read = read_workspace(ctx, prices=prices, timeline=native_flow["5m"])
                read["flow_1m"] = native_flow["1m"]
            else:
                read = read_workspace(ctx, prices=prices, include_flow=not closeout)
            if not still_allowed():
                continue
            plan, *_ = build_decision(ctx, read, warm_options=False, defer_contract=True)
            if not still_allowed():
                continue
            if plan.get("symbol") != symbol or display_plan(plan):
                if phase == "evaluated":
                    phase = "invalid_plan"
                plan = None
                continue
            if hasattr(ctx, "paper_rank_attempts"):
                ctx.paper_display_quote = plan.get("option_quote")
            if ctx.target_room_revision and still_allowed() and not closeout:
                try:
                    from target_room_ai import observe
                    observe(review_journal, symbol, now, plan, ctx.target_room_revision, enabled=True,
                            market=read["regime"], levels=read["levels"])
                except Exception as exc:
                    print(f"Target-room review unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if scan_kli and "paper" in flags:
                try:
                    from monitor_engine import process_paper_scan
                    original = process_paper_scan(review_journal, ctx, read, flags=ctx.monitor_features, plan=plan,
                                                  still_allowed=still_allowed)
                    if entry_ready is not None and original and (original.get("paper_intent_id") or
                            (original.get("confirmation_modes") or {}).get("paper_intent_id")):
                        entry_ready.set()
                except Exception as exc:
                    original_error = True
                    print(f"Original/Early paper scan unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if closeout and scan_kli and "paper" in flags and still_allowed():
                from paper_session_profile import capture
                capture(ctx, read, {}, archive=True, still_allowed=still_allowed)
            if closeout or not still_allowed():
                continue
            if "history" in flags:
                try:
                    from orb_observer import cash
                    cash(review_journal, ctx, read, still_allowed)
                except Exception as exc:
                    print("ORB cash shadow unavailable", type(exc).__name__)
                try:
                    from v3_movement import record
                    record(review_journal, ctx, read, plan, paper_review=True)
                except Exception as exc:
                    print(f"Paper research recording unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            if scan_kli:
                try:
                    from kli_worker import record_scan
                    if still_allowed():
                        kli = record_scan(review_journal, ctx, read, plan, ctx.monitor_features, allow_ai=False,
                                          get_now=now_fn, still_allowed=still_allowed)
                        if entry_ready is not None and kli and kli.get("paper_intent_id"):
                            entry_ready.set()
                except Exception as exc:
                    kli_error = True
                    print(f"Paper KLI recording unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            queue = queue and still_allowed()
            if queue and plan.get("price_context_ready") and any(not p["reasons"] for p in attempts):
                published = scenarios.daily(plan, read, now, still_allowed=still_allowed)
                if compare and still_allowed():
                    try:
                        status = scenarios.record(plan, read, now, ctx, published=published,
                                                  still_allowed=still_allowed)
                        if status == "PAPER CANDIDATE":
                            comparison_status = "candidate queued"
                            if entry_ready is not None:
                                entry_ready.set()
                        elif status == "WAIT":
                            comparison_status = "waiting"
                    except Exception as exc:
                        # A comparison failure must not suppress profile and Chart Match scans.
                        comparison_status = "evaluation error"
                        print(f"Paper A/B/C comparison unavailable for {symbol} ({type(exc).__name__}).", flush=True)
            elif queue:
                scenarios.planner_wait(symbol, str(active_session(now)), "Regular", now,
                                       "No verified cash quote and completed candle pair for this scan.",
                                       providers=attempts)
        except Exception as exc:
            if phase == "evaluated":
                phase = "scan_error"
            if queue and still_allowed():
                scenarios.planner_wait(symbol, str(active_session(now)), "Regular", now,
                                       "The worker could not complete this exact-symbol price scan.")
            print(f"Paper A/B/C planning unavailable for {symbol} ({type(exc).__name__}).", flush=True)
        finally:
            if report and (stopping is None or not stopping.is_set()):
                try:
                    if not still_allowed():
                        phase = "stale_watchlist"
                        plan = original = kli = None
                        queue = False
                    payload = scan_health(
                        phase, attempts=attempts, source=source, plan=plan, early=original,
                        read=read, now=now, abc_enabled=queue,
                        kli=kli, evaluated=original is not None and not display_plan(original),
                        early_error=original_error, kli_error=kli_error)
                    payload.update(abc_comparison_status=comparison_status,
                                   scan_started_at=started_at.isoformat(), scan_watchlist_revision=grant.revision,
                                   scan_watchlist_refreshed_at=(watchlist.last_success.isoformat()
                                   if getattr(watchlist, "last_success", None) else None),
                                   scan_grants=list(grant.features), scan_worker_revision=watchlist.worker_revision)
                    profile = {}
                    if phase == "evaluated" and symbol in SYMBOLS and read and still_allowed():
                        try:
                            from profile_shadow import observe
                            gate = next((a for a in attempts if a.get("source") == source), {})
                            payload["_profile_shadow"] = observe(ctx, read, plan, gate, clock=now_fn)
                        except Exception as exc:
                            # Research failures must never suppress normal scan or rank evidence.
                            payload["_profile_shadow"] = {"symbol": symbol, "at": now.isoformat(),
                                                          "coverage": "Research capture unavailable"}
                            print(f"Shadow profile unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                        if still_allowed():
                            try:
                                from profile_paper import record as record_profile
                                record_profile(review_journal, ctx, read, payload, clock=now_fn,
                                               still_allowed=still_allowed, entry_ready=entry_ready)
                            except Exception as exc:
                                payload["profile_evaluation_error"] = True
                                print(f"Profile entry evaluation unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                        if "paper" in grant.features and still_allowed():
                            try:
                                from chart_match_paper import record as record_chart
                                payload["_chart_context"] = plan or {}
                                record_chart(review_journal, ctx, read, payload, clock=now_fn, still_allowed=still_allowed)
                                if entry_ready is not None and payload["refs"].get("chart_match"):
                                    entry_ready.set()
                            except Exception as exc:
                                payload["chart_match_error"] = True
                                payload.setdefault("families", {})["chart_match"] = "data not ready"
                                payload["chart_match_reasons"] = ["Chart match evaluation unavailable"]
                                print(f"Chart match evaluation unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                            finally:
                                payload.pop("_chart_context", None)
                        try:
                            from gamma_guide import capture as gamma_capture
                            payload.update(gamma_capture(ctx, read, payload))
                        except Exception as exc:
                            payload["gamma_review"] = {"issue": "Gamma review unavailable"}
                            print(f"Gamma review unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                        if "paper" in grant.features and still_allowed():
                            try:
                                from rotation_paper import record as record_rotation
                                record_rotation(review_journal, ctx, read, payload, now_fn, still_allowed,
                                                entry_ready=entry_ready)
                            except Exception as exc:
                                payload["rotation"] = {"reason": "Strategy scan unavailable"}
                                print(f"Rotation unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                            try:
                                from market_warnings import record as record_warning
                                warning = record_warning(ctx, read, plan, payload.get("_profile_shadow"), now_fn)
                                if warning:
                                    payload["market_warning"] = warning
                            except Exception as exc:
                                print(f"Warning observation unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                    # This is passive research only. Its full-session profile
                    # and archive lookup must not consume the frozen quote
                    # lifetime before live independent entries are reserved.
                    if phase == "evaluated" and read and (original or kli) and still_allowed():
                        from paper_session_profile import capture
                        try:
                            profile = capture(ctx, read, {"original": original, "early": original, "kli": kli})
                        except Exception as exc:
                            profile = {"coverage": "Profile capture unavailable"}
                            print(f"Paper profile unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                    if still_allowed():
                        payload["session_profile"] = profile
                        if rank_attempts:
                            payload["_paper_rank_attempts"] = {track: trace.record() for track, trace in rank_attempts.items()}
                    else:
                        payload = {**scan_health("stale_watchlist"), **{k: v for k, v in payload.items()
                                   if k.startswith("scan_")}}
                    # Attribution is loaded only after normal candidate reservations
                    # and wakeups. Do not fetch or recompute any market data here.
                    if payload.get("phase") == "evaluated" and "paper" in grant.features:
                        try:
                            from entry_context_archive import capture
                            gamma_feed = (read or {}).get("gamma_feed")
                            snapshot = getattr(gamma_feed, "snapshot", None)
                            payload["_entry_context_v1"] = capture(
                                symbol, now, plan or {}, payload,
                                model=getattr(gamma_feed, "obj", None),
                                gamma_meta=getattr(snapshot, "meta", None),
                                session_open=(rth_bounds(ctx.session) or (None,))[0])
                        except Exception as exc:
                            print(f"Entry context attribution unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                    diagnostics.append((symbol, now, payload))
                except Exception as exc:
                    print(f"Paper scan status unavailable ({type(exc).__name__}).", flush=True)
    if diagnostics:
        try:
            save_scan_health(review_journal, diagnostics)
        except Exception as exc:
            print(f"Paper scan status could not be saved ({type(exc).__name__}).", flush=True)

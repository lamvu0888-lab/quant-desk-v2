"""Shared assembly of live decision inputs and model risk checks."""
from __future__ import annotations

from instrument_universe import DEFAULT_MONITORED, is_security
from cash_pair import cash_quote_feed, cash_structure_issue, feed_issue
from contract_sources import broker_attribution_issue, native_webull_chain
from datetime import datetime, timedelta

from adaptive_exits import propose as propose_exits
from data_utils import DataError, field, utc
from dealer_hedging import hedge_scenarios, hedge_snapshot, level_crossings
from dealer_integrity import validate_exposure
from futures_proxy import price_confirmation, recent_pressure, pressure_health, webull_price_denial
from flow_diagnostics import flow_health
from schwab_futures import fetch_context as schwab_futures_context, stream_return
from v3_provenance import simulated_context, simulated_feed
from early_flow import confirmation
from footprint_policy import DISABLED as FOOTPRINT_DISABLED, footprint_enabled
from decision_engine import ENTRY_STATES, make_trade_plan
from desk_analytics import FIVE_MINUTES, MINUTE, candles_on
from iv_decision import iv_read
from market_session import ET, session_state
from movement_detector import cvd_context
from option_quotes import atm_iv_sample, option_review, quote_age
from terminal_data import (INDICES, completed_boundary, feed_has_delay, numeric, positive, same_ticker,
                           source_stamp, time_or_none)
from trade_probability import evaluate_plan
from tradingview_levels import dark_levels, dealer_levels
from tradytics_feed import Feed


def schwab_review_chain(ctx, direction):
    """Display fallback only. Execution still ranks and verifies its own broker books."""
    if ctx.preview or not ctx.schwab_store or not ctx.expiry or direction not in (-1, 1):
        return Feed()
    right = "call" if direction > 0 else "put"
    feed = ctx.schwab_store.get("option_chain", symbol=ctx.ticker, expiry=str(ctx.expiry),
                                right=right, paused=ctx.paused)
    snap = feed.snapshot
    if (not snap or feed.error or snap.received_at > ctx.now or snap.meta.get("source") != "Schwab"
            or broker_attribution_issue(snap.meta, "Schwab")
            or any(broker_attribution_issue(row, "Schwab") or
                   (at := time_or_none(row.get("updated_at"))) and at > snap.received_at for row in feed.rows)):
        return Feed(loading=feed.loading)
    return feed


def usable_exposure(ctx, greek, feed):
    return validate_exposure(ctx, greek, ctx.expiry, feed)[0]


def surface_is_usable(ctx, feed):
    obj = feed.obj
    stamp = source_stamp("volatility", feed, ctx.ticker)
    return bool(obj and obj.get("symbol") in (None, ctx.ticker) and stamp == ctx.session
                and not feed.error and not ctx.paused and not feed_has_delay(feed))


def get_hedge(ctx, gamma_feed=None):
    feeds = {"gamma": gamma_feed if gamma_feed is not None else ctx.exposure("gamma")}
    feeds.update({name: ctx.exposure(name) for name in ("vanna", "charm", "delta")})
    objects = {name: usable_exposure(ctx, name, feed) for name, feed in feeds.items()}
    return hedge_snapshot(objects, ctx.now, preview=ctx.preview), feeds


def price_quote_issues(ctx, quote, *, setup_close=None):
    if ctx.paused:
        return ["Price polling is paused."]
    stamp = time_or_none(field(quote, "price_at", "time"))
    if ctx.price_provider == "Schwab":
        issues = [] if ctx.schwab_quote_state == "FRESH QUOTE" else [f"Schwab {ctx.ticker} quote · {ctx.schwab_quote_state}."]
    elif ctx.price_provider == "Webull":
        issues = [] if ctx.webull_quality.get("quote_ready") else ["Waiting for a fresh Webull price."]
    else:
        issues = []
        quote_feed = ctx.quote_feed()
        if (positive(quote.get("price")) is None or stamp is None or stamp.astimezone(ET).date() != ctx.session
                or not 0 <= (ctx.now - stamp).total_seconds() <= 120 or quote.get("stale") is True
                or quote.get("session") not in (None, "regular")):
            issues.append("Waiting for a current Tradytics regular-session price.")
        if quote_feed.error or feed_has_delay(quote_feed) or (numeric(quote.get("delay_minutes")) or 0) > 0:
            issues.append("Tradytics price feed has a reported delay or error.")
        if not quote_feed.snapshot:
            issues.append("Waiting for a Tradytics quote snapshot.")
    if not issues:
        problem = feed_issue(cash_quote_feed(ctx), ctx.ticker, ctx.now, ctx.price_provider, stamp)
        if problem:
            issues.append(f"{ctx.price_provider} cash quote: {problem}.")
    if not issues and setup_close and stamp and stamp < setup_close:
        issues.append(f"Waiting for a {ctx.price_provider} quote from the setup candle close or later.")
    return issues


def read_iv(ctx, vol, regime, spot, expiry, webull_chain=None):
    if webull_chain is None:
        webull_chain = ctx.option_chain(expiry, provider="Webull")[0] if expiry and ctx.has_webull_options else Feed()
    sample = atm_iv_sample(webull_chain, ctx.ticker, expiry, spot, ctx.now,
                           max_age=ctx.option_max_age, paused=ctx.paused)
    report = iv_read(vol.obj, expiry, ctx.now, spot, regime, usable=surface_is_usable(ctx, vol), atm_sample=sample)
    if report["atm"] is not None and not sample:
        # Tradytics receipt time can advance with an unchanged upstream surface.
        stamp = time_or_none(field(vol.obj, "time", "updated_at"))
        if ctx.preview and vol.snapshot:
            stamp = min(vol.snapshot.received_at, ctx.now)
            report["atm_source"] = "Preview"
        report["atm_at"] = stamp.isoformat() if stamp else None
    else:
        report["atm_at"] = sample["as_of"] if sample else None
    return report


from v3_movement import enabled as v3_enabled, signal as movement_signal, prior_state, resolve_state


def build_decision(ctx, read, *, warm_options=True, defer_contract=False):
    quote = ctx.quote()
    spot = positive(quote.get("price"))
    stamp = time_or_none(field(quote, "price_at", "time"))
    quote_issues = price_quote_issues(ctx, quote, setup_close=read.get("minute_close"))
    # A route can return its best available pair for diagnostics even when all providers
    # failed. Apply the same structural check to every strategy consuming that pair.
    cash_issues = list(quote_issues)
    if not read.get("bars_ready", True):
        cash_issues.append(f"Waiting for fresh completed {ctx.price_provider} candles.")
    if session_state(ctx.now)["status"] == "OPEN":
        five_close = utc(read["buckets"][-1]["time_utc"]) + FIVE_MINUTES if read["buckets"] else None
        expected = completed_boundary(ctx.now, ctx.session, FIVE_MINUTES)
        if issue := cash_structure_issue(five_close, expected, read.get("minute_close"), ctx.now):
            cash_issues.append(issue)
    quality = list(dict.fromkeys([*read["reasons"], *cash_issues]))
    gamma_feed = read["gamma_feed"]
    gamma, gamma_issue = validate_exposure(ctx, "gamma", ctx.expiry, gamma_feed)
    def decision_chain(provider):
        feed, label = ctx.option_chain(ctx.expiry, provider=provider)
        if hasattr(ctx, "paper_rank_attempts"):
            ctx.paper_display_chain_reads.append((feed, label, str(ctx.expiry), "decision read", "display input"))
        return feed, label

    if hasattr(ctx, "paper_rank_attempts"):
        ctx.paper_display_chain_reads = []
    use_webull_chain = bool(ctx.expiry and ctx.has_webull_options)
    webull_chain = decision_chain("Webull")[0] if use_webull_chain and warm_options else Feed()
    iv = read_iv(ctx, read["vol"], read["regime"], spot, ctx.expiry, webull_chain=webull_chain)
    gamma_levels = dealer_levels(gamma, spot, 0)
    session = session_state(ctx.now)
    minute_close = read.get("minute_close")
    points = []
    use_footprint = footprint_enabled()
    footprint_source = "Footprint unavailable" if use_footprint else FOOTPRINT_DISABLED
    cvd_proxy = None
    cross_market = None
    futures_status = {}
    pressure_diagnostics = {s: pressure_health(None,s,minute_close,ctx.now,future=ctx.ticker=="SPX",
                            disabled=not use_footprint or ctx.paused or not ctx.webull_store or session["status"]!="OPEN")
                            for s in (("ES","MES") if ctx.ticker=="SPX" else (ctx.ticker,))}
    if (ctx.ticker == "SPX" and ctx.webull_store and
            callable(getattr(ctx.webull_store, "futures_activity", None)) and minute_close and not ctx.paused):
        for root in ("ES", "MES"):
            feed = ctx.webull_store.futures_activity(root, ctx.now, ctx.session, paused=ctx.paused)
            read.setdefault("paper_futures_bars", {})[root] = feed
            health = pressure_health(feed,root,minute_close,ctx.now,future=True,disabled=not use_footprint)
            pressure_diagnostics[root] = health
            if use_footprint and getattr(ctx, "paper_risk_clock", None) and hasattr(ctx.webull_store, "cached_futures_footprint"):
                contract, raw = ctx.webull_store.cached_futures_footprint(root, ctx.session)
                if contract:
                    from futures_proxy import standalone_footprint_health
                    read.setdefault("independent_footprints", {})[root] = standalone_footprint_health(
                        raw, root, contract, minute_close, ctx.now)
            if feed.error or not feed.snapshot or simulated_feed(feed) or feed_has_delay(feed) or feed.snapshot.meta.get("delay_minutes") != 0:
                denial = webull_price_denial(feed.error)
                futures_status[root] = {
                    "price": (f"Webull HTTP 403 · {denial}" if denial else "Waiting for verified zero-delay Webull candles"),
                    "footprint": "Waiting for a verified contract" if use_footprint else FOOTPRINT_DISABLED,
                }
                continue
            aligned = price_confirmation(feed.obj.get("points", []), minute_close, feed.obj.get("contract"))
            futures_status[root] = {
                "price": "Aligned completed candles" if aligned else "Waiting for two matching completed futures candles",
                "footprint": (FOOTPRINT_DISABLED if not use_footprint else
                              "Webull denied footprint access" if feed.obj.get("footprint_status") == "FOOTPRINT ACCESS DENIED"
                              else "Waiting for three matching finalized footprint minutes"),
            }
            if not cross_market:
                cross_market = aligned
            if health["status"] == "aligned":
                futures_status[root]["footprint"] = "Observed footprint confirmed"
            if health["status"] != "aligned":
                continue
            candidate = feed.obj.get("points", [])
            value = recent_pressure(candidate, minute_close)
            if not points or value is not None and cvd_proxy is None:
                points = candidate
                footprint_source = f"{root} footprint proxy"
                if value is not None:
                    cvd_proxy = {**value, "symbol": feed.obj.get("contract"), "quality": "footprint"}
    elif ctx.ticker not in INDICES and minute_close:
        value = cvd_context(read["candles"], ctx.session, minute_close, f"{ctx.ticker} estimated share CVD")
        if value["delta"] is not None:
            cvd_proxy = {**value, "symbol": ctx.ticker, "quality": "estimated"}
    if (use_footprint and session["status"] == "OPEN" and not ctx.paused and not ctx.preview and minute_close
            and ctx.ticker not in INDICES and callable(getattr(ctx.webull_store, "stock_footprint", None))):
        footprint = ctx.webull_store.stock_footprint(ctx.ticker)
        health = pressure_health(footprint,ctx.ticker,minute_close,ctx.now)
        pressure_diagnostics[ctx.ticker] = health
        if health["status"] == "aligned":
            footprint_source = f"{ctx.ticker} observed footprint"
            points = footprint.obj.get("points", [])
            pressure = recent_pressure(points, minute_close)
            if pressure is not None:
                cvd_proxy = {**pressure, "symbol": ctx.ticker, "quality": "footprint"}
    if cross_market is None:
        cross_market = stream_return(ctx, minute_close)
    future_proxy = schwab_futures_context(ctx, minute_close)
    if future_proxy:
        leg = future_proxy["legs"][future_proxy["primary"]]
        change = leg.get("change_pct")
        if change is not None and cross_market is None:
            cross_market = {"symbol":leg["contract"], "at":leg["time"], "change_pct":change,
                            "direction":int(change > 0) - int(change < 0), "source":"Schwab",
                            "method":"sampled futures return", "shadow":True}
    dealer_scenario = None

    room_review = None

    def assemble(levels):
        return make_trade_plan(candles=read["candles"], buckets=read["buckets"], flow_rows=read["flow"].rows,
                               levels=levels, now=ctx.now, session=ctx.session, expiry=ctx.expiry, dte=ctx.dte,
                               spot=spot, regime=read["regime"], iv=iv, gamma=gamma, quality_reasons=quality,
                               quote_at=stamp.isoformat() if stamp else None, minutes_left=session["minutes_left"],
                               source=ctx.price_provider, preview=ctx.preview,
                               flow_usable=read.get("flow_state", "Aligned") == "Aligned",
                               cvd_proxy=cvd_proxy, dealer_scenario=dealer_scenario, target_room_review=room_review)

    levels = read["levels"] + gamma_levels
    plan = assemble(levels)
    if getattr(ctx, "target_room_revision", None) and not ctx.preview:
        from target_room_ai import assessment
        room_review = assessment(ctx.journal, ctx.ticker, ctx.now, plan, ctx.target_room_revision)
        plan = assemble(levels)
    plan["footprint_enabled"] = use_footprint
    box = plan.get("range_reversal")
    if box and box["direction"] and gamma and spot:
        snapshot, _ = get_hedge(ctx, read["gamma_feed"])
        if snapshot and snapshot["complete"]:
            shock = "Down / IV up" if box["direction"] > 0 else "Up / IV down"
            scenarios = hedge_scenarios(snapshot, spot, read["regime"]["atr"], session["minutes_left"])
            dealer_scenario = next(({k: row[k] for k in ("scenario", "horizon", "total")} for row in scenarios
                                    if row["horizon"] == 5 and row["scenario"] == shock and row["total"] is not None), None)
            if dealer_scenario:
                plan = assemble(levels)
                plan["footprint_enabled"] = use_footprint
    flow1 = Feed()
    if is_security(ctx.ticker) and session["status"] == "OPEN" and not ctx.paused:
        flow1 = read["flow_1m"] if "flow_1m" in read else ctx.timeline(interval="1m")
    # Evaluate movement before entry and option gates. A fresh ignition should request
    # an immediate contract read on the worker even while a strategy remains in WAIT.
    sig = None
    movement_issue = False
    if v3_enabled("MOVEMENT", True) and is_security(ctx.ticker):
        gamma_time = source_stamp("exposure", read["gamma_feed"], ctx.ticker) if gamma else None
        inputs = {**plan, "cross_market": cross_market, "gamma_at": gamma_time.isoformat() if gamma_time else None,
                  "iv_at": iv["atm_at"]}
        try:
            sig = movement_signal(ctx, read, inputs, flow1, points, footprint_source, gamma)
            if sig.get("price") is not None:
                sig = resolve_state(sig, prior_state(getattr(ctx, "journal", None), ctx, sig))
        except (ValueError, TypeError, ArithmeticError, KeyError):
            movement_issue = True
    ignition = bool(sig and sig["state"].endswith("IGNITION"))
    def needs_market_checks():
        return plan["status"] in (*ENTRY_STATES, "GET READY") or bool(
            plan.get("confirmed") and not box and plan["direction"] and not quality and not plan["blocks"])

    if needs_market_checks() and ctx.ticker not in INDICES:
        dark = ctx.get("dark_levels", symbol=ctx.ticker, window=5, limit=30)
        dark_day = source_stamp("dark_levels", dark, ctx.ticker)
        if dark.snapshot and not dark.error and not feed_has_delay(dark) and dark_day == ctx.session:
            levels += dark_levels(same_ticker(dark.rows, ctx.ticker), dark.snapshot.received_at.isoformat(), 3)
            plan = assemble(levels)
    if use_webull_chain and not warm_options and (needs_market_checks() or ignition):
        webull_chain, _ = decision_chain("Webull")
        iv = read_iv(ctx, read["vol"], read["regime"], spot, ctx.expiry, webull_chain=webull_chain)
        if iv["atm_sample"]:
            plan = assemble(levels)
    if (callable(getattr(ctx, "paper_risk_clock", None)) and native_webull_chain(webull_chain, ctx.ticker, str(ctx.expiry))
            and webull_chain.snapshot.received_at <= ctx.now):
        # Ranking runs later on the same frozen scan. A background refresh can
        # replace this book between the display read and the ranking read.
        ctx.paper_option_chain_at_cutoff = (ctx.ticker, str(ctx.expiry), ctx.now, webull_chain)
    plan["symbol"] = ctx.ticker
    plan["rank_contracts"] = bool(is_security(ctx.ticker) and v3_enabled("SELECTION", True))
    if box:
        plan["price_fallback"] = bool(ctx.price_fallback)
    plan["underlying_cost_bps"] = 1.0
    plan["data_reasons"] = quality
    plan["cash_issues"] = cash_issues
    bar_at = time_or_none(plan["bar"])
    gamma_at = source_stamp("exposure", read["gamma_feed"], ctx.ticker) if gamma else None
    flow_stamp = read.get("flow_stamp")
    plan["flow_at"] = flow_stamp.isoformat() if flow_stamp else plan["flow"].get("stamp")
    direction = plan.get("direction")
    floor = positive((plan.get("flow") or {}).get("floor"))
    plan["flow_diagnostics"] = {
        "5m": flow_health(read.get("flow"),ctx,5,read.get("price_stamp"),direction,floor,2),
        "1m": flow_health(flow1,ctx,1,minute_close,direction,floor/5 if floor else None,3),
    }
    plan["pressure_diagnostics"] = pressure_diagnostics
    if ctx.ticker=="SPX":
        plan["futures_feed_status"] = futures_status
    plan["gamma_at"] = gamma_at.isoformat() if gamma_at else None
    dealer_model = time_or_none(gamma_feed.obj.get("time")) if gamma_feed else None
    dealer_receipt = time_or_none(gamma_feed.snapshot.received_at) if gamma_feed and gamma_feed.snapshot else None
    plan["feed_timing"] = {"quote_age": quote_age(stamp, ctx.now), "quote_ready": not quote_issues,
                           "minute_at": minute_close.isoformat() if minute_close else None,
                           "minute_age": quote_age(minute_close, ctx.now),
                           "flow_at": flow_stamp.isoformat() if flow_stamp else None,
                           "flow_age": quote_age(flow_stamp, ctx.now), "flow_state": read.get("flow_state", "Waiting"),
                           "dealer_age": quote_age(gamma_at, ctx.now),
                           "dealer_model_at": dealer_model.isoformat() if dealer_model else None,
                           "dealer_received_at": dealer_receipt.isoformat() if dealer_receipt else None,
                           "dealer_state": gamma_issue or "Verified"}
    plan["iv_source"], plan["iv_at"] = iv["atm_source"], iv["atm_at"]
    plan["price_watch"] = read.get("price_watch")
    plan["price_trend"] = read.get("price_trend")
    review = None
    research_feed = webull_chain
    archive_chain = ctx.offers("chain")
    if use_webull_chain and (warm_options or needs_market_checks() or ignition):
        review = option_review(webull_chain, "Webull", ctx.ticker, ctx.expiry, spot, plan["direction"], ctx.now,
                               max_age=ctx.option_max_age, paused=ctx.paused)
        if not review["ready"] and (needs_market_checks() or ignition) and archive_chain:
            alternate_chain, source = decision_chain("Tradytics")
            alternate = option_review(alternate_chain, source, ctx.ticker, ctx.expiry, spot, plan["direction"], ctx.now,
                                      max_age=ctx.option_max_age, paused=ctx.paused)
            if alternate["ready"]:
                research_feed = alternate_chain
                review = alternate
    elif needs_market_checks() or ignition:
        chain, source = decision_chain("Tradytics") if ctx.expiry and archive_chain else (Feed(), "Broker")
        research_feed = chain
        review = option_review(chain, source, ctx.ticker, ctx.expiry, spot, plan["direction"], ctx.now,
                               max_age=ctx.option_max_age, paused=ctx.paused)
    if (review is not None and not review["ready"] and not archive_chain and not defer_contract
            and ctx.schwab_store and ctx.expiry and is_security(ctx.ticker) and (needs_market_checks() or ignition)):
        fallback = schwab_review_chain(ctx, plan["direction"])
        alternate = option_review(fallback, "Schwab", ctx.ticker, ctx.expiry, spot, plan["direction"], ctx.now,
                                  max_age=ctx.option_max_age, paused=ctx.paused)
        if alternate["ready"] or not use_webull_chain:
            review, research_feed = alternate, fallback
    if review is not None:
        plan["option_quote"] = review
        if plan["status"] in ENTRY_STATES and not review["ready"] and not (defer_contract and plan["rank_contracts"]):
            plan["status"] = "GET READY"
            plan["missing"].append(f"Awaiting a current exact-expiry option quote. {review['source']} status · {review['status']}.")
    plan["cvd"] = cvd_context(read["candles"], ctx.session, time_or_none(plan["entry_bar"]),
                              f"{ctx.ticker} estimated share CVD")
    if ctx.ticker in INDICES:
        plan["cvd"] = {"label": "Native share CVD unavailable for this index", "delta": None, "close": None}
    plan["price_context_ready"] = bool(not cash_issues and read.get("bars_ready", True) and not ctx.paused and not read["bars"].error and
                                       not feed_has_delay(read["bars"]) and bar_at and
                                       0 <= (ctx.now - bar_at).total_seconds() <= (FIVE_MINUTES + 2 * MINUTE).total_seconds())
    plan["dealer_note"] = ("Negative GEX can amplify moves" if plan["gex"] is not None and plan["gex"] < 0 else
                           "Positive GEX can dampen moves" if plan["gex"] is not None and plan["gex"] > 0 else
                           "Model flat" if plan["gex"] == 0 else "Gamma snapshot unavailable")
    plan["iv_guidance"] = iv["guidance"]
    plan["reference_move"] = iv["reference_move"]
    plan["premium_review_required"] = bool(ctx.expiry and (iv["ratio"] or 0) >= 1.5 and
                                           max(iv["rank30"] or 0, iv["percentile30"] or 0) >= .8)
    gamma_prices = gamma.get("levels") if isinstance(gamma.get("levels"), dict) else {}
    plan["gamma_levels"] = {key: positive(gamma_prices.get(key)) for key in ("flip", "call_wall", "put_wall")}
    if spot and gamma_levels:
        wall = min((level for level in gamma_levels if level.label.endswith("wall")),
                   default=None, key=lambda level: abs(level.price - spot))
        if wall:
            plan["nearest_wall"] = {"label": wall.label, "price": wall.price, "distance": wall.price - spot}
    quote_feed = ctx.quote_feed() if ctx.price_provider == "Tradytics" else None
    if quote_feed and quote_feed.snapshot:
        delay = numeric(quote.get("delay_minutes"))
        if delay is None:
            delay = numeric(quote_feed.snapshot.meta.get("delay_minutes"))
        plan["delay_status"] = "Provider reports zero delay" if delay == 0 else "Provider did not specify quote delay" if delay is None else "Provider reports delay"
    elif ctx.price_provider == "Webull":
        delay = ctx.webull_quality.get("delay_minutes")
        plan["delay_status"] = ("Webull reports zero delay" if delay == 0 else "Webull reports delay" if delay else
                                "Webull quote freshness is checked using its market timestamp")
    elif ctx.price_provider == "Schwab":
        realtime = quote.get("realtime")
        plan["delay_status"] = ("Schwab marks the index quote real-time" if realtime is True else
                                "Schwab marks the index quote delayed" if realtime is False else
                                "Schwab quote entitlement is unverified")
    day = candles_on(read["buckets"], ctx.session)
    plan["crossings"] = (level_crossings(day[-2]["close"], day[-1]["close"], plan["gamma_levels"])
                         if len(day) >= 2 and not quality and gamma_at and gamma_at <= utc(day[-1]["time_utc"]) else [])
    plan["confirmation_modes"] = confirmation(plan, ctx.now, flow1, points, footprint_source, read["candles"])
    if is_security(ctx.ticker):
        plan["adaptive_exit"] = propose_exits(plan, read["regime"].get("atr"), levels)
    if simulated_context(ctx, read) or simulated_feed(flow1) or simulated_feed(research_feed):
        plan["demo"] = True
        if sig:
            sig["preview"] = True
    if movement_issue:
        plan["v3_input_issue"] = "Movement research received an invalid observation."
    if future_proxy:
        plan["futures_cvd"] = future_proxy
    if sig:
        if ctx.ticker == "SPX":
            sig["futures_cvd"] = future_proxy
            sig["futures_feed_status"] = futures_status
            legs = (future_proxy or {}).get("legs", {})
            sig["features"].update(proxy_es=legs.get("ES", {}).get("imbalance"),
                                   proxy_mes=legs.get("MES", {}).get("imbalance"),
                                   proxy_composite=(future_proxy or {}).get("composite"),
                                   proxy_webull=sig["features"].get("footprint_pressure"))
        plan["movement_v3"] = sig
        try:
            if v3_enabled("RECORD") and ctx.expiry and research_feed.snapshot and not quote_issues:
                from option_quotes import observed_option_samples
                plan["v3_quote_samples"] = observed_option_samples(
                    research_feed, (review or {}).get("source"), ctx.ticker, ctx.expiry, ctx.now,
                    max_age=ctx.option_max_age, paused=ctx.paused)
            if (not defer_contract and v3_enabled("SELECTION",True) and sig["side"] and sig["price"] and ctx.expiry and research_feed.snapshot
                    and not quote_issues and (v3_enabled("RECORD") or "IGNITION" in sig["state"])):
                from v3_contract_track import comparison
                plan["v3_contracts"] = comparison(ctx, research_feed, sig, plan)
        except (ValueError, TypeError, ArithmeticError, KeyError):
            plan["v3_input_issue"] = "Movement or contract research received an invalid observation."
    return plan, iv


def finalize_contract(ctx, plan, read, *, mode=None, track=None):
    """An exact verified contract is required before an underlying setup can authorize a paper entry."""
    from paper_engine import EXECUTION_BOOKS, BASELINE, ranking_capacity
    track = track or BASELINE
    attempts = getattr(ctx, "paper_rank_attempts", None)
    trace = None
    watch_rank = (plan["status"] == "GET READY" and plan.get("rank_contracts")
                  and (getattr(ctx, "paper_atm_selection", False) or (plan.get("model") or {}).get("p_tp1") is not None))
    if (isinstance(attempts, dict) and (plan["status"] in ENTRY_STATES or watch_rank) and not ctx.preview
            and ((track in EXECUTION_BOOKS and "gemini" not in plan) or plan.get("standalone_abc") is True)):
        from paper_rank_audit import RankAttempt
        trace = RankAttempt(plan, plan.get("option_quote") or getattr(ctx, "paper_display_quote", None), ctx)
        attempts[track] = trace
    if not plan.get("rank_contracts"):
        if trace is not None:
            trace.result.update(status="not ranked", gate="Contract ranking disabled")
        if is_security(ctx.ticker) and plan.get("structural_risk") and plan["status"] in ENTRY_STATES:
            return {**plan, "status":"WAIT","missing":["Enable contract comparison for stressed paper risk sizing."]}
        return plan
    from contract_recommendation import recommend

    risk_clock = getattr(ctx, "paper_risk_clock", None)
    strategy_only = (getattr(ctx, "paper_atm_selection", False) and track in EXECUTION_BOOKS
                     and ctx.ticker in DEFAULT_MONITORED and not ctx.preview and "gemini" not in plan)
    capacity, issue, buying_power = (None, "Preview scenario", None) if ctx.preview else ranking_capacity(
        getattr(ctx, "journal", None), risk_clock or ctx.now, track)
    capacity_checked = risk_clock() if risk_clock else ctx.now
    if trace is not None:
        trace.start(capacity_checked)
    if strategy_only:
        mode = "paper_atm"
    ranking = recommend(ctx, plan, read, mode=mode, remaining_loss=capacity, buying_power=buying_power,
                        **({"trace": trace} if trace is not None else {}))
    ranking.update(daily_capacity_verified=capacity is not None, daily_capacity=capacity,
                   capacity_track=track, capacity_issue=issue, capacity_checked_at=capacity_checked.isoformat())
    if capacity == 0 and ranking.get("status") in ("qualified", "developing"):
        ranking.update(status="unavailable", selected=None, reason=issue)
    elif ranking.get("status") == "qualified" and capacity is None:
        ranking.update(status="developing", reason=f"{issue}. Position size is provisional.")
    elif capacity == 0 and issue and ranking.get("reason") == "No verified remaining daily paper loss capacity.":
        ranking["reason"] = issue
    if trace is not None:
        trace.finish(ranking)
    plan = {**plan, "contract_recommendation": ranking}
    selected = ranking.get("selected")
    if selected:
        plan["option_quote"] = {
            "expiry": selected["expiry"], "right": selected["type"], "status": "Fresh quote",
            **{key: selected.get(key) for key in ("contract", "source", "strike", "bid", "ask", "iv",
                                                  "delta", "gamma", "quote_at")},
            "ready": True,
        }
    if plan["status"] in ENTRY_STATES and (not selected or ranking["status"] != "qualified"):
        plan["awaiting_ranked_quote"] = True
        plan["status"] = "WAIT" if plan.get("structural_risk") else "GET READY"
        plan["missing"] = [ranking["reason"], *plan.get("missing", [])]
    return plan


def model_summary(candles, plan, asof, *, n=1000, include_stress=True, strategies=("Immediate",)):
    try:
        result = evaluate_plan(candles, plan, asof, n=n, strategies=strategies, include_stress=include_stress)
    except DataError as exc:
        return {"error": str(exc)}
    base = result["models"]["Gaussian baseline"].get("Immediate") or {}
    main = result["models"]["Conditioned block"].get("Immediate") or {}
    stress = result["models"].get("Jump stress", {}).get("Immediate") or {}
    return {"version": result["version"], "p_tp1": main.get("p_tp1"), "p_tp2": main.get("p_tp2"),
            "p_stop": main.get("p_stop_before_tp2"), "baseline_p_tp1": base.get("p_tp1"),
            "ev_r": main.get("ev_r"), "ev_ci": main.get("ev_ci"), "baseline_ev_ci": base.get("ev_ci"),
            "stress_ev_r": stress.get("ev_r"), "stress_p_tp1": stress.get("p_tp1"), "paths": n,
            "horizon": result["horizon"], "sessions": result["sessions"]}


def apply_model_gate(plan, model, validation=None):
    """The model may veto an entry. Positive exploratory EV cannot authorize one."""
    plan = {**plan, "model": model, "blocks": list(plan["blocks"]), "missing": list(plan["missing"])}
    if validation:
        plan["validation_sample"] = validation.get("n", 0)
        if validation.get("qualified"):
            plan["validation"] = "Prospectively evaluated · TP1"
        if validation.get("expectancy_qualified"):
            plan["expectancy_validation"] = "Prospectively evaluated · underlying paper R"
    if plan["status"] not in ENTRY_STATES:
        return plan
    if model.get("p_tp1") is None:
        plan["status"] = "GET READY"
        plan["missing"].append(model.get("error") or "Comparable price-path simulation.")
    elif model["ev_ci"][1] < 0 and model["baseline_ev_ci"] and model["baseline_ev_ci"][1] < 0:
        plan["status"] = "AVOID"
        plan["blocks"].append("Both price-path models estimate negative expectancy after the modeled cost.")
    elif (model["baseline_p_tp1"] is not None and abs(model["p_tp1"] - model["baseline_p_tp1"]) > .25
          or model["stress_p_tp1"] is not None and abs(model["p_tp1"] - model["stress_p_tp1"]) > .20):
        plan["status"] = "GET READY"
        plan["missing"].append("Probability estimates differ materially between the scenario models.")
    elif validation and validation.get("expectancy_qualified") and validation.get("realized_ev_ci", [0, 0])[1] < 0:
        plan["status"] = "AVOID"
        plan["blocks"].append("Comparable paper outcomes show negative realized expectancy.")
    elif plan.get("premium_review_required"):
        plan["status"] = "GET READY"
        plan["missing"].append("Review the executable option premium. Exact-expiry ATM IV is at least 1.50× trailing RV and the 30-day IV rank or percentile is at least 80%.")
    return plan


def current_minute_close(candles):
    return (utc(candles[-1]["time_utc"]) + MINUTE) if candles else None

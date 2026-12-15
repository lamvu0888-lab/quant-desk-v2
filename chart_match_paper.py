"""Standalone paper producer for a confirmed live Chart Match Breakout."""
from copy import copy
from datetime import timedelta

import chart_match_strategy as strategy
from entry_score import MIN_ENTRY_SCORE
from market_session import rth_bounds
from movement_detector import ENTRY_COOLDOWN
from option_quotes import EXECUTION_QUOTE_SECONDS, spread_fraction
from structural_risk import buffered, paper_budget
from terminal_data import numeric, positive, time_or_none
from v3_provenance import display_only, display_plan, simulated_context

KEY = "chart_match"
KIND = "chart_match_entry"
NAME = strategy.NAME
SYMBOLS = ("SPY", "QQQ", "SPX")
MINUTE = timedelta(minutes=1)


def _scores(study):
    """Score independent evidence, never treat shape similarity as a probability."""
    side, n, checks = study["direction"], study["n"], study["checks"]
    votes = "higher" if side == 1 else "lower"
    if (side not in (1,-1) or n < strategy.MIN_DAYS or len(checks) != 4
            or len(set(study["days"])) != n or not all(d < study["day"] for d in study["days"])
            or {(r["interval"],r["horizon"]) for r in checks} != {(1,5),(1,15),(3,5),(3,15)}
            or not all(2*n <= 3*r[votes] <= 3*n and side*numeric(r["difference"]) > 0 for r in checks)):
        return {}
    return dict(aligned_charts=15, paired_advantage=15, completed_trend=15, price_break=15,
                depth=min(20, 5*(n-strategy.MIN_DAYS)), agreement=5*sum(r[votes]==n for r in checks))


def valid_chart_intent(symbol, track, payload, origin):
    """Check frozen evidence, actual ranked book and costs before ledger admission."""
    from contract_recommendation import MAX_RELATIVE_SPREAD
    from paper_engine import valid_plan
    from paper_limits import DAILY_STOP, FEE, MAX_DEBIT
    from ranked_position import approved_series
    from target_room_ai import FLOOR
    try:
        plan = payload["plan"]
        rec = plan["contract_recommendation"]
        row = rec["selected"]
        study = plan["chart_match"]
        at, bar, cash, ranked, quoted, received, capacity_at = map(time_or_none, (
            origin, plan["entry_bar"], plan["quote_at"], rec["origin"], row["quote_at"],
            row["received_at"], rec["capacity_checked_at"]))
        opened, closed = rth_bounds(plan["session"])
        side = plan["direction"]
        scores = _scores(study)
        risk = plan["structural_risk"]
        if (symbol not in SYMBOLS or track != NAME or plan["setup"] != track or plan["symbol"] != symbol
                or plan["strategy_family"] != "Chart Match" or plan.get("paper_producer") != "standalone"
                or payload.get("paper_only") is not True or payload.get("paper_producer") != "standalone"
                or set(plan["monitor_features"]) != {"monitor","paper"} or not valid_plan(plan)
                or any(display_only(obj) or obj.get("simulated") for obj in (payload, plan, rec, row, study))
                or plan["confirmed"] is not True or study["status"] != "CONFIRMED" or study["mode"] != "Live"
                or study["source"] != plan["source"] or plan["source"] not in ("Schwab","Webull")
                or study["direction"] != side or study["day"] != plan["session"]
                or plan["score"] != sum(scores.values()) or scores != plan["component_scores"]
                or study["close"] != plan["entry"] or plan["trigger"] != study["trigger"]
                or study["invalidation"] != plan["invalidation"] or risk["reference"] != study["invalidation"]
                or not positive(risk["buffer"]) or plan["stop"] != risk["stop"]
                or side*(plan["invalidation"]-plan["stop"]) <= 0
                or side*(plan["trigger"]-plan["invalidation"]) <= 0
                or plan["hold"] != 15 or not opened+30*MINUTE <= bar <= cash <= ranked <= capacity_at <= at
                or bar != opened+study["minute"]*MINUTE or at >= bar+MINUTE or at+15*MINUTE > closed
                or not quoted <= received <= ranked or (at-cash).total_seconds() >= EXECUTION_QUOTE_SECONDS
                or rec["capacity_track"] != NAME or rec["daily_capacity_verified"] is not True
                or rec.get("strategy_only") or rec["mode"] != "risk_adjusted"
                or rec["spot"] != plan["price"] or time_or_none(rec["spot_at"]) != cash
                or row["source"] not in ("Webull","Schwab") or row["eligible"] is not True
                or numeric(row["delay_minutes"]) != 0 or not positive(row["expected_net"])
                or numeric(row["risk_reward"]) < FLOOR or spread_fraction(row) > MAX_RELATIVE_SPREAD
                or not all(size and size.is_integer() for size in map(positive,(row["bid_size"],row["ask_size"])))
                or not positive(row["risk_per_contract"]) or not positive(rec["daily_capacity"])):
            return False
        for price in (plan["entry"],plan["price"]):
            if (side*(price-plan["trigger"]) <= 0
                    or side*(plan["tp1"]-price) < FLOOR*side*(price-plan["stop"])):
                return False
        spec, issue = approved_series(dict(plan=plan, symbol=symbol, origin=origin), at)
        qty = row["quantity"]
        return bool(not issue and type(qty) is int and 1 <= qty <= min(2,row["ask_size"])
                    and (row["ask"]*spec.multiplier+FEE)*qty <= MAX_DEBIT
                    and qty*row["risk_per_contract"] <= min(paper_budget(),abs(DAILY_STOP),rec["daily_capacity"]))
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return False


def _plan(ctx, read, study, quote):
    from target_room_ai import target_price, FLOOR
    side, entry = study["direction"], study["close"]
    regime = read.get("regime") or {}
    atr = positive(regime.get("atr"))
    scores = _scores(study)
    if not atr or sum(scores.values()) < MIN_ENTRY_SCORE:
        return None
    policy = buffered(study["invalidation"], side, atr, regime.get("label"))
    policy["reason"] = "Opposite edge of the preceding three completed minutes"
    stop = policy["stop"]
    distance = side*(entry-stop)
    tp1 = target_price(entry, side, 2*distance)
    tp2 = target_price(entry, side, 3*distance)
    spot = quote["price"]
    if (distance <= 0 or side*(spot-study["trigger"]) <= 0 or side*(tp1-spot) < FLOOR*side*(spot-stop)):
        return None
    return dict(strategy_family="Chart Match", setup=NAME, symbol=ctx.ticker, source=ctx.price_provider,
                session=str(ctx.session), paper_producer="standalone", monitor_features=["monitor","paper"],
                status="ENTER LONG" if side==1 else "ENTER SHORT", confirmed=True, direction=side,
                chart_match=study, component_scores=scores, score=sum(scores.values()), rank_contracts=True,
                price_context_ready=True, regime=regime.get("label"), price=spot,
                quote_at=time_or_none(quote["at"]).isoformat(), detected=ctx.now.isoformat(),
                entry_bar=time_or_none(read["minute_close"]).isoformat(), hold=15,
                entry=entry, trigger=study["trigger"], invalidation=study["invalidation"],
                stop=stop, tp1=tp1, tp2=tp2, structural_risk=policy,
                rr=side*(tp1-spot)/(side*(spot-stop)), target_basis="2R and 3R from the confirmed close")


def _observe(journal, ctx, read, payload, clock, still_allowed):
    from chart_match_data import prepare
    from chart_match_plan import study
    from decision_flow import finalize_contract
    from monitor_engine import strategy_record
    from paper_evidence import stages
    from terminal_views import _current_cash_pair

    def finish(phase, reason):
        payload.setdefault("families", {})[KEY] = phase
        payload[KEY+"_reasons"] = [reason]

    flags = {"monitor","paper"}
    plan = payload.get("_chart_context") or {}
    if (not strategy.entries_enabled() or ctx.ticker not in SYMBOLS or not journal
            or not flags.issubset(getattr(ctx,"monitor_features",()) or ())
            or not flags.issubset(payload.get("scan_grants") or ())
            or not getattr(ctx,"paper_atm_selection",False) or not callable(getattr(ctx,"paper_risk_clock",None))
            or not still_allowed()):
        return finish("not scanned","Chart Match paper permission unavailable")
    if (payload.get("phase") != "evaluated" or payload.get("source") != ctx.price_provider
            or ctx.price_provider not in ("Webull","Schwab") or ctx.paused or ctx.preview
            or simulated_context(ctx,read) or display_plan(plan) or plan.get("symbol") != ctx.ticker
            or not read.get("bars_ready") or not _current_cash_pair(ctx,read)):
        return finish("data not ready","Waiting for a verified live quote and cash bars")
    bounds = rth_bounds(ctx.session)
    quote = ctx.chart_quote or {}
    at = time_or_none(quote.get("at"))
    bar = time_or_none(read.get("minute_close"))
    def fresh(now):
        return (bounds and bar and at and bounds[0]+30*MINUTE <= bar <= at <= ctx.now <= now < bar+MINUTE
                and now+15*MINUTE <= bounds[1] and (now-at).total_seconds() < EXECUTION_QUOTE_SECONDS)
    if not fresh(clock()) or quote.get("source") != ctx.price_provider or not positive(quote.get("price")):
        return finish("data not ready","Need current cash and a complete 15-minute holding window")
    worker = copy(ctx)
    worker.journal = journal
    worker._chart_cache = vars(journal).setdefault("_chart_cache", {})
    context = {"futures_cvd": plan.get("futures_cvd")} if ctx.ticker=="SPX" else {}
    data = prepare(worker,read,context)
    if data["mode"] != "Live":
        return finish("data not ready","Verified live chart history unavailable")
    evidence = study(data,data["day"],data["minute"])
    payload["chart_match_review"] = {k:evidence[k] for k in
        ("status","direction","reason","n","trigger","invalidation","close","minute","day") if k in evidence}
    if evidence["status"] != "CONFIRMED":
        return finish("setup rejected",evidence["reason"])
    if evidence["mode"] != "Live" or evidence["source"] != ctx.price_provider:
        return finish("data not ready","Live Chart Match context unavailable")
    candidate = _plan(worker,read,evidence,quote)
    if not candidate:
        return finish("setup rejected","Breakout price, score, structural risk or target room unavailable")
    if not still_allowed() or not fresh(clock()):
        return finish("data not ready","Chart Match observation expired")
    # Use the ordinary dollar-risk ranker. The ATM ranker uses a different per-trade sizing rule.
    worker.paper_atm_selection = False
    # Use the same verified history as the chart, even during the first 120 minutes.
    # prepare() has already deduplicated sessions, symbols and completed minutes.
    history = [row for day, (_, rows, received) in sorted(data["sessions"].items())
               if day < data["day"] and received <= bar for row in rows]
    rank_read = dict(read, candles=(history+data["rows"])[-2400:])
    ranked = finalize_contract(worker,candidate,rank_read,mode="risk_adjusted",track=NAME)
    stage = stages(ranked,ctx.ticker,ctx.now)
    payload.setdefault("stages",{})[KEY] = stage
    payload[KEY] = stage["status"]
    if not stage["selected"] or stage["rank"] != "qualified":
        return finish("option ranking rejected",stage["capacity_gate"] or stage["rank_gate"] or "No qualified ranked option")
    intent = dict(plan=strategy_record(ranked), paper_only=True, paper_producer="standalone")
    ident = f"{KIND}:{ctx.ticker}:{bar.isoformat()}"
    with journal.connection() as db:
        now = clock()
        if not still_allowed() or not strategy.entries_enabled():
            return finish("not scanned","Chart Match paper permission expired")
        if not fresh(now) or not valid_chart_intent(ctx.ticker,NAME,intent,now):
            return finish("option ranking rejected","Chart Match quote, capacity, size or debit check failed")
        if (not journal._claim_entry_window(db,ctx.ticker,KIND,now,ENTRY_COOLDOWN)
                or not journal._insert(db,ident,ctx.ticker,KIND,str(ctx.session),now,intent)):
            return finish("setup rejected","Duplicate breakout or setup cooldown")
    payload.setdefault("refs",{})[KEY] = ident
    payload.setdefault("queued_at",{})[KEY] = now.isoformat()
    payload.setdefault("families",{})[KEY] = "candidate queued"


def record(journal, ctx, read, payload, *, clock, still_allowed):
    """Isolate optional research and ranking failures from the other paper books."""
    try:
        _observe(journal,ctx,read,payload,clock,still_allowed)
    except Exception as exc:
        payload.setdefault("families",{})[KEY] = "data not ready"
        payload[KEY+"_reasons"] = ["Chart Match paper evaluation unavailable"]
        print(f"Chart Match paper evaluation unavailable ({type(exc).__name__}).", flush=True)

"""Promote only new, authenticated standalone signals into separate paper books.

The observer remains passive. No replay, prior scan, dashboard or Discord path
calls this producer. A reservation still requires a subsequent executable book.
"""
from datetime import timedelta

from entry_score import MIN_ENTRY_SCORE
from market_session import calendar, rth_bounds
from movement_detector import ENTRY_COOLDOWN
from option_quotes import EXECUTION_QUOTE_SECONDS
from profile_books import PROFILE_KINDS, profile_entries_enabled, valid_profile_intent
from profile_context import listed_contract
from target_room_ai import FLOOR
from terminal_data import numeric, positive, time_or_none
from v3_provenance import display_only, simulated_context

MINUTE = timedelta(minutes=1)
KINDS = {setup: kind for kind, setup in PROFILE_KINDS.items()}


def _synchronized(ctx, obs, now, *, require_volume=True):
    through = ctx.now.replace(second=0, microsecond=0)
    bounds = rth_bounds(ctx.session)
    quote = ctx.chart_quote or {}
    cash, received, bars, decision = (time_or_none(obs.get(k)) for k in
                                      ("cash_at", "cash_received_at", "bar_received_at", "decided_at"))
    if (not bounds or not bounds[0]+10*MINUTE <= through < bounds[1]
            or not all((cash, received, bars, decision)) or not through <= bars <= ctx.now
            or not through <= cash <= received <= ctx.now <= decision <= now < through+MINUTE
            or (now-cash).total_seconds() >= EXECUTION_QUOTE_SECONDS or obs.get("source") != ctx.price_provider
            or time_or_none(obs.get("at")) != ctx.now or time_or_none(obs.get("through")) != through
            or quote.get("source") != ctx.price_provider or time_or_none(quote.get("at")) != cash
            or not positive(obs.get("spot")) or positive(quote.get("price")) != obs["spot"]):
        return False
    if not require_volume:
        return True
    if ctx.ticker == "SPX":
        return (listed_contract(obs.get("instrument")) and numeric(obs.get("basis")) is not None
                and time_or_none(obs.get("basis_at")) == through-2*MINUTE)
    return obs.get("instrument") == ctx.ticker


def _plan(ctx, obs, signal):
    """Use the observed boundary, buffered stop and first target without moving them."""
    from paper_engine import valid_plan
    setup, side = signal["setup"], signal["side"]
    profile = signal["profile"]
    through = time_or_none(obs["through"])
    expected = (through-2*MINUTE if profile == "developing"
                else rth_bounds(calendar().previous_session(str(ctx.session)).date())[1])
    frozen = obs.get(profile) or {}
    if (profile not in ("prior","developing") or time_or_none(frozen.get("through")) != expected
            or display_only(frozen) or display_only(signal) or signal.get("simulated")
            or type(side) is not int or side not in (-1,1) or obs.get("regime") in ("Chop", "Warming up")):
        return None, "Frozen profile or confirmation unavailable"
    entry, trigger, stop, invalid, target = (positive(signal.get(k)) for k in
                                            ("entry", "trigger", "stop", "invalidation", "tp1"))
    policy = signal.get("structural_risk") or {}
    spot = obs["spot"]
    if (not all((entry, trigger, stop, invalid, target, positive(signal.get("level"))))
            or entry != positive(obs["bar"]["close"]) or not positive(policy.get("buffer"))
            or policy.get("stop") != stop or policy.get("reference") != invalid or side*(invalid-stop) <= 0
            or any(side*(price-trigger) <= 0 or side*(price-invalid) <= 0 for price in (spot, entry))):
        return None, "Trigger or structural invalidation lost"
    room = min(side*(target-price)/(side*(price-stop)) for price in (spot, entry))
    if room+1e-9 < FLOOR:
        return None, "Insufficient room to the first target"

    # An evidence checklist, not a probability. Only confirmed hypotheses reach
    # here. Missing optional context earns no points and creates no extra veto.
    aligned = "Up" if side == 1 else "Down"
    evidence = dict(profile_reaction=25, confirmed_structure=25, target_room=20,
                    trend=10 if obs.get("trend") == aligned else 0,
                    flow=10 if signal.get("flow") == "supportive" else 0,
                    cvd=10 if signal.get("cvd") == "supportive" else 0)
    score = sum(evidence.values())
    if score < MIN_ENTRY_SCORE:
        return None, "Below the paper entry score minimum"
    plan = dict(symbol=ctx.ticker, source=ctx.price_provider, session=str(ctx.session), strategy_family="Profile",
                paper_producer="standalone", monitor_features=["monitor","paper"], setup=setup,
                status="ENTER LONG" if side == 1 else "ENTER SHORT", direction=side, score=score,
                component_scores=evidence, confirmed=True, price_context_ready=True, rank_contracts=True,
                price=spot, quote_at=obs["cash_at"], entry_bar=obs["through"], detected=obs["at"],
                trigger=trigger, entry=entry, invalidation=invalid, stop=stop, structural_risk=dict(policy, reason=signal["reason"]),
                tp1=target, tp2=signal.get("tp2"), rr=room, hold=15, regime=obs.get("regime"),
                profile=profile, profile_through=frozen["through"], profile_instrument=obs["instrument"],
                profile_volume_source=frozen.get("volume_source"), profile_start=frozen.get("start"),
                profile_level=signal["level"], target_basis=signal["target_basis"], confirmation=signal["reason"])
    if not valid_plan(plan):
        return None, "Invalid profile plan"
    return plan, None


def _consider(journal, ctx, read, obs, signal, row, clock, still_allowed):
    from decision_flow import finalize_contract
    from monitor_engine import strategy_record
    from paper_evidence import stages
    if not _synchronized(ctx, obs, clock()):
        row.update(phase="data not ready", reason="Synchronized price or volume expired")
        return
    plan, issue = _plan(ctx, obs, signal)
    if issue:
        row.update(phase="setup rejected", reason=issue)
        return
    if not still_allowed():
        return
    ranked = finalize_contract(ctx, plan, read, track=plan["setup"])
    stage = stages(ranked, ctx.ticker, ctx.now)
    row["stage"] = stage
    if not stage["selected"] or stage["rank"] != "qualified":
        row.update(phase="option ranking rejected",
                   reason=stage["capacity_gate"] or stage["rank_gate"] or "No qualified near-money contract")
        return
    payload = dict(plan=strategy_record(ranked), paper_producer="standalone", paper_only=True)
    kind = row["kind"]
    # A deterministic key spans restarts, broker switches and repeated scans
    # of the same completed minute. A stale rank does not consume the window.
    ident = f"{kind}:{ctx.ticker}:{obs['through']}:{plan['direction']}"
    with journal.connection() as db:
        at = clock()
        if not still_allowed() or not profile_entries_enabled():
            row.update(phase="not scanned", reason="Profile entry permission unavailable")
            return
        if not _synchronized(ctx, obs, at) or not valid_profile_intent(ctx.ticker, plan["setup"], payload, at):
            row.update(phase="option ranking rejected", reason="Reservation expired or failed final verification")
            return
        if (not journal._claim_entry_window(db, ctx.ticker, kind, at, ENTRY_COOLDOWN)
                or not journal._insert(db, ident, ctx.ticker, kind, str(ctx.session), at, payload)):
            row.update(phase="setup rejected", reason="Duplicate signal or setup cooldown")
            return
        row.update(ref=ident, queued_at=at.isoformat(), phase="candidate queued")


def reserve(journal, ctx, read, observation, *, clock, still_allowed, entry_ready=None):
    obs = observation or {}
    flags = getattr(ctx, "monitor_features", ()) or ()
    if (not journal or not obs.get("signals") or obs.get("available") is not True
            or ctx.ticker not in ("SPY", "QQQ", "SPX") or ctx.ticker != obs.get("symbol")
            or ctx.paused or simulated_context(ctx, read) or display_only(obs) or obs.get("simulated")
            or not getattr(ctx, "paper_atm_selection", False) or not callable(getattr(ctx, "paper_risk_clock", None))
            or not {"monitor","paper"}.issubset(flags) or not still_allowed() or not profile_entries_enabled()):
        return []
    results = []
    for signal in obs["signals"]:
        kind = KINDS.get(signal.get("setup")) if isinstance(signal, dict) else None
        if not kind or not still_allowed():
            continue
        row = dict(kind=kind, phase="not scanned")
        try:
            _consider(journal, ctx, read, obs, signal, row, clock, still_allowed)
        except Exception as exc:
            # One bad rank must not suppress other strategies or scan evidence.
            row = dict(kind=kind, phase="data not ready", reason="Profile paper evaluation unavailable")
            print(f"Paper profile unavailable for {ctx.ticker} {kind} ({type(exc).__name__}).", flush=True)
        # _consider returns only after the journal transaction commits. Wake
        # the ledger before ranking another independent book, not at batch end.
        if row.get("ref") and entry_ready is not None:
            entry_ready.set()
        results.append(row)
    return results


def record(journal, ctx, read, payload, *, clock, still_allowed, entry_ready=None):
    """Add profile gates alongside the original families without changing their decisions."""
    obs = payload.get("_profile_shadow") or {}
    if not obs or not still_allowed():
        return
    enabled = profile_entries_enabled()
    if not enabled:
        payload["profile_default"] = "entries paused"
    elif not obs.get("available") or not (obs.get("prior") or obs.get("developing")):
        payload["profile_default"] = "data not ready"
        payload["profile_reason"] = obs.get("coverage") if not obs.get("available") else "No usable frozen profile"
    else:
        payload["profile_default"] = "no confirmed setup"
        if not obs.get("signals"):
            payload["profile_reason"] = obs.get("reason")
    decisions = reserve(journal, ctx, read, obs, clock=clock, still_allowed=still_allowed, entry_ready=entry_ready)
    for row in decisions:
        kind = row["kind"]
        payload["families"][kind] = row["phase"]
        if row.get("reason"):
            payload[kind+"_reasons"] = [row["reason"]]
        if row.get("stage"):
            payload["stages"][kind] = row["stage"]
            payload[kind] = row["stage"]["status"]
        if row.get("ref"):
            payload["refs"][kind] = row["ref"]
            payload["queued_at"][kind] = row["queued_at"]

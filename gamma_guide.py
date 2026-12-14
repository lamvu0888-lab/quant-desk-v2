"""Descriptive gamma context. No provider calls, reservations or strategy mutations."""
from datetime import timedelta
from dealer_integrity import validate_exposure
from market_session import ET, rth_bounds
from terminal_data import numeric, positive, time_or_none
from v3_provenance import display_only


def interpret(ctx, feed, spot, *, paper=False):
    opened, closed = rth_bounds(ctx.session)
    if paper and ctx.now < opened + timedelta(minutes=30):
        return {"issue": "Opening 30 minutes excluded"}
    if getattr(ctx, "expiry_waiting", False):
        return {"issue": "Waiting for a listed expiry"}
    if not positive(spot):
        return {"issue": "Waiting for verified cash price"}
    model, issue = validate_exposure(ctx, "gamma", ctx.expiry, feed, display=not paper)
    if issue:
        return {"issue": issue}
    stamp = time_or_none(model["time"])
    if ctx.now >= closed and (closed - stamp).total_seconds() > 420:
        return {"issue": "No closing gamma snapshot"}
    for layer in (model, feed.snapshot.meta, *model["rows"]):
        if (layer.get("ticker") not in (None, ctx.ticker) or layer.get("incomplete_sample") or layer.get("comparable") is False
                or (paper or not ctx.preview) and (display_only(layer) or layer.get("simulated"))):
            return {"issue": "Unverified gamma sample"}
    total = numeric(model.get("total"))
    local = []
    for row in model["rows"]:
        k, net = positive(row.get("strike")), numeric(row.get("net"))
        if not k or net is None:
            return {"issue": "Incomplete strike data"}
        if abs(k-spot) <= .02*spot:
            local.append((k, net))
    peak = max((abs(v) for _, v in local), default=0)
    if total is None or not peak or not min(local)[0] < spot < max(local)[0]:
        return {"issue": "Need net gamma and strikes on both sides within 2%"}
    major = sorted([k, 1 if v > 0 else -1] for k, v in local if abs(v) >= .5*peak)
    return dict(spot=spot, regime="Positive" if total > 0 else "Negative" if total < 0 else "Neutral",
                major=major, scope=ctx.scope, at=stamp.astimezone(ET).strftime("%H:%M:%S"))


def comparison(guide, plan):
    side = numeric(plan.get("direction"))
    entry = positive(plan.get("entry")) or positive(plan.get("trigger"))
    if guide.get("issue") or side not in (-1, 1) or not entry:
        return {}
    ahead = sorted((side*(k-entry), k, sign) for k, sign in guide["major"] if side*(k-entry) >= 0)
    if not ahead:
        return {"note": "No major strike ahead in range"}
    gap, strike, sign = ahead[0]
    target, stop = positive(plan.get("target") or plan.get("tp1")), positive(plan.get("stop"))
    wall = next((k for _, k, s in ahead if s > 0), None)
    notes = []
    if gap <= .001*guide["spot"]:
        notes.append("Entry near major GEX")
    if wall and target and side*(target-entry) > 0 and side*(target-wall) >= 0:
        notes.append("Positive GEX at or before TP1")
    risk = side*(entry-stop) if stop else None
    return dict(strike=strike, sign=sign, gap=round(gap, 4), wall=wall,
                room_r=round(abs(wall-entry)/risk, 2) if wall and risk and risk > 0 else None,
                note=" · ".join(notes))


def overview(ctx, feed, quote, plan):
    if ctx.now < rth_bounds(ctx.session)[1] and (quote.get("quoteAge") or 0) > 30:
        return {"issue": "Waiting for fresh cash price"}
    guide = interpret(ctx, feed, quote.get("spot"))
    if guide.get("issue"):
        return guide
    spot = guide["spot"]
    guide["plan"] = comparison(guide, plan or {})
    major = guide.pop("major")
    guide["below"] = max((k for k, s in major if s > 0 and k < spot), default=None)
    guide["above"] = min((k for k, s in major if s > 0 and k > spot), default=None)
    guide["accel"] = min((k for k, s in major if s < 0), key=lambda k: abs(k-spot), default=None)
    guide["pin"] = min((k for k, s in major if s > 0 and abs(k-spot) <= .001*spot
                        and guide["regime"] == "Positive"), key=lambda k: abs(k-spot), default=None)
    guide["nearest"] = min(major, key=lambda pair: abs(pair[0]-spot))
    return guide


def capture(ctx, read, payload):
    from paper_scan_health import PAPER_TRACKS
    obs = payload.get("_profile_shadow") or {}
    guide = interpret(ctx, read.get("gamma_feed"), obs.get("spot"), paper=True)
    stages = payload.get("stages") or {}
    signals = {s["setup"]: s for s in obs.get("signals", [])}
    comparisons = {}
    for key, name in PAPER_TRACKS.items():
        signal = signals.get(name, {})
        plan = stages.get(key) or dict(signal, direction=signal.get("side"))
        comparisons[key] = comparison(guide, plan)
    # The scan event already stores the full profile observation. Project only
    # the fields needed by Trade Plan into the single latest health row.
    summary = {k: obs.get(k) for k in ("regime", "trend", "structure_3m", "instrument", "coverage", "basis", "volume_source", "fallback")}
    for field in ("prior", "developing"):
        summary[field] = {k: (obs.get(field) or {}).get(k) for k in ("val", "poc", "vah")}
    summary["signals"] = {name: {k: s.get(k) for k in ("side", "trigger", "entry", "stop", "tp1", "reason")}
                          for name, s in signals.items()}
    return dict(gamma_review={**guide, "tracks": comparisons}, _profile_view=summary)

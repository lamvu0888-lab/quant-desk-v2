"""Read-only profile/structure projection. Never returns a paper intent."""
from datetime import timedelta
import json

from dealer_integrity import validate_exposure
from market_session import rth_bounds
from profile_context import build, cash_minutes
from profile_structure import evaluate
from terminal_data import completed_boundary, interval_length, numeric, positive, time_or_none
from v3_provenance import simulated_context
from workspace_data import _flow


def _study(ctx, read, rows, *, chart):
    data = build(ctx, read, chart=chart, validated_rows=rows)
    study = evaluate(rows, str(ctx.session), ctx.now, data["prior"], data["developing"])
    return data, study


def chart_study(ctx, read, options, interval, figure):
    """Pin confirmations to the visible candle containing the closing minute."""
    data, study = _study(ctx, read, cash_minutes(ctx, read), chart=True)
    opened, closed = rth_bounds(ctx.session)
    width = interval_length(interval)
    traces = (figure or {}).get("data", [])
    x = traces[0].get("x", []) if traces else []
    slots = {at: pos for row, pos in zip(options["bars"][-780:], x)
             if (at := time_or_none(row.get("time_utc"))) and opened <= at < closed}
    events = []
    for event in study["events"]:
        stamp = time_or_none(event["at"])
        start = opened + ((stamp - opened - timedelta(microseconds=1)) // width) * width
        if start in slots:
            events.append(dict(event, x=slots[start]))
    data.pop("developing")
    data.update(events=events, startX=min(slots.values(), default=None), regime=study["regime"],
                trend=study["trend"], structure_3m=study["structure_3m"])
    json.dumps(data, allow_nan=False)
    return data


def _alignment(value, side):
    if value is None:
        return "unavailable"
    if value == 0:
        return "neutral"
    return "supportive" if value * side > 0 else "opposing"


def _annotations(ctx, read, plan, through, signals):
    """Optional context only. Never require an optional feed to qualify price."""
    cvd = plan.get("cvd_proxy") or {}
    delta = numeric(cvd.get("delta")) if time_or_none(cvd.get("close")) == through else None
    net, gamma, flow_at = None, {}, None
    if read.get("flow_state") == "Aligned" and read.get("flow"):
        try:
            points, close = _flow(ctx, read["flow"])
            if points and close and close == completed_boundary(ctx.now, ctx.session, timedelta(minutes=5)):
                net, flow_at = points[-1]["net"], close.isoformat()
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
    if read.get("gamma_feed"):
        try:
            gamma, _ = validate_exposure(ctx, "gamma", ctx.expiry, read["gamma_feed"])
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
    for s in signals:
        side, entry = s["side"], s["entry"]
        s.update(cvd=_alignment(delta, side), flow=_alignment(net, side))
        ahead = [(k, v) for row in gamma.get("rows", [])
                 if (k := positive(row.get("strike"))) and (v := numeric(row.get("net"))) is not None
                 and v and side*(k-entry) > 0]
        if ahead:
            strike, gex = min(ahead, key=lambda pair: abs(pair[0]-entry))
            s.update(gamma_strike=strike, gamma_net=gex, gamma_distance=abs(strike-entry))
    return dict(cvd_delta=delta, cvd_quality=cvd.get("quality") if delta is not None else None,
                cvd_source=cvd.get("symbol") if delta is not None else None,
                flow_net=net, flow_at=flow_at, gamma_at=gamma.get("time"))


def observe(ctx, read, plan, gate, *, clock):
    """Capture frozen inputs only after existing strategies have finished."""
    from profile_option_replay import cached_books
    at = ctx.now
    symbol = ctx.ticker
    bounds = rth_bounds(ctx.session)
    if (symbol not in ("SPY", "QQQ", "SPX") or not bounds or not bounds[0] <= at < bounds[1]
            or ctx.paused or simulated_context(ctx, read)):
        return None
    source = ctx.price_provider
    record = dict(symbol=symbol, source=source, at=at.isoformat(), signals=[], books=[])
    through = at.replace(second=0, microsecond=0)
    quote, receipt = time_or_none(gate.get("quote_at")), time_or_none(gate.get("quote_received_at"))
    spot = positive(plan.get("price"))
    if (gate.get("source") != source or gate.get("quote_state") != "READY"
            or gate.get("candle_state") != "READY" or gate.get("reasons")
            or not spot or not quote or not receipt or not through <= quote <= receipt <= at
            or time_or_none(plan.get("quote_at")) != quote or plan.get("symbol") != symbol
            or time_or_none(gate.get("minute_close")) != through):
        return dict(record, coverage="Synchronized cash pair unavailable")
    rows = cash_minutes(ctx, read)
    if not rows or time_or_none(rows[-1]["time_utc"]) != through - timedelta(minutes=1):
        return dict(record, coverage="Latest completed minute unavailable")
    data, study = _study(ctx, read, rows, chart=False)
    record.update(spot=spot, cash_at=quote.isoformat(), cash_received_at=receipt.isoformat(),
                  bar_received_at=gate.get("bar_received_at"), through=through.isoformat(),
                  bar={k: positive(rows[-1][k]) for k in ("open", "high", "low", "close")})
    record.update({k: study[k] for k in ("signals", "reason", "regime", "trend", "structure_3m")})
    record.update({k: data[k] for k in ("instrument", "basis", "basis_at", "coverage", "available", "migration")})
    record.update(rotation_volume=data.get("rotation_volume"), volume_source=data.get("source"), fallback=data.get("fallback"))
    for key in ("prior", "developing"):
        if data[key]:
            record[key] = {k: v for k, v in data[key].items() if k != "bins"}
    if record["signals"]:
        record.update(_annotations(ctx, read, plan, through, record["signals"]))
    # Retain subsequent snapshots even without a fresh setup. Never warm a chain.
    try:
        record["books"] = cached_books(ctx, spot)
    except Exception:
        record["book_issue"] = "Option cache unreadable"
    record["decided_at"] = clock().isoformat()
    json.dumps(record, allow_nan=False)
    return record

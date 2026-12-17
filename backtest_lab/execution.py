"""Order-free archive adapter. Requires verified, firm and sized observations."""

from datetime import timedelta
from math import isfinite

from market_session import ET, rth_bounds
from paper_limits import FEE, premium_stop_hit
from v3_options import contract_spec

from .store import eastern, stamp


def valid(q, code, mode, size, age):
    try:
        return (
            q["contract"] == code
            and q["evidence"] == mode
            and q.get("source")
            and not any(q.get(k) for k in ("synthetic", "delayed", "stale", "indicative"))
            and all(isfinite(q[k]) for k in ("bid", "ask", "bid_size", "ask_size"))
            and 0 < q["bid"] <= q["ask"]
            and min(q["ask_size"], q["bid_size"]) >= size
            and 0 <= (stamp(q["received"]) - stamp(q["time"])).total_seconds() <= age
        )
    except (KeyError, ValueError, TypeError):
        return False


def simulate(
    intent,
    contract,
    events,
    *,
    evidence="Real quotes",
    fee=FEE,
    exchange=0.0,
    slip=0.0,
    latency=1.0,
    widen=1.0,
    size=1,
    age=5,
    exit_rule="Baseline",
    entry_window_ms=None,
    ceiling=None,
):
    """Single-leg long. An exit at a price trigger still requires a later executable bid."""
    if evidence not in ("Real quotes", "Estimated") or exit_rule not in ("Baseline", "Structural", "Premium"):
        raise ValueError("Unknown cohort")
    if (
        not all(isfinite(v) and v >= 0 for v in (fee, exchange, slip, latency, age, widen))
        or widen < 1
        or type(size) != int
        or size < 1
    ):
        raise ValueError("Invalid execution assumptions")
    spec = contract_spec(contract, intent["symbol"])
    side = 1 if contract["type"] == "call" else -1
    decision = stamp(intent["signal"])
    bounds = rth_bounds(decision.astimezone(ET).date())
    if not bounds or not bounds[0] <= decision < min(bounds[1], spec.last_trade) or side != intent["side"]:
        return {"status": "Ineligible series or session"}
    if stamp(contract["selected_at"]) > decision:
        return {"status": "Selection after signal"}
    due = decision + timedelta(seconds=latency)
    deadline = min(bounds[1], spec.last_trade)
    fill = trigger = None
    result = dict(
        evidence=evidence,
        settlement=spec.settlement,
        contract=spec.code,
        rule=exit_rule,
        status="Missing entry quote",
        stop=intent["stop"],
        target=intent.get("target"),
    )
    highest = lowest = 0.0
    stream = sorted(events, key=lambda q: stamp(q["received"]))
    for e in stream:
        t = stamp(e["received"])
        if not decision <= t < deadline:
            continue
        if (
            e.get("underlying") == intent["symbol"]
            and e.get("source")
            and not e.get("synthetic")
            and (0 <= (t - stamp(e["time"])).total_seconds() <= age and isfinite(e["price"]) and e["price"] > 0)
        ):
            breached = side * (e["price"] - intent["stop"]) <= 0
            reached = intent.get("target") and side * (e["price"] - intent["target"]) >= 0
            if fill is None and (breached or reached):
                return dict(result, status="Invalid before entry")
            if fill is not None and not trigger and ((breached and exit_rule != "Premium") or reached):
                trigger = t
                result["reason"] = "Structure" if breached else "Target"
            continue
        if not valid(e, spec.code, evidence, size, age) or stamp(e["time"]) < due:
            continue
        pad = (widen - 1) * (e["ask"] - e["bid"]) / 2 + slip
        bid = max(0, e["bid"] - pad)
        if fill is None:
            if (t - due).total_seconds() > age:
                break
            if entry_window_ms is not None and (t - decision).total_seconds() * 1000 >= entry_window_ms:
                return dict(result, status="Expired")
            if ceiling is not None and e["ask"] + pad > ceiling:
                return dict(result, status="Limit missed")
            fill = e["ask"] + pad
            result.update(
                status="Missing exit quote", entry=eastern(t), ask=e["ask"], entry_bid=e["bid"], paid=fill
            )
            end = t + timedelta(minutes=intent.get("hold", 15))
            continue
        if trigger is None:
            if exit_rule != "Structural" and premium_stop_hit(fill, e["bid"]):
                trigger = t
                result["reason"] = "30% premium"
            elif t >= end:
                trigger = end
                result["reason"] = "Time"
        highest = max(highest, bid - fill)
        lowest = min(lowest, bid - fill)
        if trigger is not None and stamp(e["time"]) >= trigger + timedelta(seconds=latency):
            return dict(
                result,
                status="Closed",
                exit=eastern(t),
                triggered=eastern(trigger),
                bid=e["bid"],
                exit_ask=e["ask"],
                sold=bid,
                mfe=highest,
                mae=lowest,
                pnl=round(size * ((bid - fill) * spec.multiplier - 2 * (fee + exchange)), 2),
            )
    return result


def compare(intent, candidates, events):
    """Keep the original pre-signal ranking. Stress every candidate independently."""
    for c in candidates:
        for slip, width in ((0.0, 1.0), (0.01, 1.5), (0.03, 2.0)):
            for rule in ("Baseline", "Structural", "Premium"):
                row = simulate(intent, c, events, slip=slip, widen=width, exit_rule=rule)
                yield {
                    **{
                        k: c.get(k)
                        for k in (
                            "rank",
                            "delta",
                            "gamma",
                            "theta",
                            "vega",
                            "expiry",
                            "strike",
                            "moneyness",
                            "dte",
                            "contract",
                            "expected_move",
                            "iv",
                            "volume",
                            "open_interest",
                        )
                    },
                    **row,
                    "slip": slip,
                    "width": width,
                }

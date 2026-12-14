"""Read-only intraday context. Never fetch, rank, record or place a trade here.

Signed indicators describe the latest completed minute. 0 means measured neutral
or non-directional context, None means unavailable. Keep correlated observations
in the same family. These scales have not been calibrated as probabilities.
"""
from datetime import timedelta
from types import SimpleNamespace

from desk_analytics import share_cvd
from gamma_guide import interpret
from iv_decision import iv_read
from market_session import rth_bounds
from profile_context import build, cash_minutes, listed_contract
from profile_structure import evaluate
from schwab_futures import SOURCE as SCHWAB_SAMPLES
from terminal_data import closed_flow_rows, completed_boundary, numeric, positive, source_stamp, time_or_none
from v3_provenance import display_only, display_plan, live_signal, simulated_context

MINUTE = timedelta(minutes=1)
FIVE = 5 * MINUTE


def _valid(ctx, item):
    return (not display_only(item) and not item.get("simulated")
            and all(item.get(k) in (None, ctx.ticker) for k in ("symbol", "ticker"))
            and item.get("date") in (None, str(ctx.session))
            and not item.get("delayed") and not item.get("stale") and item.get("realtime") is not False
            and (item.get("delay_minutes") is None or numeric(item["delay_minutes"]) == 0))


def _receipt(ctx, feed):
    if not feed or feed.error or not feed.snapshot or not all(_valid(ctx, item) for item in (feed.snapshot.meta, feed.obj)):
        return None
    received = time_or_none(feed.snapshot.received_at)
    return received if received and received <= ctx.now else None


def _flow_5m(ctx, read, start):
    feed = read.get("flow")
    expected = completed_boundary(ctx.now, ctx.session, FIVE)
    receipt = _receipt(ctx, feed)
    if (read.get("flow_state") != "Aligned" or read.get("price_stamp") != expected
            or not receipt or not expected or expected > receipt or ctx.expiry_waiting):
        return None, "Waiting for matching completed price and flow intervals"
    def scoped(row):
        return row.get("interval") in (None, "5m") and row.get("expiry") in (None, ctx.expiry)
    if not scoped(feed.snapshot.meta):
        return None, "Unexpected expiration or interval"
    # Avoid filling gaps with zeros or normalizing a solitary tiny flow to 100%.
    points = closed_flow_rows([r for r in feed.rows if _valid(ctx, r) and scoped(r)], ctx.session, receipt, "5m")
    times = {time_or_none(p["time"]): p for p in points}
    tail = []
    for i in range(1, 4):
        stamp = expected - i*FIVE
        if stamp < start or stamp not in times:
            break
        tail.append(times[stamp])
    if not tail:
        return None, "Waiting for a verified 5m bin starting at or after 10 AM ET"
    net = sum(numeric(p["net_premium_usd"]) for p in tail)
    legs = [numeric(p.get(k)) for p in tail for k in ("call_premium_usd","put_premium_usd")]
    if None in legs or not (gross := sum(map(abs, legs))):
        return None, f"Net ${net:+,.0f} · missing two-sided premium scale"
    return net/gross, f"{len(tail)*5}m net ${net:+,.0f} · {net/gross:+.0%} of absolute leg premiums"


def _flow_1m(ctx, plan, start, end):
    signal = plan.get("movement_v3") or {}
    h = (plan.get("flow_diagnostics") or {}).get("1m") or {}
    features = signal.get("features") or {}
    pressure = numeric(features.get("net_pressure"))
    received = time_or_none(h.get("received_at"))
    if (ctx.expiry_waiting or not live_signal(signal) or signal.get("symbol") != ctx.ticker or end-3*MINUTE < start
            or h.get("status") != "fresh" or h.get("available") != 3 or h.get("symbol") != ctx.ticker
            or not received or not end <= received <= ctx.now or pressure is None
            or signal.get("source") != ctx.price_provider or signal.get("session") not in (None, str(ctx.session))
            or time_or_none(signal.get("at")) != end or time_or_none(h.get("latest_close")) != end):
        return None, "Need three consecutive verified post-opening 1m premium bins"
    change = numeric(features.get("net_change"))
    note = f" · latest change ${change:+,.0f}" if change is not None else ""
    return pressure, f"3m signed net / absolute net {pressure:+.0%}{note}"


def _pressure(ctx, plan, rows, end):
    proxy = plan.get("cvd_proxy") or {}
    matching = (listed_contract(proxy.get("symbol")) if ctx.ticker == "SPX" else proxy.get("symbol") == ctx.ticker)
    if (matching and proxy.get("quality") == "footprint" and time_or_none(proxy.get("close")) == end
            and numeric(proxy.get("delta")) is not None and positive(proxy.get("volume"))
            and proxy.get("count") == 10):
        return proxy["delta"]/proxy["volume"], f"{proxy['symbol']} · 10m footprint delta {proxy['delta']:+,.0f}"
    if ctx.ticker == "SPX":
        proxy = plan.get("futures_cvd") or {}
        leg = (proxy.get("legs") or {}).get(proxy.get("primary")) or {}
        if (listed_contract(str(leg.get("contract")).lstrip("/"))
                and time_or_none(proxy.get("at")) == end == time_or_none(leg.get("time"))
                and proxy.get("source") == SCHWAB_SAMPLES and proxy.get("shadow") is True):
            value = numeric(proxy.get("composite"))
            name = "ES/MES" if value is not None else leg["contract"]
            value = numeric(leg.get("imbalance")) if value is None else value
            if value is not None:
                detail = f"{name} · Schwab estimated 1m imbalance {value:+.0%} · sampled trades"
                if leg.get("divergence"):
                    detail += f" · {leg['contract']} diverged from price over 3m"
                return value, detail
        return None, "Waiting for aligned ES/MES volume pressure"
    samples = share_cvd(rows, ctx.session)[-10:]
    volume = sum(positive(r.get("volume")) or 0 for r in rows[-10:])
    if (len(samples) < 10 or not volume or time_or_none(samples[0]["time"]) != end-9*MINUTE
            or time_or_none(samples[-1]["time"]) != end):
        return None, "Need ten contiguous minutes of share volume"
    delta = sum(s["delta"] for s in samples)
    note = f"10m estimated delta {delta:+,.0f} shares · signed by 1m candle direction"
    if abs(delta/volume) >= .2 and (rows[-1]["close"]-rows[-10]["open"])*delta < 0:
        note += " · diverged from price"
    return delta/volume, note


def _dealer(ctx, read, start, spot):
    feed = read.get("gamma_feed")
    model = interpret(ctx, feed, spot, paper=True)
    if model.get("issue"):
        return None, model["issue"]
    if time_or_none(feed.obj["time"]) < start:
        return None, "Opening model excluded"
    strike, sign = min(model["major"], key=lambda p: abs(p[0]-spot))
    flip = positive((feed.obj.get("levels") or {}).get("flip"))
    detail = f"{model['regime']} GEX · nearest {'+' if sign > 0 else '−'}GEX {strike:,.2f}"
    if flip:
        detail += f" · flip {flip:,.2f}"
    return 0, detail + " · no directional vote"


def _volatility(ctx, read, plan, start, spot):
    atm, at = positive(plan.get("atm_iv")), time_or_none(plan.get("iv_at"))
    if (plan.get("iv_source") == "Webull ATM estimate" and atm and at and ctx.expiry
            and timedelta(0) <= ctx.now-at <= timedelta(seconds=90)):
        return 0, f"Webull ATM IV {atm:.1%} · no directional vote"
    feed = read.get("vol")
    receipt = _receipt(ctx, feed)
    at = time_or_none(feed.obj.get("time") or feed.obj.get("updated_at")) if receipt else None
    if (not at or not start <= at <= receipt or ctx.now-at > timedelta(minutes=7)
            or source_stamp("volatility", feed, ctx.ticker) != ctx.session):
        return None, "Waiting for a fresh, time-stamped IV surface"
    report = iv_read(feed.obj, ctx.expiry, ctx.now, spot, {}, usable=True)
    if not report["atm"]:
        return None, "ATM IV unavailable for this expiration"
    skew = report["skew_points"]
    return 0, (f"Tradytics ATM IV {report['atm']:.1%}"
               + (f" · 25Δ put minus call {skew:+.1f} vol pts" if skew is not None else "")
               + " · no directional vote")


def _structure(ctx, read, rows, observation):
    # Restrict the profile builder to supplied feeds. No journal, footprint or
    # futures store is reachable from the stripped context.
    local = SimpleNamespace(ticker=ctx.ticker, session=ctx.session, now=ctx.now,
                            paused=False, price_provider=ctx.price_provider)
    if (observation and observation.get("symbol") == ctx.ticker
            and observation.get("source") == ctx.price_provider and not display_only(observation)
            and time_or_none(observation.get("through")) == ctx.now.replace(second=0, microsecond=0)
            and time_or_none(observation.get("at")) == ctx.now):
        data = study = observation
    else:
        data = build(local, read, validated_rows=rows)
        study = evaluate(rows, str(ctx.session), ctx.now, data["prior"], data["developing"])
    profile = data.get("developing")
    trend = {"Up": 1, "Down": -1, "Mixed": 0}
    a, b = study["trend"], study["structure_3m"]
    if study["regime"] == "Warming up":
        structure = None, study["reason"]
    else:
        structure = (trend[a]+trend[b])/2, f"{study['regime']} · 5m trend {a} · 3m structure {b}"
    if not profile or len(rows) < 2:
        return structure, (None, data["coverage"] if not data["available"] else "Waiting for frozen value area")
    lo, hi = profile["val"], profile["vah"]
    last = [r["close"] for r in rows[-2:]]
    direction = 1 if min(last) > hi else -1 if max(last) < lo else 0
    migration = numeric(data.get("migration"))
    method = profile.get("method") or "estimated"
    note = f"{data['instrument']} · {method} · VAL {lo:.2f} · POC {profile['poc']:.2f} · VAH {hi:.2f}"
    if migration is not None:
        note += f" · 5m POC shift {migration:+.2f}"
    return structure, (direction, note)


def evidence(ctx, read, decision, profile_shadow=None):
    """Provide signed, same-session supplementary evidence for the cash meter."""
    out = []
    def add(name, family, result):
        value, detail = result
        v = numeric(value)
        out.append(dict(name=name, family=family, value=max(-1., min(1., v)) if v is not None else None,
                        detail=detail))

    def optional(callback, *args):
        try:
            return callback(*args)
        except (AttributeError, TypeError, KeyError, ValueError, IndexError, ArithmeticError):
            return None, "Unverified snapshot"

    opened, closed = rth_bounds(ctx.session)
    start = opened + 30*MINUTE
    end = ctx.now.replace(second=0, microsecond=0)
    issue = None
    if ctx.paused or not opened <= ctx.now < closed:
        issue = "Paused or outside regular hours"
    elif simulated_context(ctx, read) or display_plan(decision):
        issue = "Live context unavailable for simulated data"
    elif not read.get("bars_ready") or (ctx.price_provider == "Tradytics" and ctx.now < start):
        issue = "Waiting for verified cash bars"
    rows = [] if issue else cash_minutes(ctx, read)
    if not rows or time_or_none(rows[-1]["time_utc"]) != end-MINUTE:
        issue = issue or "Waiting for synchronized cash bars"
    if issue:
        for name, family in (("CVD", "pressure"), ("Premium", "flow"), ("Gamma", "dealer"),
                             ("Structure", "structure"), ("IV", "volatility")):
            add(name, family, (None, issue))
        return out

    plan = decision or {}
    if (plan.get("symbol") != ctx.ticker or plan.get("session") != str(ctx.session)
            or plan.get("detected") and time_or_none(plan["detected"]) != ctx.now
            or plan.get("source") != ctx.price_provider or plan.get("expiry") != ctx.expiry):
        plan = {}
    spot = rows[-1]["close"]
    add("CVD", "pressure", optional(_pressure, ctx, plan, rows, end))
    try:
        structure, profile = _structure(ctx, read, rows, profile_shadow)
    except (TypeError, ValueError, AttributeError, ArithmeticError, IndexError, KeyError):
        structure = profile = (None, "Structure snapshot unavailable")
    add("Market structure", "structure", structure)
    add("Two closes outside value", "structure", profile)
    excluded = (None, "Tradytics excluded during first 30 minutes")
    for name, family, callback, args in (
        ("Tradytics 1m", "flow", _flow_1m, (ctx, plan, start, end)),
        ("Tradytics 5m", "flow", _flow_5m, (ctx, read, start)),
        ("Gamma ladder", "dealer", _dealer, (ctx, read, start, spot)),
    ):
        add(name, family, excluded if ctx.now < start else optional(callback, *args))
    add("Implied volatility", "volatility", optional(_volatility, ctx, read, plan, start, spot))
    return out

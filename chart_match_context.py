"""Optional as-of context for Chart Matches. No broker, model or execution calls.

A paper scan belongs to the latest completed minute. It may arrive seconds
after that close, but never at or after the next close. Keep missing factors
absent: a measured zero is a real, distinct observation.
"""
from datetime import timedelta
import json
import re
from types import SimpleNamespace

from gamma_guide import interpret
from kli_review import valid_bar
from market_session import ET, rth_bounds
from market_warnings import BUDGET, SYMBOLS, VERSION
from profile_context import build, cash_minutes, listed_contract
from terminal_data import expiration_date, numeric, positive, time_or_none
from v3_provenance import display_only, display_plan, simulated_context
from warning_context import _flow_1m, _flow_5m, _pressure

M = timedelta(minutes=1)
GAMMA = {"Positive": 1, "Neutral": 0, "Negative": -1}
INVALID = (TypeError, ValueError, AttributeError, KeyError, IndexError, ArithmeticError)


def _side(price, lo, hi):
    return int(price > hi) - int(price < lo)


def _vwap(rows, opened, end):
    """Only broker-provided one-minute VWAP with a complete session prefix."""
    total = amount = 0.
    n = (end-opened)//M
    if n <= 0 or len(rows) < n:
        return None
    for i, row in enumerate(rows[-n:]):
        volume, price = numeric(row.get("volume")), positive(row.get("vwap"))
        if (volume is None or volume < 0 or (volume and (not price or not row["low"] <= price <= row["high"]))
                or time_or_none(row.get("time_utc")) != opened+i*M):
            return None
        if volume:
            total += volume
            amount += price*volume
    if total and (level := positive(amount/total)):
        return _side(rows[-1]["close"], level, level)


def _profile(symbol, data, end, price):
    p = data.get("developing") or {}
    instrument = data.get("instrument")
    lo, mid, hi = (positive(p.get(k)) for k in ("val", "poc", "vah"))
    if (not data.get("available") or not price or display_only(data) or display_only(p)
            or not lo or not mid or not hi or not lo <= mid <= hi
            or time_or_none(data.get("through")) != end or time_or_none(p.get("through")) != end-2*M
            or not positive(p.get("volume"))):
        return None
    if symbol == "SPX":
        if (not listed_contract(instrument) or time_or_none(data.get("basis_at")) != end-2*M
                or numeric(data.get("basis")) is None or (numeric(p.get("minutes")) or 0) < 8):
            return None
    elif instrument != symbol:
        return None
    return _side(price, lo, hi)


def extras(ctx, rows, observation, end):
    """Compact worker fields for future matches, reusing validated inputs."""
    out = {}
    if ctx.ticker != "SPX":
        out["vwap"] = _vwap(rows, rth_bounds(ctx.session)[0], end)
    if (observation and observation.get("symbol") == ctx.ticker
            and observation.get("source") == ctx.price_provider
            and time_or_none(observation.get("at")) == ctx.now):
        out["profile"] = _profile(ctx.ticker, observation, end, rows[-1]["close"])
    return {key: value for key, value in out.items() if value is not None}


def _scope(value, day=None):
    if value == "All DTE":
        return value
    match = re.fullmatch(r"(\d{1,5}) DTE(?: · (\d{4}-\d{2}-\d{2}))?", str(value))
    if match and (day is None or match[2] in (None, expiration_date(day, int(match[1])))):
        return match[1]


def _values(w, dealer, guide, shadow, symbol, scope, opened, closed, at, cutoff):
    end = time_or_none(w.get("through"))
    seen = time_or_none(w.get("observed"))
    if (not end or end.second or end.microsecond or not seen or not at
            or not opened < end <= at <= seen < min(closed, end+M) or seen > cutoff
            or w.get("version") != VERSION or w.get("symbol") != symbol or display_only(w) or w.get("simulated")
            or w.get("source") not in ("Webull", "Schwab") or not positive(w.get("price"))):
        return None
    start = opened + 30*M
    out = {}
    points = w.get("points") or {}
    # Reverse only the fixed family caps. No score, outcome or direction prediction.
    def pressure(key):
        x = numeric(points.get(key))
        return x / BUDGET[key] if x is not None and abs(x) <= BUDGET[key] else None
    out["cvd"] = pressure("pressure")
    dte = _scope(w.get("scope"), opened.date())
    if dte is not None and (scope is None or _scope(scope) == dte):
        if end >= start+3*M:
            out["flow"] = pressure("flow")
        model, received = time_or_none(dealer.get("model_at")), time_or_none(dealer.get("received_at"))
        if (model and received and start <= model <= received <= at and at-model <= 7*M
                and dealer.get("state") == "Verified" and not display_only(dealer)
                and guide.get("scope") == w["scope"]
                and not guide.get("issue") and not display_only(guide)
                and guide.get("at") == model.astimezone(ET).strftime("%H:%M:%S")):
            out["gamma"] = GAMMA.get(guide.get("regime"))
    match = w.get("match") or {}
    for key in ("profile", "vwap"):
        if key == "vwap" and symbol == "SPX":
            continue
        if numeric(match.get(key)) in (-1, 0, 1):
            out[key] = numeric(match[key])
    if "profile" not in out and shadow:
        # Prior releases kept the frozen profile on scan events only.
        decided = time_or_none(shadow.get("decided_at"))
        if (decided and at <= decided <= seen and time_or_none(shadow.get("at")) == at
                and shadow.get("symbol") == symbol and shadow.get("source") == w["source"]):
            out["profile"] = _profile(symbol, shadow, end, positive(w["price"]))
    return (end-opened)//M, {k:v for k,v in out.items() if v is not None}


def _select(journal, where, args, *, legacy=False, source="qd25_observation"):
    """One indexed query. Never transfer option books, signals or the full payload."""
    fields = ("market_warning", "dealer", "gamma_review.regime", "gamma_review.scope",
              "gamma_review.at", "gamma_review.issue", "profile_shadow.symbol",
              "profile_shadow.at", "profile_shadow.decided_at", "profile_shadow.source",
              "profile_shadow.through", "profile_shadow.instrument", "profile_shadow.basis",
              "profile_shadow.basis_at", "profile_shadow.available", "profile_shadow.developing")
    flags = ("preview", "demo", "sandbox", "synthetic", "simulated")
    if legacy:
        fields = ("scope", "received", "ohlcv", "signal.at", "signal.processed", "signal.price",
                  "signal.source", "signal.session", "signal.symbol", "signal.version",
                  "signal.quality", "signal.freshness", "signal.features.gex",
                  "context.gex", "signal.features.net_pressure")
        flags += tuple("signal."+f for f in flags)
    if journal.dsn:
        # OFFSET prevents the planner from expanding one JSON parse per field.
        source += " CROSS JOIN LATERAL (SELECT payload::jsonb AS j OFFSET 0) parsed"
        keys = [f"j#>>'{{{k.replace('.',',')}}}'" for k in fields]
        predicate = "j->>'phase'='evaluated' AND j->>'source'=j#>>'{market_warning,source}'"
        if legacy:
            predicate = "j#>'{signal,preview}'='false'::jsonb"
        predicate += "".join(f" AND COALESCE(j#>>'{{{k.replace('.',',')}}}','false')='false'" for k in flags)
    else:
        keys = [f"json_extract(payload,'$.{k}')" for k in fields]
        predicate = """json_extract(payload,'$.phase')='evaluated' AND
                       json_extract(payload,'$.source')=json_extract(payload,'$.market_warning.source')"""
        if legacy:
            predicate = "json_type(payload,'$.signal.preview')='false'"
        predicate += "".join(f" AND COALESCE(json_extract(payload,'$.{key}'),0)=0" for key in flags)
    sql = f"""SELECT scope,origin,{','.join(keys)} FROM {source} WHERE {where}
              AND {predicate} ORDER BY scope, origin, id LIMIT ?"""
    with journal.connection() as db:
        return db.execute(journal.sql(sql), args).fetchall()


def _decode(row, symbol, scope, bounds, cutoff):
    _, origin, warning, dealer, regime, expiry, clock, issue, *parts = row
    guide = dict(regime=regime, scope=expiry, at=clock, issue=issue)
    shadow = {}
    if parts[-1]:
        shadow = dict(zip(("symbol","at","decided_at","source","through","instrument","basis","basis_at"), parts))
        shadow.update(available=parts[-2] in (1,"true"), developing=json.loads(parts[-1]))
    return _values(json.loads(warning), json.loads(dealer) if dealer else {}, guide, shadow,
                   symbol, scope, *bounds, time_or_none(origin), cutoff)


def _legacy(row, symbol, bounds, cutoff):
    """Before pressure.1, V3 stored the same validated total GEX and 1m net_pressure."""
    (day, origin, expiry, received, bar, end, processed, price, source, session, ticker,
     version, quality, stamps, gex, plan_gex, flow) = row
    opened, closed = bounds
    end, at, receipt = map(time_or_none, (end, origin, received))
    if (session != day or ticker != symbol or source not in ("Webull", "Schwab")
            or expiry != "0 DTE · "+day or version != "3.0-shadow.3"
            or not end or end.second or end.microsecond or not at or not receipt
            or not opened+30*M <= end <= receipt <= at < min(closed, end+M)
            or at > cutoff or time_or_none(processed) != at):
        return None
    bar, quality, stamps = map(json.loads, (bar, quality, stamps))
    if (not valid_bar(bar) or display_only(bar) or bar["close"] != positive(price)
            or quality.get("price") != "observed completed 1m" or time_or_none(stamps.get("price")) != end):
        return None
    out = {}
    model = time_or_none(stamps.get("gamma"))
    gex, flow = numeric(gex), numeric(flow)
    if (model and opened+30*M <= model <= at and at-model <= 7*M and quality.get("gamma") == "modeled"
            and gex is not None and gex == numeric(plan_gex)):
        out["gamma"] = _side(gex, 0, 0)
    if (end >= opened+33*M and quality.get("netflow") == "observed"
            and time_or_none(stamps.get("netflow")) == end and flow is not None and abs(flow) <= 1):
        out["flow"] = flow
    return (end-opened)//M, out


def _scans(journal, symbol, days, ranges, *, legacy=False):
    kind = "v3_scan" if legacy else "paper_scan_event"
    limit = 480 * len(days)
    if ranges is None:
        slots = ",".join("?" for _ in days)
        return _select(journal, f"symbol=? AND kind=? AND scope IN ({slots})",
                       (symbol, kind, *days, limit), legacy=legacy)
    # One qd25_search index range per day. The subquery barrier keeps costly
    # JSON parsing outside the individual range scans on both databases.
    branch = """SELECT id,scope,origin,payload FROM qd25_observation
                WHERE symbol=? AND kind=? AND scope=? AND origin>=? AND origin<?"""
    query = " UNION ALL ".join(branch for _ in days)
    barrier = " OFFSET 0" if journal.dsn else " LIMIT -1 OFFSET 0"
    params = [v for day in days for v in (symbol, kind, day, *ranges[day])]
    return _select(journal, "1=1", (*params, limit), legacy=legacy, source=f"({query}{barrier}) scans")


def saved(journal, symbol, days, cutoff, scope=None, *, window=None):
    """One intact scan per completed minute in [first, stop) counted from the open."""
    cutoff = time_or_none(cutoff)
    if not journal or symbol not in SYMBOLS or not cutoff:
        return {}
    valid = {}
    ranges = {} if window is not None else None
    if window is not None:
        first, stop = window
        first, stop = max(1, first), min(391, stop)
        if first >= stop:
            return {}
    for day in sorted(set(days), reverse=True)[:16]:
        bounds = rth_bounds(day)
        if bounds and bounds[0] < cutoff:
            if ranges is not None:
                start = bounds[0]+first*M
                end = min(bounds[1], bounds[0]+stop*M)
                if start >= end or start > cutoff:
                    continue
                ranges[day] = tuple(t.isoformat(timespec="microseconds") for t in (start, end))
            valid[day] = bounds
    if not valid:
        return {}
    rows = _scans(journal, symbol, valid, ranges)
    out = {}
    for row in rows:
        try:
            item = _decode(row, symbol, scope, valid[row[0]], cutoff)
            if item and item[1]:
                out.setdefault(row[0], {}).setdefault(*item)
        except INVALID:
            continue
    # Never mix scan generations within a day or let legacy access affect newer scans.
    missing = [day for day in valid if day not in out]
    if missing and _scope(scope) == "0":
        try:
            rows = _scans(journal, symbol, missing, ranges, legacy=True)
        except Exception:
            return out
        for row in rows:
            try:
                item = _legacy(row, symbol, valid[row[0]], cutoff)
                if item and item[1]:
                    out.setdefault(row[0], {}).setdefault(*item)
            except INVALID:
                continue
    return out


def live(ctx, read, decision):
    """Compare the latest completed cash minute. Supply SPX futures via decision."""
    symbol = ctx.ticker
    if (symbol not in SYMBOLS or ctx.paused or simulated_context(ctx, read) or display_plan(decision)
            or not read.get("bars_ready") or ctx.price_provider not in ("Schwab", "Webull")):
        return {}
    bounds = rth_bounds(ctx.session)
    if not bounds or not bounds[0] < ctx.now < bounds[1]:
        return {}
    rows = cash_minutes(ctx, read)
    end = ctx.now.replace(second=0, microsecond=0)
    if not rows or time_or_none(rows[-1]["time_utc"]) != end-M:
        return {}
    plan = decision or {}
    if (plan.get("symbol", symbol) != symbol or plan.get("source",ctx.price_provider) != ctx.price_provider
            or plan.get("session",str(ctx.session)) != str(ctx.session)
            or plan.get("expiry",ctx.expiry) != ctx.expiry
            or (plan.get("detected") and time_or_none(plan["detected"]) != ctx.now)):
        plan = {}
    out = {}
    def optional(fn):
        try:
            return numeric(fn())
        except INVALID:
            return None
    cvd = optional(lambda: _pressure(ctx, plan, rows, end)[0])
    if cvd is not None and abs(cvd) <= 1:
        out["cvd"] = cvd
    start = bounds[0]+30*M
    if ctx.now >= start:
        flow = [optional(lambda: _flow_1m(ctx, plan, start, end)[0]),
                optional(lambda: _flow_5m(ctx, read, start)[0])]
        used = [x for x in flow if x is not None and abs(x) <= 1]
        if used:
            out["flow"] = sum(used)/len(used)
        def gamma():
            feed = read.get("gamma_feed")
            guide = interpret(ctx, feed, rows[-1]["close"], paper=True)
            if not guide.get("issue") and time_or_none(feed.obj["time"]) >= start:
                return GAMMA.get(guide.get("regime"))
        out["gamma"] = optional(gamma)
    local = SimpleNamespace(ticker=symbol, now=ctx.now, session=ctx.session,
                            paused=False, price_provider=ctx.price_provider)
    out["profile"] = optional(lambda: _profile(symbol, build(local, read, validated_rows=rows),
                                                  end, rows[-1]["close"]))
    if symbol != "SPX":
        out["vwap"] = optional(lambda: _vwap(rows, bounds[0], end))
    out = {k:v for k,v in out.items() if v is not None}
    # SPX futures are often available only in the standalone paper process.
    if (symbol == "SPX" and getattr(ctx, "journal", None) and
            ("cvd" not in out or "profile" not in out)):
        try:
            health = _select(ctx.journal, "id=? AND symbol=? AND kind='paper_scan_health' AND scope='latest'",
                             ("paper_scan_health:SPX", symbol, 1))
            if health:
                item = _decode(health[0], symbol, ctx.scope, bounds, ctx.now)
                if item and item[0] == (end-bounds[0])//M:
                    for key, value in item[1].items():
                        out.setdefault(key, value)
        except Exception:
            pass  # Advisory evidence is optional during worker handoffs and DB outages.
    return out

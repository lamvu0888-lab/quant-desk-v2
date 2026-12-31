"""Research-only warning projection shared by the dashboard and standalone scan."""
from datetime import timedelta
from statistics import mean

from market_session import ET, rth_bounds
from profile_context import cash_minutes
from terminal_data import numeric, time_or_none
from v3_provenance import display_plan, simulated_context
from warning_context import evidence
from warning_engine import evaluate

SYMBOLS = ("SPX", "SPY", "QQQ")
BUDGET = {"pressure": 6, "flow": 5, "structure": 5}
VERSION = "pressure.1"


def level(score):
    if score is None:
        return "Waiting"
    for minimum, name in ((85, "Critical"), (70, "Warning"), (55, "Developing"), (40, "Watch")):
        if score >= minimum:
            return name
    return "Normal"


def blend(base, rows):
    """Cap each family's impact. Missing feeds never increase another family's weight."""
    points = {}
    for family, weight in BUDGET.items():
        values = [numeric(r["value"]) for r in rows if r["family"] == family]
        used = [v for v in values if v is not None and -1 <= v <= 1]
        if used:
            points[family] = round(weight*mean(used), 2)
    adjustment = sum(points.values())
    result = dict(base, points=points)
    for side, sign in (("crash", -1), ("rally", 1)):
        result["base_"+side] = base[side]
        result[side] = max(0, min(100, round(base[side]+sign*adjustment))) if base["available"] else None
    return result


def snapshot(ctx, read, decision, profile=None):
    opened, closed = rth_bounds(ctx.session)
    historical = ctx.now >= closed
    mode = "Paused" if ctx.paused else "Preview" if ctx.preview else "Historical" if historical else "Live"
    rows = []
    context = []
    if not ctx.paused:
        if ctx.preview:
            from workspace_data import _candles
            rows, _ = _candles(ctx, read, opened, closed)
        elif ((historical or read.get("bars_ready")) and not simulated_context(ctx, read)
              and not display_plan(decision) and ctx.price_provider in ("Schwab", "Webull")):
            rows = cash_minutes(ctx, read)
    base = evaluate(rows, ctx.session, ctx.now)
    if base["available"] and mode == "Live":
        try:
            context = evidence(ctx, read, decision, profile)
        except (TypeError, ValueError, KeyError, AttributeError, ArithmeticError, IndexError):
            context = []
    result = blend(base, context)
    stamp = time_or_none(result["through"])
    result.update(context=context, mode=mode, version=VERSION, session=str(ctx.session),
                  time=stamp.astimezone(ET).strftime("%H:%M") if stamp else None)
    if ctx.paused:
        result["reason"] = "Feed requests paused"
    elif not base["available"] and not rows and ctx.now >= opened + timedelta(minutes=15):
        result["reason"] = "Waiting for a verified session through the latest completed minute"
    return result, rows


def record(ctx, read, decision, profile, clock):
    """Attach compact observations to existing paper scans only. Never backdate decisions."""
    if ctx.preview or ctx.paused or ctx.ticker not in SYMBOLS:
        return None
    signal, rows = snapshot(ctx, read, decision, profile)
    if not signal["available"] or signal["mode"] != "Live":
        return None
    try:
        from chart_match_context import extras
        match = extras(ctx, rows, profile, time_or_none(signal["through"]))
    except Exception:
        match = {}  # Optional diagnostics cannot suppress the existing warning.
    now = clock()
    if not ctx.now <= now < time_or_none(signal["through"]) + timedelta(minutes=1):
        return None
    return dict(observed=now.isoformat(), symbol=ctx.ticker, source=ctx.price_provider, scope=ctx.scope,
                match=match, **{key: signal[key] for key in ("version", "through", "price", "base_crash", "base_rally",
                                                "crash", "rally", "points", "pattern", "expansion", "reversal")})


def project(ctx, read, decision):
    """Dashboard only. Keep the daily estimate independent of the current intraday score."""
    from warning_daily import outlook
    try:
        signal, rows = snapshot(ctx, read, decision)
    except Exception:
        signal, rows = dict(available=False, mode="Unavailable", reason="Intraday study unavailable",
                            crash=None, rally=None, time=None, session=str(ctx.session)), []
    if (not signal["available"] and signal["mode"] == "Historical" and ctx.ticker in SYMBOLS
            and getattr(ctx, "journal", None)):
        # Never reuse historical bars in the worker, a live session or a paused page.
        from warning_history import archive
        try:
            session = str(ctx.session)
            if hasattr(ctx, "overview_prices") and getattr(ctx.journal, "dsn", None):
                from overview_reads import historical_warning
                saved = historical_warning(ctx.journal, ctx.ticker, session, ctx.now)
            else:
                saved = archive(ctx.journal, ctx.ticker, ctx.now, session=session)
            if session in saved:
                source, bars = saved[session]
                prior = evaluate(bars, session, ctx.now)
                if prior["available"]:
                    rows = bars
                    signal = blend(prior, [])
                    signal.update(context=[], mode=f"Historical · {source} archive", session=session,
                                  version=VERSION, time=time_or_none(prior["through"]).astimezone(ET).strftime("%H:%M"))
        except Exception:
            pass
    try:
        daily = outlook(ctx)
    except Exception:
        daily = dict(available=False, reason="Daily history unavailable", horizon="Unavailable")
    # Dashboard only. The paper snapshot and recorder retain their original contract.
    try:
        from warning_structure import describe
        signal["structure"] = describe(signal, rows, daily, ctx.now)
    except (TypeError, ValueError, KeyError, IndexError, ArithmeticError, AttributeError):
        signal["structure"] = None
    return signal, rows, daily


def strip(ctx, read, decision):
    signal, _, daily = project(ctx, read, decision)
    return dict(mode=signal["mode"], at=signal["time"], session=signal["session"],
                structure=signal.get("structure"), backdrop=daily.get("backdrop"), levels=daily.get("levels"),
                reason=signal["reason"], horizon=daily["horizon"], asof=daily.get("asof"),
                **{side: dict(score=signal[side], level=level(signal[side]),
                              window=daily.get(side, {}).get("window", "No estimate"))
                   for side in ("crash", "rally")})

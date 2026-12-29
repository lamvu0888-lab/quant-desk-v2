"""Diagnostic observations only. No paper intents, queues or delivery actions."""
from datetime import datetime, timedelta
from hashlib import sha256
import os

from orb_shadow import PROXY, SYMBOLS, evaluate, number

MIN = timedelta(minutes=1)
KIND = "orb_shadow_v1"


def gamma_at(journal, symbol, day, end):
    from v3_provenance import live_record
    for r in journal.records(symbol, "v3_scan", scope=day, limit=8):
        try:
            s = r["payload"]["signal"]
            at = datetime.fromisoformat(s["freshness"]["gamma"])
            received = datetime.fromisoformat(r["origin"])
            value = s["features"]["gex"]
            if (live_record(r) and s["symbol"] == symbol and s["session"] == day
                    and s["preview"] is False and number(value)
                    and datetime.fromisoformat(s["at"]) <= received
                    and end - timedelta(seconds=90) <= at <= received <= end):
                return value
        except (TypeError, KeyError, ValueError):
            continue


def observe(journal, symbol, day, opened, now, rows, contract=None, allowed=lambda: True):
    end = now.replace(second=0, microsecond=0)
    n = (end-opened)//MIN
    if not 6 <= n <= 75 or not allowed():
        return
    bars = []
    for i in range(n):
        b = rows.get(opened + i*MIN)
        if not b:
            return
        bars.append([i, *(b.get(k) for k in ("open","high","low","close","volume","delta"))])
    signals, coverage = evaluate(symbol, bars)
    if not signals:
        return
    proxy = PROXY.get(symbol, symbol)
    gamma = None
    if "orb15" in signals:
        try:
            gamma = gamma_at(journal, proxy, day, end)
        except Exception as exc:
            print("ORB gamma unavailable", type(exc).__name__)
        signals, coverage = evaluate(symbol, bars, gamma)
    ident = sha256(f"{KIND}|{symbol}|{day}|{n}".encode()).hexdigest()
    if allowed():
        journal.insert(ident, symbol, KIND, day, now, dict(
            shadow_only=True, real_trading=False, minute=n, close_at=end.isoformat(),
            close=bars[-1][4], contract=contract, signals=signals, coverage=coverage,
            gamma_checked="orb15" in signals, gamma_symbol=proxy, gamma=gamma))


def cash(journal, ctx, read, allowed):
    if os.getenv("QD_ORB_SHADOW") != "1" or ctx.ticker not in SYMBOLS[:3]:
        return
    from market_session import rth_bounds
    from kli_levels import _minutes
    from v3_provenance import simulated_context
    bounds = rth_bounds(ctx.session)
    if (not bounds or ctx.paused or not read.get("bars_usable") or simulated_context(ctx, read)
            or not bounds[0]+6*MIN <= ctx.now < bounds[0]+76*MIN):
        return
    snap = getattr(read.get("bars"), "snapshot", None)
    if snap and snap.received_at <= ctx.now:
        observe(journal, ctx.ticker, str(ctx.session), bounds[0], ctx.now,
                _minutes(read["candles"], ctx.ticker, ctx.now), allowed=allowed)


def futures(journal, root, day, opened, now, state):
    if (os.getenv("QD_ORB_SHADOW") != "1" or not opened or root not in PROXY
            or not opened+6*MIN <= now < opened+76*MIN or not state.get("contract")):
        return
    rows = {}
    for b in reversed(state["bars"]):
        t = datetime.fromisoformat(b["time"]) - MIN
        if t < opened:
            break
        if t in rows:
            return
        rows[t] = b
    observe(journal, root, day, opened, now, rows, state["contract"])

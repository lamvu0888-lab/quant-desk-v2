"""Walk forward over a local, single-instrument CSV. No quotes or execution.

python -m research.profile_replay SPY.csv --symbol SPY
python -m research.profile_replay SPX.csv --symbol SPX --futures ESZ26.csv --contract ESZ26

Use time_utc (or timestamp) for timezone-aware 1m starts, open/high/low/close,
volume, optional symbol and received_at. Without a receipt column we assume
availability exactly at minute close. Profiles estimate volume from bars.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from market_session import ET, calendar, rth_bounds
from profile_context import build_from_bars, listed_contract
from profile_structure import evaluate
from terminal_data import numeric, time_or_none

MINUTE = timedelta(minutes=1)


def _load(path, symbol):
    sessions = defaultdict(dict)
    bounds = lru_cache(None)(rth_bounds)
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle)
        assumed = "received_at" not in (rows.fieldnames or ())
        for row in rows:
            start = time_or_none(row.get("time_utc", row.get("timestamp")))
            if not start or start.second or start.microsecond:
                raise ValueError(f"Expected aware minute start at {path} line {rows.line_num}")
            day = start.astimezone(ET).date().isoformat()
            window = bounds(day)
            if not window or not window[0] <= start < window[1]:
                continue
            if start in sessions[day]:
                raise ValueError(f"Duplicate {symbol} bar at {start}")
            if row.get("symbol", symbol) != symbol or row.get("contract", symbol) != symbol:
                raise ValueError(f"Expected only {symbol} at {start}")
            receipt = start + MINUTE if assumed else time_or_none(row.get("received_at"))
            if not receipt or receipt < start + MINUTE:
                raise ValueError(f"Missing or premature receipt at {start}")
            o, h, l, c, v = (numeric(row.get(k)) for k in ("open", "high", "low", "close", "volume"))
            if None in (o, h, l, c) or not 0 < l <= min(o, c) <= max(o, c) <= h:
                raise ValueError(f"Invalid OHLC at {start}")
            if symbol != "SPX" and (v is None or v < 0):
                raise ValueError(f"Invalid volume at {start}")
            sessions[day][start] = dict(symbol=symbol, time_utc=start, received_at=receipt,
                                        open=o, high=h, low=l, close=c, volume=v)
    if not sessions:
        raise ValueError(f"No regular-session bars in {path}")
    return sessions, assumed


def _path(bars, asof, close, signal, horizon):
    """Only post-decision cash movement can resolve a barrier."""
    first = asof.replace(second=0, microsecond=0)
    side = signal["side"]
    for step in range(horizon):
        t = first + step * MINUTE
        if t >= close:
            return "session_end"
        if t not in bars:
            return "gap" if t < max(bars) else "incomplete"
        high, low = bars[t]["high"], bars[t]["low"]
        target = high >= signal["tp1"] if side > 0 else low <= signal["tp1"]
        stop = low <= signal["stop"] if side > 0 else high >= signal["stop"]
        if target or stop:
            if t < asof or (target and stop):
                return "ambiguous"
            return "tp1_first" if target else "stop_first"
    return "session_end" if first + horizon * MINUTE == close else "horizon"


def replay(path, symbol, *, futures=None, contract=None, horizon=15):
    if symbol not in {"SPY", "QQQ", "SPX"} or not 1 <= horizon <= 390:
        raise ValueError("Expected SPY, QQQ or SPX and a horizon of 1–390 minutes")
    if symbol == "SPX":
        if not futures or not contract or not listed_contract(contract):
            raise ValueError("SPX requires --futures and a listed ES/MES --contract")
    elif futures or contract:
        raise ValueError("SPY and QQQ require their own volume")
    cash, assumed = _load(path, symbol)
    proxy, proxy_assumed = _load(futures, contract) if futures else ({}, None)
    counts, reasons, windows = Counter(), Counter(), []
    coverage = {}
    for day, bars in sorted(cash.items()):
        opened, closed = rth_bounds(day)
        previous = calendar().previous_session(day).date().isoformat()
        coverage[day] = dict(observed=len(bars), expected=(closed-opened)//MINUTE)
        prices = [*cash.get(previous, {}).values(), *bars.values()]
        paired = proxy.get(day, {})
        volumes = [*proxy.get(previous, {}).values(), *paired.values()]
        next_free = opened
        for start, row in sorted(bars.items()):
            end = start + MINUTE
            if end >= closed:
                continue
            if futures and start not in paired:
                counts["unpaired"] += 1
                continue
            now = max(row["received_at"], paired[start]["received_at"]) if futures else row["received_at"]
            if now >= end + MINUTE:
                counts["late"] += 1
                continue
            # Receipts are validated to be no earlier than each minute close.
            known = [r for r in prices if r["received_at"] <= now]
            known_proxy = [r for r in volumes if r["received_at"] <= now] if futures else None
            ctx = build_from_bars(known, day, now, symbol, futures_bars=known_proxy, contract=contract)
            result = evaluate(known, day, now, prior=ctx.get("prior"), developing=ctx.get("developing"))
            counts["evaluated"] += 1
            signals = result["signals"]
            if not signals:
                reasons[result["reason"]] += 1
                continue
            # Reserve the full fixed window even on a quick target or stop.
            if end < next_free:
                counts["overlap"] += len(signals)
                continue
            counts["overlap"] += len(signals) - 1
            next_free = end + horizon * MINUTE
            reference = {key: ctx.get(key) for key in ("instrument", "basis", "basis_at", "migration")}
            windows.append((day, now, closed, result["regime"], dict(signals[0], **reference)))

    # Separate scoring pass. Future candles cannot change opportunity selection.
    groups = {k: defaultdict(Counter) for k in ("setup", "regime", "hour_et")}
    events = []
    for day, now, closed, regime, signal in windows:
        outcome = _path(cash[day], now, closed, signal, horizon)
        at = now.astimezone(ET)
        event = dict(signal, at_et=at.isoformat(), hour_et=at.strftime("%H:00"), regime=regime, outcome=outcome)
        for key, group in groups.items():
            group[event[key]][outcome] += 1
        events.append(event)
    return dict(symbol=symbol, contract=contract, coverage=coverage, counts=counts, no_signal=reasons,
                assumed_close_receipt=dict(cash=assumed, futures=proxy_assumed), horizon_minutes=horizon,
                scope="Cash paths only. Bar-estimated profile. No options fills or P&L.",
                selection="First engine signal per symbol, fixed non-overlapping windows.",
                opportunities=len(events), outcomes=Counter(e["outcome"] for e in events),
                summary=groups, events=events)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--symbol", choices=["SPY", "QQQ", "SPX"], required=True)
    parser.add_argument("--futures", type=Path)
    parser.add_argument("--contract")
    parser.add_argument("--horizon", type=int, default=15)
    try:
        print(json.dumps(replay(**vars(parser.parse_args())), indent=2, allow_nan=False))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

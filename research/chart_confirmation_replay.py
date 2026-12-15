"""Offline comparison of Chart Match close rules. No trade or worker writes.

Run 'python -m research.chart_confirmation_replay --journal 2026-12-15'
with MONITOR_JOURNAL_DSN for up to seven archived sessions ending on that
date. Or use 'python -m research.chart_confirmation_replay < archive.jsonl'.
Supply one journal row per line with symbol, kind, scope, origin and JSON
payload. Include complete paper_cash_history and, optionally, paper_scan_event
rows. Only source and chart_match_review are needed from each scan.
Do not export credentials.

The recorded cohort preserves each worker's frozen direction. The separate
walk-forward cohort uses OHLC-only matching with one broker per ticker/day,
without recreating historical order flow, quote quality or execution. Both
measure directional moves from the *next* close to avoid assuming the scan
was available at the signal close. No spread, premium, stop or fill modeled.

Range rules require a close through the high or low of the preceding N
minutes. Momentum only requires a higher close for a long or a lower close
for a short. All variants retain the three-minute opposite edge. Each rule
counts only its first signal per ticker in a 15-minute evaluation window.
"""
import argparse
from collections import Counter
from datetime import date, timedelta
import json
import os
from statistics import median
import sys

from chart_match import HORIZON, match
from chart_match_strategy import MIN_DAYS, assess
from market_session import rth_bounds
from terminal_data import time_or_none
from tradytics_shadow import _history

MINUTE = timedelta(minutes=1)
RULES = ("range_3m", "range_2m", "range_1m", "close_momentum")


def confirmations(prefix, evidence):
    """Change only the final price trigger. Never loosen the opposite-edge veto."""
    side = evidence.get("direction")
    if (len(prefix) < 30 or evidence.get("status") not in ("CONFIRMED", "WATCH")
            or type(side) is not int or side not in (-1, 1)
            or type(evidence.get("n")) is not int or evidence["n"] < MIN_DAYS):
        return None
    close = prefix[-1]["close"]
    edges = [side*bar["high" if side == 1 else "low"] for bar in prefix[-4:-1]]
    opposite = min(side*bar["low" if side == 1 else "high"] for bar in prefix[-4:-1])
    if (evidence.get("close") != close or evidence.get("trigger") != side*max(edges)
            or evidence.get("invalidation") != side*opposite or side*close <= opposite
            or (side*close > max(edges)) != (evidence["status"] == "CONFIRMED")):
        return None  # archived price revisions must not silently rewrite worker evidence
    return [f"range_{n}m" for n in (3, 2, 1) if side*close > max(edges[-n:])] + (
        ["close_momentum"] if side*(close-prefix[-2]["close"]) > 0 else [])


def _observation(symbol, day, source, bars, minute, evidence):
    if not 30 <= minute < len(bars)-HORIZON:
        return None
    rules = confirmations(bars[:minute], evidence)
    if rules is None:
        return None
    # The signal uses bar minute-1. No future data enters its selection.
    direction = evidence["direction"]
    anchor = bars[minute]["close"]
    moves = {f"move_{h}m_pct": 100*direction*(bars[minute+h]["close"]/anchor-1)
             for h in (5, HORIZON)}
    return dict(symbol=symbol, day=day, source=source, minute=minute,
                side=direction, rules=rules, **moves)


def _walk(symbol, sessions):
    """Require prior archives on file by the open. Never use the test day's suffix."""
    signals = []
    tested = {}
    for day, (source, bars, _) in sorted(sessions.items()):
        opened, _ = rth_bounds(day)
        history = {d: (provider, rows) for d, (provider, rows, at) in sessions.items()
                   if d < day and at <= opened}
        if len(history) < MIN_DAYS:
            continue
        tested[day] = len(history)
        for minute in range(30, len(bars)-HORIZON):
            prefix = bars[:minute]
            evidence = assess(day, prefix, *(match(symbol, day, prefix, history, interval=i)
                                              for i in (1, 3)))
            if evidence["status"] in ("WATCH", "CONFIRMED"):
                item = _observation(symbol, day, source, bars, minute, evidence)
                if item is not None:
                    signals.append(item)
    return tested, signals


def summarize(observations):
    """First signal per ticker in each non-overlapping 15m outcome window per rule."""
    rows = sorted(observations, key=lambda r: (r["symbol"], r["day"], r["minute"]))
    scores = {}
    for rule in RULES:
        after, accepted = {}, []
        active = [r for r in rows if rule in r["rules"]]
        for row in active:
            key = row["symbol"], row["day"]
            if row["minute"] >= after.get(key, 0):
                accepted.append(row)
                after[key] = row["minute"] + HORIZON
        stats = dict(signals=len(active), windows=len(accepted))
        for h in (5, HORIZON):
            moves = [row[f"move_{h}m_pct"] for row in accepted]
            stats[f"favorable_{h}m"] = sum(x > 0 for x in moves)
            stats[f"median_{h}m_pct"] = round(median(moves), 5) if moves else None
        scores[rule] = stats
    return {"observations": rows, "comparison": scores}


def replay(records):
    archives, scans, counts = {}, [], Counter()
    for record in records:
        if record["kind"] == "paper_cash_history":
            saved = _history(record, counts)
            if saved:
                key, bars = saved
                if key in archives:
                    raise ValueError("Duplicate cash archive for the same ticker, date and provider")
                archives[key] = ([bars[t] for t in sorted(bars)], time_or_none(record["origin"]))
        elif record["kind"] == "paper_scan_event":
            signal = record["payload"].get("chart_match_review") or {}
            if signal.get("status") in ("WATCH", "CONFIRMED"):
                scans.append((record, signal))
    observed, historical, tested = [], [], {}
    for row, signal in scans:
        day, symbol, provider = row["scope"], row["symbol"], row["payload"].get("source")
        key = day, symbol, provider
        m, at = signal.get("minute"), time_or_none(row["origin"])
        if (key in archives and signal.get("day") == day and type(m) is int and at
                and 30 <= m < len(archives[key][0])-HORIZON
                and (at-rth_bounds(day)[0])//MINUTE == m):
            obs = _observation(symbol, day, provider, archives[key][0], m, signal)
            if obs is not None:
                observed.append(obs)
                continue
        counts["unmatched_scans"] += 1
    for symbol in sorted({key[1] for key in archives}):
        sessions = {}
        for (day, ticker, provider), (bars, at) in archives.items():
            if ticker == symbol and (day not in sessions or provider == "Schwab"):
                sessions[day] = (provider, bars, at)
        tested[symbol], signals = _walk(symbol, sessions)
        historical.extend(signals)
    return dict(omissions=dict(counts), prior_days_by_test=tested, recorded=summarize(observed),
                walk_forward_ohlc=summarize(historical))


def _journal(end):
    """Read only complete archive inputs and frozen scanner signals for each symbol."""
    import psycopg
    from psycopg.rows import dict_row

    rows = []
    with psycopg.connect(os.environ["MONITOR_JOURNAL_DSN"], row_factory=dict_row,
                         options="-c default_transaction_read_only=on -c statement_timeout=15000") as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for ticker in ("SPX", "SPY", "QQQ"):
            days = db.execute("""
                SELECT DISTINCT scope FROM qd25_observation WHERE symbol = %s
                AND kind = 'paper_cash_history' AND scope <= %s ORDER BY scope DESC LIMIT 7
                """, (ticker, end.isoformat())).fetchall()
            for day in days:
                rows.extend(db.execute("""
                    SELECT symbol, scope, origin, kind, payload::jsonb - 'chart_weights' AS payload
                    FROM qd25_observation WHERE symbol = %s AND scope = %s AND kind = 'paper_cash_history'
                    UNION ALL
                    SELECT symbol, scope, origin, kind, jsonb_build_object(
                        'source',payload::jsonb->'source',
                        'chart_match_review',payload::jsonb->'chart_match_review') AS payload
                    FROM qd25_observation WHERE symbol = %s AND scope = %s AND kind = 'paper_scan_event'
                    AND payload::jsonb#>>'{chart_match_review,status}' IN ('WATCH','CONFIRMED')
                    """, (ticker, day["scope"], ticker, day["scope"])).fetchall())
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=date.fromisoformat, metavar="YYYY-MM-DD")
    last = parser.parse_args().journal
    records = _journal(last) if last else (json.loads(line) for line in sys.stdin if line.strip())
    print(json.dumps(replay(records), allow_nan=False))

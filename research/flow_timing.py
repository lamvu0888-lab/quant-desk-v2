"""Research-only timing replay of the frozen Original and Early setup gates.

Run python research/flow_timing.py 2026-12-15 [more YYYY-MM-DD sessions ...]
with MONITOR_JOURNAL_DSN configured. Uses a read-only connection. A window
describes a pre-ranking signal and its later cash barriers. It can't establish
an option fill, realized profit, or trade eligibility under subsequent gates.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import json
import math
import os

# The review records only whole seconds. The matching scan must be unique,
# and the movement sample must use that exact scan's full-precision origin.
# Read the frozen path solely for labeling after selection, never as a filter.
SQL = """
WITH latest AS MATERIALIZED (
    SELECT DISTINCT ON (symbol, scope) symbol, scope, payload
    FROM qd25_observation
    WHERE symbol IN ('QQQ','SPX','SPY') AND kind='paper_learning_review'
      AND scope = %(day)s
      AND starts_with(id, 'paper_learning_review:paper-replay.3:')
    ORDER BY symbol, scope, origin DESC
), setups AS MATERIALIZED (
    SELECT symbol, scope, e,
           to_char((e->>'time_et')::timestamptz AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS') AS detail_second,
           CASE WHEN e->>'family'='Original' THEN 'original' ELSE 'early' END AS family
    FROM latest CROSS JOIN LATERAL jsonb_array_elements(payload::jsonb->'setups') e
    WHERE (e->>'score')::numeric>=60 AND e->>'family' IN ('Original','Early 3m')
      AND (e->>'phase' IN ('candidate queued','option ranking rejected')
           OR (e->>'phase'='setup rejected' AND e->>'gate' IN (
              'Two completed options-flow intervals did not confirm',
              'Three aligned one-minute premium bins above floor required',
              'Accelerating one-minute momentum required',
              'Three aligned one-minute premium bins above floor required · Accelerating one-minute momentum required')))
), scans AS MATERIALIZED (
    SELECT a.*, p.origin, p.payload::jsonb AS d, v.payload::jsonb AS m
    FROM setups a
    LEFT JOIN qd25_observation p ON (p.symbol,p.kind,p.scope)=(a.symbol,'paper_scan_event',a.scope)
      AND p.origin >= a.detail_second AND p.origin < a.detail_second||'Z'
    LEFT JOIN qd25_observation v ON (v.symbol,v.kind,v.scope,v.origin)=(p.symbol,'v3_scan',p.scope,p.origin)
) SELECT symbol, scope, family, origin, e->>'setup' AS setup, e->>'source' AS source,
   e->>'time_et' AS t,e->>'phase' AS phase,e->'direction' AS side,e->>'gate' AS gate,
   e->>'underlying_path' AS outcome,e->'hold_minutes' AS hold,e->'score' AS score,
   m#>'{context,flow_confirmation,floor}' AS floor5, m#>'{context,flow_confirmation,intervals,1,net}' AS net5,
   m#>>'{context,flow_confirmation,intervals,1,close}' AS close5,
   m#>'{signal,features,net_value}' AS net1,m#>'{signal,features,net_change}' AS change1,
   m#>'{signal,features,velocity}' AS velocity,m#>'{signal,features,acceleration}' AS accel,
   m#>>'{signal,freshness,netflow}' AS close1, m#>>'{signal,at}' AS bar,
   (m#>>'{signal,source}'=e->>'source' AND d->>'source'=e->>'source'
    AND m#>>'{signal,processed}'=origin AND m#>>'{signal,symbol}'=symbol
    AND m#>>'{signal,preview}'='false' AND m#>>'{signal,session}'=scope
    AND m->>'setup'=e->>'setup' AND m->'score'=e->'score' AND d->'families'->>family=e->>'phase'
    AND d->'stages'->family->'direction'=e->'direction' AND d->'stages'->family->>'entry_bar'=e->>'entry_bar_at'
    AND d->'stages'->family->'target'=e->'target' AND d->'stages'->family->'stop'=e->'stop'
    AND d->'stages'->family->'entry'=e->'entry' AND m#>>'{signal,at}'=e->>'entry_bar_at') AS matched,
   count(*) OVER (PARTITION BY scope,symbol,family,detail_second) AS possibilities
FROM scans ORDER BY scope,symbol,t,family
"""

BASE = ("candidate queued", "option ranking rejected")
ORIGINAL_WAIT = "Two completed options-flow intervals did not confirm"
EARLY_FLOW = "Three aligned one-minute premium bins above floor required"
EARLY_MOVE = "Accelerating one-minute momentum required"
ALLOWED = {
    "original": {ORIGINAL_WAIT},
    "early": {EARLY_FLOW, EARLY_MOVE, EARLY_FLOW + " · " + EARLY_MOVE},
}
RULES = {
    "original": ("original", "original_1x5m", "original_2x1m", "original_1x1m"),
    "early": ("early", "early_2x1m", "early_1x1m"),
}
MINUTE = timedelta(minutes=1)


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def signals(row):
    """Each faster rule keeps its baseline and can add earlier confirmations."""
    family = row["family"]
    # Match the original score as saved. Never award additional points.
    if (family not in RULES or row.get("matched") is not True or row.get("possibilities") != 1
            or not finite(row.get("score")) or row["score"] < 60 or row["side"] not in (-1, 1)):
        return ()
    now, bar = (datetime.fromisoformat(row[key]) for key in ("origin", "bar"))
    if not timedelta(0) <= now - bar < MINUTE:
        return ()
    if row["phase"] in BASE:
        return RULES[family]
    if row["phase"] != "setup rejected" or row["gate"] not in ALLOWED[family]:
        return ()
    floor = row["floor5"]
    if not finite(floor) or floor <= 0:
        return ()
    side = row["side"]
    result = []
    # Original retains its broader options-flow direction and price momentum.
    # Only the two-interval wait can change, never a disagreement or data gate.
    if (family == "original" and row.get("close5") and finite(row["net5"])
            and datetime.fromisoformat(row["close5"]) == bar.replace(minute=bar.minute // 5 * 5)
            and side * row["net5"] >= floor):
        result.append("original_1x5m")
    if row["close1"] != row["bar"] or not finite(row["net1"]) or side * row["net1"] < floor / 5:
        return tuple(result)
    # For Early, test N directional price changes and aligned premium bars
    # instead of three accelerating minutes. Velocity and acceleration share
    # the same scale, so velocity minus acceleration gives the previous change.
    if family == "early" and (not finite(row["velocity"]) or side * row["velocity"] <= 0):
        return tuple(result)
    result.append(family + "_1x1m")
    if (finite(row["change1"]) and side * (row["net1"] - row["change1"]) >= floor / 5
            and (family == "original" or (finite(row["accel"]) and side * (row["velocity"] - row["accel"]) > 0))):
        result.append(family + "_2x1m")
    return tuple(result)


def report(rows):
    """Keep the first signal per ticker per hold period, including unresolved paths."""
    windows = {rule: Counter() for rules in RULES.values() for rule in rules}
    until, raw, baseline, unknown = {}, Counter(), Counter(), 0
    for row in sorted(rows, key=lambda x: x["t"]):
        if row["matched"] is not True or row["possibilities"] != 1:
            unknown += 1
            continue
        candidates = signals(row)
        if not candidates:
            continue
        now = datetime.fromisoformat(row["origin"])
        if row["phase"] in BASE:
            baseline[row["phase"]] += 1
        for rule in candidates:
            raw[rule] += 1
            key = rule, row["symbol"]
            if key in until and now < until[key]:
                continue
            until[key] = now + row["hold"] * MINUTE
            windows[rule][row["outcome"] or "unknown"] += 1
    return {"timing_rows": len(rows), "unmatched_rows": unknown, "baseline_pre_rank": dict(baseline),
            "rules": {k: {"observations": raw[k], "windows": sum(v.values()), "paths": dict(v)}
                      for k, v in windows.items()}}


def main():
    import psycopg
    from psycopg.rows import dict_row

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sessions", nargs="+", type=date.fromisoformat)
    days = sorted(set(parser.parse_args().sessions))
    rows = []
    with psycopg.connect(os.environ["MONITOR_JOURNAL_DSN"], row_factory=dict_row,
                         options="-c default_transaction_read_only=on -c statement_timeout=15000") as db:
        for day in days:
            rows.extend(db.execute(SQL, {"day": day.isoformat()}).fetchall())
    print(json.dumps(report(rows), indent=2))


if __name__ == "__main__":
    main()

"""Walk forward through exported, settled paper outcomes using frozen research filters."""

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path

MODELS = ("baseline", "cvd", "profile", "liquidity", "combined")


def review(rows):
    samples = defaultdict(list)
    for row in rows:
        when = datetime.fromisoformat(row["decision_at"])
        captured = datetime.fromisoformat(row["feature_as_of"])
        outcome_at = datetime.fromisoformat(row["outcome_at"])
        if any(t.tzinfo is None for t in (when, captured, outcome_at)):
            raise ValueError("Use timezone-aware timestamps")
        if not 0 <= (when - captured).total_seconds() <= 15 or outcome_at <= when:
            continue
        if row["quality"] != "verified" or any(
            row[k] not in ("0", "1") for k in ("cvd", "profile", "liquidity")
        ):
            continue
        pnl = float(row["net_pnl"])
        if not math.isfinite(pnl):
            continue
        key = (row["ticker"], row["strategy"], row["regime"])
        samples[key].append(
            (
                when,
                outcome_at,
                pnl,
                {k: row[k] == "1" for k in ("cvd", "profile", "liquidity")},
            )
        )
    out = []
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    for key, events in samples.items():
        days = sorted({r[0].astimezone(et).date() for r in events})
        for day in days[1:]:
            subset = [r for r in events if r[0].astimezone(et).date() == day]
            for model in MODELS:
                pnl = []
                avoided = missed = 0
                for _, __, net, flags in sorted(subset, key=lambda r: r[1]):
                    if model == "baseline" or (
                        all(flags.values()) if model == "combined" else flags[model]
                    ):
                        pnl.append(net)
                    elif net > 0:
                        missed += 1
                    elif net < 0:
                        avoided += 1
                gain = sum(v for v in pnl if v > 0)
                loss = -sum(v for v in pnl if v < 0)
                equity = peak = drawdown = 0
                for v in pnl:
                    equity += v
                    peak = max(peak, equity)
                    drawdown = max(drawdown, peak - equity)
                out.append(
                    dict(
                        ticker=key[0],
                        strategy=key[1],
                        regime=key[2],
                        session=str(day),
                        model=model,
                        eligible=len(subset),
                        trades=len(pnl),
                        net_pnl=sum(pnl),
                        expected_value=sum(pnl) / len(pnl) if pnl else None,
                        win_rate=sum(v > 0 for v in pnl) / len(pnl) if pnl else None,
                        profit_factor=gain / loss if loss else None,
                        max_drawdown=drawdown,
                        excluded_winners=missed,
                        excluded_losers=avoided,
                    )
                )
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("outcomes", type=Path)
    with p.parse_args().outcomes.open(newline="", encoding="utf-8-sig") as f:
        print(json.dumps(review(csv.DictReader(f)), indent=2, allow_nan=False))

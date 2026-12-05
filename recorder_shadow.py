"""As-of recorder summaries for research and the existing scheduled premarket draft."""

from contextlib import nullcontext
import json
import math
import os
from datetime import timedelta

from data_utils import utc


def observation(journal, symbol, now, *, connection=None):
    if os.getenv("QD_RECORDER_RESEARCH") != "1":
        return None
    end = utc(now)
    start = (end - timedelta(seconds=90)).isoformat(timespec="microseconds")
    query = journal.sql(
        "SELECT origin,payload FROM qd25_observation WHERE symbol=? AND kind=? AND scope=? AND origin>=? AND origin<=? ORDER BY origin DESC LIMIT 1"
    )
    from zoneinfo import ZoneInfo

    local = end.astimezone(ZoneInfo("America/New_York"))
    day = str(local.date() + timedelta(days=local.hour >= 18))
    try:
        with (
            nullcontext(connection) if connection is not None else journal.connection()
        ) as db:
            row = db.execute(
                query,
                (
                    symbol,
                    "schwab_recorder_shadow",
                    day,
                    start,
                    end.isoformat(timespec="microseconds"),
                ),
            ).fetchone()
        if not row:
            return None
        data = json.loads(row[1])
        t = data.get("last_trade")
        if not (
            t
            and math.isfinite(t)
            and 0 <= end.timestamp() - t <= 15
            and data.get("available") is True
            and data.get("contract")
            and data.get("symbol") == symbol
            and data.get("mode") == "estimated"
        ):
            return None
        return {
            k: data.get(k)
            for k in (
                "source",
                "contract",
                "source_units",
                "scope",
                "session",
                "last_trade",
                "classified_fraction",
                "liquidity",
                "previous_profile",
                "price_change_3m",
                "price_delta_disagree",
                "value",
                "slope_3m",
                "acceleration",
                "delta_fraction",
                "imbalance",
                "profile",
                "periods",
                "recorded_at",
            )
        }
    except (OSError, ValueError, TypeError, KeyError):
        return None

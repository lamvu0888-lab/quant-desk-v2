"""Verified cash archives for after-close coverage diagnostics only."""
from datetime import timedelta

from kli_review import valid_bar
from market_session import rth_bounds
from terminal_data import time_or_none
from v3_provenance import display_only


MINUTE = timedelta(minutes=1)


def verified_cash_paths(journal, symbol, session, now):
    """Map each provider to a complete session keyed by UTC minute close.

    Accept the label-only format written by paper_learning._cash_history.
    Do not splice sources, repair partial records or select among conflicting
    revisions. A minute's timestamp in the saved payload is its open.
    """
    session = str(session)
    asof = time_or_none(now)
    bounds = rth_bounds(session)
    if not asof or not bounds or asof < bounds[1]:
        return {}
    opened, closed = bounds
    result, disputed = {}, set()
    for row in journal.records(symbol, "paper_cash_history", scope=session, limit=12):
        p = row.get("payload")
        if (not isinstance(p, dict) or display_only(p) or row.get("scope") != session
                or p.get("symbol") != symbol or p.get("session") != session
                or p.get("label_only") is not True or p.get("complete") is not True):
            continue
        provider = p.get("source")
        received, origin = time_or_none(p.get("received_at")), time_or_none(row.get("origin"))
        bars = p.get("bars")
        if (provider not in ("Schwab", "Webull") or not received or not origin
                or not closed <= received <= origin <= asof or not isinstance(bars, list)
                or len(bars) != (closed - opened) // MINUTE):
            continue
        path = {}
        for i, bar in enumerate(bars):
            at = opened + i * MINUTE
            if (not valid_bar(bar) or display_only(bar) or bar.get("forming") or bar.get("closed") is not True
                    or bar.get("source", provider) != provider or bar.get("symbol", symbol) != symbol
                    or time_or_none(bar.get("time_utc")) != at):
                break
            path[at + MINUTE] = bar
        else:
            if provider in result and result[provider] != path:
                disputed.add(provider)
            result[provider] = path
    return {name: path for name, path in result.items() if name not in disputed}

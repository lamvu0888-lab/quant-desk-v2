"""Indexed, read-only cash replay and observed worker evidence. No trade records."""
from collections import Counter
from datetime import timedelta
import json

from market_session import ET, rth_bounds
from market_warnings import SYMBOLS, VERSION
from terminal_data import numeric, time_or_none
from tradytics_shadow import _history, _origin
from warning_backtest import EVENT_MOVES, study, timeline


def archive(journal, symbol, cutoff, session=None):
    return {day: (source, bars) for day, (source, bars, _) in
            archived_sessions(journal, symbol, cutoff, session, weights=False).items()}


def archived_sessions(journal, symbol, cutoff, session=None, *, weights=True):
    """Bound reads and deduplicate brokers. The same session gets only one vote."""
    if not journal or symbol not in SYMBOLS:
        return {}
    sessions = {}
    for row in journal.records(symbol, "paper_cash_history", scope=session, limit=4 if session else 40):
        try:
            at = time_or_none(row["origin"])
            if not at or at > cutoff:
                continue
            result = _history(dict(row, symbol=symbol), Counter())
            if not result:
                continue
            (day, _, source), bars = result
            if day not in sessions or source == "Schwab" and sessions[day][0] != "Schwab":
                # Supplement only the matcher. Other studies keep their original inputs.
                extra = row["payload"].get("chart_weights")
                if weights and symbol != "SPX" and isinstance(extra, dict):
                    for bar in bars.values():
                        pair = extra.get(bar["time_utc"])
                        if isinstance(pair, list) and len(pair) == 2:
                            bar.update(volume=pair[0], vwap=pair[1])
                sessions[day] = (source, [bars[t] for t in sorted(bars)], at)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            continue
    return {day: sessions[day] for day in sorted(sessions, reverse=True)[:15]}


def backtest(sessions, threshold, persistent, *, compare_moves=False):
    rows = []
    for day, (source, bars) in sessions.items():
        for result in study(bars, day, threshold=threshold, persistent=persistent, compare_moves=compare_moves):
            rows.append(dict(result, source=source))
    return rows


def summary(rows):
    # A session can cross multiple barriers. Never pool the nested outcomes.
    if rows and "move_pct" in rows[0]:
        return [{"Move": f"{move:g}%", **result}
                for move in EVENT_MOVES
                for result in _summary([r for r in rows if r["move_pct"] == move])]
    return _summary(rows)


def _summary(rows):
    results = []
    for side in ("Crash", "Rally"):
        records = [r for r in rows if r["side"] == side]
        count = Counter(r["outcome"] for r in records)
        results.append({"Side":side, "Sessions":len(records), "Events":sum(bool(r["event_et"]) for r in records),
                        **{k:count[k] for k in ("Early","Late","Missed","False alarm","Quiet")}})
    return results


def _observation(w, symbol, at, now):
    if not isinstance(w, dict) or w.get("symbol") != symbol or w.get("version") != VERSION:
        return None
    end = time_or_none(w.get("through"))
    seen = time_or_none(w.get("observed"))
    if not (at and end and seen and end <= at <= seen <= now and seen-end < timedelta(minutes=1)
            and w.get("source") in ("Schwab","Webull") and all(
                type(w.get(k)) == int and 0 <= w[k] <= 100 for k in ("crash","rally","base_crash","base_rally"))):
        return None
    return {"Ticker":symbol, "Observed ET":seen.astimezone(ET).strftime("%b %d %H:%M:%S"),
            "Source":w["source"], "Scope":w.get("scope"), "Crash":w["crash"], "Rally":w["rally"],
            "Price ↓":w["base_crash"], "Price ↑":w["base_rally"], "Pattern":w.get("pattern"),
            "Through":end.astimezone(ET).strftime("%H:%M")}


def _select(journal, sql, params):
    # Return the warning only, never transfer health records or option quotes to the view.
    projection = "payload::jsonb->'market_warning'" if journal.dsn else "json_extract(payload,'$.market_warning')"
    with journal.connection() as db:
        rows = db.execute(journal.sql(f"SELECT symbol, origin, {projection} FROM qd25_observation "+sql), params).fetchall()
    return [(s, time_or_none(t), json.loads(w) if isinstance(w, str) else w) for s,t,w in rows if w]


def peers(journal, now):
    rows = _select(journal, "WHERE id IN (?,?,?) AND kind='paper_scan_health' AND scope='latest'",
                   tuple("paper_scan_health:"+s for s in SYMBOLS))
    end = now.replace(second=0,microsecond=0)
    return [record for symbol, at, w in rows if symbol in SYMBOLS and time_or_none(w.get("through"))==end
            and (record := _observation(w, symbol, at, now))]


def recorded(journal, symbol, day, now):
    rows = _select(journal, "WHERE symbol=? AND kind='paper_scan_event' AND scope=? ORDER BY origin LIMIT 500",
                   (symbol,day))
    opened, closed = rth_bounds(day)
    return [record for s,at,w in rows if at and opened <= at < closed
            and (record := _observation(w,s,at,now))]


def movement(journal, symbol, day, now):
    """Use the saved V3 provenance contract. No retroactive substitution of dealer levels."""
    items = []
    opened, _ = rth_bounds(day)
    for row in journal.records(symbol, "v3_scan", scope=day, limit=480):
        try:
            valid = _origin(dict(row, symbol=symbol))
            if not valid:
                continue
            at, close, sig = valid
            if at > now:
                continue
            f, stamps = sig["features"], sig["freshness"]
            model = time_or_none(stamps.get("gamma"))
            start = opened+timedelta(minutes=30)
            gex = numeric(f.get("gex")) if (model and start <= model <= at and
                                           (at-model).total_seconds() <= 420) else None
            flow = (numeric(f.get("net_pressure")) if close >= start+timedelta(minutes=3)
                    and time_or_none(stamps.get("netflow"))==close else None)
            proxy = sig.get("futures_cvd") or {}
            cvd = (numeric(proxy.get("composite")) if proxy.get("shadow") is True and
                   time_or_none(proxy.get("at"))==close else None)
            items.append({"Scan ET":at.astimezone(ET).strftime("%H:%M:%S"), "Source":sig["source"],
                          "Scope":row["payload"]["scope"], "Movement":sig["state"],
                          "Net pressure":flow, "GEX":gex, "ES/MES estimate":cvd,
                          "Relative volume":numeric(f.get("relative_volume"))})
        except (TypeError, KeyError, ValueError, AttributeError):
            continue
    return sorted(items,key=lambda r:r["Scan ET"])


def replay_tape(sessions, day):
    return timeline(sessions[day][1], day)

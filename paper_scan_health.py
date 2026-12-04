"""A compact, display-only account of the standalone worker's last scan."""
import json
from datetime import timedelta

from data_utils import utc
from terminal_data import numeric, time_or_none

KIND = "paper_scan_health"
SCOPE = "latest"
MAX_AGE = timedelta(minutes=3)
WAITING = {
    "no_watchlist": "No verified paper watchlist is available to this scan.",
    "stale_watchlist": "The worker could not verify current watchlist access; new paper entries are paused.",
    "no_prices": "No provider returned readable matching cash price inputs.",
    "invalid_plan": "This scan did not produce a usable live evaluation.",
    "scan_error": "The worker could not finish the scan. Check the paper worker logs.",
    "evaluated": "Worker checked this ticker. A qualified setup is not a fill.",
}
FLOW = {
    "Aligned": "Tradytics flow and the completed 5-minute price candle match.",
    "Flow late": "Tradytics flow is behind the latest completed 5-minute candle.",
    "Waiting for matching price close": "Tradytics flow has not matched a completed price candle.",
    "Feed unavailable": "Tradytics options flow is unavailable.",
    "Reported delay": "Tradytics options flow reports a delay.",
    "Waiting for flow": "No completed Tradytics options-flow window yet.",
    "Paused": "Options-flow polling was paused.",
}
SOURCES = ("Schwab", "Webull", "Tradytics")
STATUSES = {"WAIT", "AVOID", "GET READY", "ENTER LONG", "ENTER SHORT",
            "EARLY PAPER CANDIDATE", "EARLY MOVE DETECTED", "MANAGE", "EXIT"}


def _stamp(value):
    at = time_or_none(value)
    return utc(at).isoformat() if at else None


def _reasons(record, fields):
    if not record:
        return []
    text = " ".join(str(value).lower() for field in fields for value in (record.get(field) or []))
    rules = (
        ("options-flow confirmation", "Directional options flow not confirmed"),
        ("options-flow intervals", "Two completed options-flow intervals did not confirm"),
        ("aligned 3m and 1m", "1m and 3m entry timing not aligned"),
        ("entry trigger", "Entry trigger not confirmed"),
        ("observed footprint", "Observed footprint not confirmed"),
        ("directional momentum", "Price momentum not confirmed"),
        ("reward/risk", "Stop or target room not sufficient"),
        ("option quote", "Executable option quote not verified"),
        ("cooldown", "Setup already recorded or in cooldown"),
    )
    reasons = [label for fragment, label in rules if fragment in text]
    score, minimum = numeric(record.get("score")), numeric(record.get("entry_minimum"))
    if score is not None and minimum is not None and 0 <= score < minimum <= 100:
        reasons.append(f"Evidence score {score:g}/{minimum:g} required")
    return reasons[:5]


def summary(phase, *, attempts=(), source=None, plan=None, early=None, kli=None,
            evaluated=False, early_error=False, kli_error=False):
    # Never expose raw exceptions, provider payloads, prices, contracts or credentials
    # in the public dashboard. Translate existing scanner results into fixed labels.
    cash = []
    for check in attempts:
        name = check.get("source")
        if name not in SOURCES:
            continue
        reasons = check.get("reasons") or []
        joined = " ".join(reasons).lower()
        if not reasons:
            status = "Verified quote and cash candles"
        elif "candle close or later" in joined:
            status = "Cash quote is behind the setup candle"
        else:
            candles = "candle" in joined or "five-minute cash bar" in joined
            quotes = "quote" in joined or "webull price" in joined or "current tradytics regular-session price" in joined
            status = ("Cash quote and completed candles not verified" if quotes and candles else
                      "Completed cash candles not verified" if candles else
                      "Cash quote not verified" if quotes else "Cash inputs not verified")
        cash.append({"source": name, "status": status, "quote": _stamp(check.get("quote_at")),
                     "candle": _stamp(check.get("minute_close"))})
    plan = plan or {}
    timing = plan.get("feed_timing") or {}
    modes = (early or {}).get("confirmation_modes") or {}

    def status(value):
        return value if value in STATUSES else None

    return {"phase": phase, "source": source if source in SOURCES else None, "cash": cash,
            "flow": timing.get("flow_state") if timing.get("flow_state") in FLOW else None,
            "flow_at": _stamp(timing.get("flow_at")),
            "original": status((early or {}).get("status")) if evaluated else None,
            "early": status(modes.get("status")) if evaluated else None,
            "kli": status((kli or {}).get("status")),
            "original_reasons": _reasons(early, ("blocks", "missing")) if evaluated else [],
            "early_reasons": _reasons(modes, ("reasons",)) if evaluated else [],
            "kli_reasons": _reasons(kli, ("reasons", "missing")),
            "original_early_error": early_error, "kli_error": kli_error}


def save(journal, rows):
    """Upsert one row per ticker; no history growth or new provider reads."""
    if not rows:
        return
    sql = journal.sql("""INSERT INTO qd25_observation(id,symbol,kind,scope,origin,payload)
        VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET origin=excluded.origin,payload=excluded.payload
        WHERE qd25_observation.origin <= excluded.origin""")
    with journal.connection() as db:
        for symbol, at, payload in rows:
            db.execute(sql, (f"{KIND}:{symbol}", symbol, KIND, SCOPE, utc(at).isoformat(timespec="microseconds"),
                             json.dumps(payload, allow_nan=False, separators=(",", ":"))))


def latest(journal, symbol, now):
    row = next(iter(journal.records(symbol, KIND, scope=SCOPE, limit=1)), None)
    at = time_or_none(row["origin"]) if row else None
    if not at or at > now:
        return None, None, False
    return at, row["payload"], now - at <= MAX_AGE


def panel(ctx):
    import sqlite3
    import psycopg
    import streamlit as st
    from terminal_data import et_time

    if ctx.preview or ctx.journal is None:
        return
    with st.expander("Paper worker status", on_change="rerun", key="paper_scan_health_view") as detail:
        if not detail.open:
            return
        try:
            at, payload, recent = latest(ctx.journal, ctx.ticker, ctx.now)
        except (sqlite3.Error, psycopg.Error, OSError, ValueError):
            st.caption("The dashboard could not read the worker status. This does not prove scanning stopped.")
            return
        if at is None:
            st.caption("No standalone worker check has been verified for this ticker yet.")
            return
        st.caption(f"Last worker check: {et_time(at)} · {'Recent' if recent else 'Historical, not proof of current scanning'}")
        st.write(WAITING.get(payload.get("phase"), "Worker status is unavailable."))
        for item in payload.get("cash", []):
            choice = " (selected)" if item["source"] == payload.get("source") else ""
            st.caption(f"{item['source']}{choice}: {item['status']} · quote {et_time(item['quote'])} · candle {et_time(item['candle'])}")
        if flow := FLOW.get(payload.get("flow")):
            st.caption(f"{flow} Latest flow close: {et_time(payload['flow_at'])}.")
        if payload.get("original_early_error"):
            st.caption("The Original/Early evaluation could not finish.")
        if payload.get("kli_error"):
            st.caption("The Key Level evaluation could not finish.")
        for label, key in (("Original", "original"), ("Early 3m", "early"), ("Key Level", "kli")):
            if payload.get(key):
                detail = " · ".join(payload.get(key + "_reasons", []))
                st.caption(f"{label}: {payload[key]}" + (f" · {detail}" if detail else ""))
        st.caption("This reports evaluations, not fills. A/B/C plan publication is tracked separately.")

"""Read-only selection of the latest A/B/C attempt and last verifiable publication."""
import json
import re
from datetime import datetime, timezone

from gemini_advisor import LEGS, openai_schema, short_text, unpack_plan, validate
from market_session import ET, session_state
from terminal_data import numeric, time_or_none

PRICE_SOURCES = ("Schwab", "Webull", "Tradytics")
PRICE_FIELDS = ("invalidation", "trigger", "target")


def _request(raw):
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def revision(data):
    value = data.get("revision", 1)
    return value if type(value) is int and value > 0 else None


def _validated_plan(row, symbol):
    ident, session, state, updated, raw, result, _, model, _, _ = row
    if state != "ready" or not result:
        return None
    try:
        data = _request(raw)
        anchor = time_or_none(data.get("as_of"))
        if (data.get("symbol") != symbol or data.get("session") != session or data.get("source") not in PRICE_SOURCES
                or not revision(data) or not anchor or anchor.timestamp() > updated or anchor.astimezone(ET).date().isoformat() != session):
            return None
        legs, context = unpack_plan(json.loads(result))
        if not isinstance(legs, dict) or set(legs) != set(LEGS):
            return None
        # Provider validation consumes level labels; the journal stores both labels and resolved prices.
        answer = {}
        for name, leg in legs.items():
            if leg.get("setup") == "Wait" and any(k in leg or k + "_label" in leg for k in PRICE_FIELDS):
                return None
            answer[name] = {**leg, **{k: leg.get(k + "_label", "none") for k in PRICE_FIELDS}}
        verified = validate("plan", data, answer)
        for name, leg in legs.items():
            for key in PRICE_FIELDS:
                if key in verified[name] and verified[name][key] != numeric(leg.get(key)):
                    return None
            if context or "hold_minutes" in leg:
                if type(leg.get("hold_minutes")) is not int or leg["hold_minutes"] not in (5, 10, 15):
                    return None
                verified[name]["hold_minutes"] = leg["hold_minutes"]
        if context:
            schema = openai_schema("plan", data)["properties"]
            if any(context[key] not in schema[key]["enum"] for key in ("bias", "regime")):
                return None
            context["risk_factor"] = short_text(context["risk_factor"])
        return {"id": ident, "input": data, "at": datetime.fromtimestamp(updated, timezone.utc),
                "model": model, "legs": verified, "context": context}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def _state_at(state, updated, deadline, cutoff, *, replaced=False):
    if updated > cutoff or (state == "superseded" and not replaced):
        return "unknown at cutoff"
    if state == "expired":
        if deadline is None or deadline > cutoff:
            return "unknown at cutoff"
        if updated < deadline:
            # The bulk expiry writer did not stamp its transition. Only the deadline can be dated.
            return "deadline elapsed"
    return state


def display_versions(db, sql, symbol, session, now):
    cutoff = now.timestamp()
    rows = db.execute(sql("""SELECT id,state,updated,deadline,input,result FROM qd_gemini_job
                      WHERE kind='plan' AND symbol=? AND session=? AND created<=?
                      ORDER BY created DESC,length(id) DESC,id DESC"""), (symbol, session, cutoff)).fetchall()
    # 'replaces' is fixed at job creation, in the same transaction that supersedes its predecessor.
    predecessors = {parent for row in rows if isinstance(parent := _request(row[4]).get("replaces"), str)}
    versions = []
    for ident, state, updated, deadline, raw, result in rows:
        known = _state_at(state, updated, deadline, cutoff, replaced=ident in predecessors)
        if known in ("unknown at cutoff", "deadline elapsed"):
            versions.append((ident, known, None, None))
        else:
            versions.append((ident, known, raw, result))
    return versions


def display_plans(db, sql, symbol, session, now):
    """Keep display history independent of the current revision used by the paper engine."""
    select = """SELECT id,session,state,updated,input,result,issue,model,created,deadline FROM qd_gemini_job
                WHERE kind='plan' AND symbol=? AND created<=?"""
    cutoff = now.timestamp()
    current = db.execute(sql(select + " AND session=? ORDER BY created DESC,length(id) DESC,id DESC LIMIT 1"),
                         (symbol, cutoff, session)).fetchone()
    attempt = None
    # The latest revision by creation has no successor at this cutoff.
    state = _state_at(current[2], current[3], current[9], cutoff) if current else None
    if state in ("unknown at cutoff", "deadline elapsed"):
        # The job's final row overwrote its intermediate state. Only its identity and creation were known.
        suffix = re.fullmatch(rf"plan:{re.escape(session)}:{re.escape(symbol)}:v([1-9][0-9]*)", current[0])
        stamp = current[9] if state == "deadline elapsed" else current[8]
        attempt = {"id": current[0], "state": state, "issue": None,
                   "at": datetime.fromtimestamp(stamp, timezone.utc),
                   "revision": int(suffix[1]) if suffix else None}
    elif current:
        published = _validated_plan(current, symbol)
        attempt = {"id": current[0], "state": "unverified" if current[2] == "ready" and not published else current[2],
                   "at": datetime.fromtimestamp(current[3], timezone.utc), "issue": current[6],
                   "revision": revision(_request(current[4]))}
        if published:
            return attempt, published

    # Fetch older ready rows in small pages so an invalid result cannot hide earlier valid evidence.
    query = select + " AND updated<=? AND session<=? AND state='ready' AND result IS NOT NULL"
    args = (symbol, cutoff, cutoff, session)
    page = query
    while True:
        rows = db.execute(sql(page + " ORDER BY session DESC,updated DESC,id DESC LIMIT 8"), args).fetchall()
        for row in rows:
            published = _validated_plan(row, symbol)
            if published:
                return attempt, published
        if len(rows) < 8:
            return attempt, None
        ident, day, _, updated = rows[-1][:4]
        page = query + " AND (session,updated,id)<(?,?,?)"
        args = (symbol, cutoff, cutoff, session, day, updated, ident)


def observations_at(db, sql, symbol, kind, session, now, limit):
    """Apply the event cutoff before limiting, and omit later settlement columns."""
    rows = db.execute(sql("""SELECT origin,payload FROM qd25_observation
              WHERE symbol=? AND kind=? AND scope=? AND origin<=?
              ORDER BY origin DESC,id DESC LIMIT ?"""),
              (symbol, kind, session, now.astimezone(timezone.utc).isoformat(timespec="microseconds"), limit))
    return [{"origin": origin, "payload": json.loads(raw)} for origin, raw in rows]


def historical_plan(attempt, published, now, source=None):
    if not published:
        return None
    data = published["input"]
    return (published["id"] != (attempt or {}).get("id")
            or data["session"] != now.astimezone(ET).date().isoformat()
            or session_state(now)["status"] == "CLOSED"
            or bool(source and source != data["source"]))

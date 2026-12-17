"""Append-only experiment log. Uses the existing Journal connection factory."""

import hashlib
import json
from datetime import datetime, timezone

from market_session import ET

UTC = timezone.utc


def stamp(value):
    t = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Offset required")
    return t.astimezone(UTC)


def eastern(t):
    return stamp(t).astimezone(ET).isoformat(timespec="seconds")


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def migrate(j):
    with j.connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS qd_lab_v1 (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL,
            symbol TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS qd_lab_lookup ON qd_lab_v1(kind,day,symbol,created)")


def save(j, kind, day, symbol, body, key=None):
    ident = digest([kind, str(day), symbol, body if key is None else key])
    with j.connection() as db:
        return (
            db.execute(
                j.sql("INSERT INTO qd_lab_v1 VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING"),
                (ident, kind, str(day), symbol, datetime.now(UTC).isoformat(), encode(body)),
            ).rowcount
            == 1
        )


def fetch(j, kind, day=None, symbol=None, limit=100):
    query = "SELECT day,symbol,created,body FROM qd_lab_v1 WHERE kind=?"
    params = [kind]
    for field, value in (("day", day), ("symbol", symbol)):
        if value is not None:
            query += " AND " + field + "=?"
            params.append(str(value))
    with j.connection() as db:
        rows = db.execute(j.sql(query + " ORDER BY created DESC,id LIMIT ?"), (*params, limit)).fetchall()
    return [dict(day=d, symbol=s, updated=eastern(t), body=json.loads(b)) for d, s, t, b in rows]

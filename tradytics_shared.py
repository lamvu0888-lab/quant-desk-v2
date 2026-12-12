"""Optional private Tradytics read-through cache. No journal or broker writes.

Each namespace represents ONE account. Only use a database with the same
authorized viewers. Initialize explicitly with tradytics_collector.py init.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from data_utils import DataError, utc
from tradytics_feed import ENDPOINTS, FeedError, Snapshot

UTC = timezone.utc
SYMBOLS = ("SPX", "SPY", "QQQ")
ADVISORY = {"insights_market": {}, "insights_movers": {"limit": 20}, "fund": {}}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS qd_td_budget (
        namespace TEXT PRIMARY KEY, state TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS qd_td_cache (
        namespace TEXT NOT NULL, fingerprint TEXT NOT NULL, owner TEXT, until_at DOUBLE PRECISION,
        payload TEXT, stamp DOUBLE PRECISION NOT NULL, PRIMARY KEY(namespace, fingerprint))""",
    """CREATE TABLE IF NOT EXISTS qd_td_samples (
        id TEXT PRIMARY KEY, namespace TEXT NOT NULL, name TEXT NOT NULL, symbol TEXT NOT NULL,
        received_at TEXT NOT NULL, result TEXT NOT NULL, sample TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS qd_td_history ON qd_td_samples(namespace, received_at, name)",
)


def _dump(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _clean(value):
    """Never archive authentication, continuation URLs or opaque cursors."""
    if isinstance(value, dict):
        skip = {"apikey", "api_key", "authorization", "key", "token", "cursor", "next_cursor"}
        return {k: _clean(v) for k, v in value.items()
                if k.lower() not in skip and "url" not in k.lower()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def envelope(snapshot):
    return {"data": _clean(snapshot.data), "meta": _clean(snapshot.meta),
            "received_at": snapshot.received_at.isoformat(timespec="microseconds")}


def fingerprint(name, params):
    # Do not collapse different scopes (zero DTE, missing DTE, expiry, interval, date).
    values = {k: v for k, v in params.items() if v is not None and k != "apiKey"}
    if "symbol" in values:
        values["symbol"] = str(values["symbol"]).upper().strip()
    return sha256(_dump([name, values]).encode()).hexdigest()


def _ttl(name, params):
    if name == "flow" and any(k in params for k in ("since", "cursor")):
        return 0
    return ENDPOINTS[name].refresh_seconds


def _reuse(name, params, stamp, now, started=None):
    if not 0 <= now - stamp < _ttl(name, params):
        return False
    # Never let a late response from a previous polling slot hide the next
    # closed interval or 30-second observation behind a full new TTL.
    aligned = 30 if name in ("gamma_0dte", "exposure", "flow") else 0
    if name == "timeline":
        aligned = {"1m": 60, "5m": 300}.get(params.get("interval"), 0)
    if not aligned:
        return True
    try:
        request = utc(started).timestamp() if started is not None else stamp
    except DataError:
        return False
    return request <= stamp and int(request // aligned) == int(now // aligned)


def _visible(name, params):
    if name == "timeline":
        return 65
    if name == "flow":
        return 35
    if name in ("dark_levels", "exposure") and params.get("symbol") in ("SPY", "QQQ"):
        return 310
    return _ttl(name, params) * 2


def _reserve(state, now, route, scope, reserve, urgent):
    for key in ("*", route, "scope/" + scope):
        until, status = state.get("blocked", {}).get(key, (0, ""))
        if until > now:
            raise FeedError(status, "Shared feed cooldown in effect.", until - now)
    calls = [t for t in state.get("minute", []) if t > now - 60]
    # Keep room for fresh native intervals even during archive bursts.
    if len(calls) >= (150 if urgent else 140):
        raise FeedError("COOLDOWN", "Shared minute budget is busy.", max(1, 60 + calls[0] - now))
    day = int(now // 86400)
    if state.get("day") != day:
        state.update(day=day, remaining=50000)
    if state["remaining"] <= reserve:
        raise FeedError("DAILY QUOTA", "Shared reserve reached.", 86400 - now % 86400)
    state["minute"] = calls + [now]
    state["remaining"] -= 1


class SharedCache:
    def __init__(self, namespace, *, dsn="", path=""):
        if not 8 <= len(namespace.strip()) <= 128 or bool(dsn) == bool(path):
            raise FeedError("CONFIG", "Set one private Tradytics cache location and an account namespace.", 300)
        self.namespace, self.dsn, self.path = namespace, dsn, path

    @classmethod
    def from_env(cls):
        return cls(os.getenv("TRADYTICS_CACHE_NAMESPACE", ""), dsn=os.getenv("TRADYTICS_CACHE_DSN", ""),
                   path=os.getenv("TRADYTICS_CACHE_PATH", ""))

    @contextmanager
    def transaction(self, *, write=False, init=False):
        if self.dsn:
            import psycopg
            db = psycopg.connect(self.dsn, connect_timeout=2, options="-c statement_timeout=2000 -c lock_timeout=800")
            db.read_only = not write
        else:
            path = Path(self.path).resolve()
            if init:
                path.touch(mode=0o600, exist_ok=True)
            db = sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=.8)
        try:
            if not self.dsn and write:
                db.execute("BEGIN IMMEDIATE")
            def execute(sql, args=()):
                return db.execute(sql.replace("?", "%s") if self.dsn else sql, args)
            yield execute
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        with self.transaction(write=True, init=True) as sql:
            for statement in SCHEMA:
                sql(statement)
            sql("INSERT INTO qd_td_budget VALUES (?,?) ON CONFLICT DO NOTHING", (self.namespace, "{}"))

    def _lock(self, sql):
        row = sql("SELECT state FROM qd_td_budget WHERE namespace=?" + (" FOR UPDATE" if self.dsn else ""),
                  (self.namespace,)).fetchone()
        if not row:
            raise FeedError("CONFIG", "Initialize a private feed namespace first.", 300)
        return json.loads(row[0])

    def _save(self, sql, state):
        sql("UPDATE qd_td_budget SET state=? WHERE namespace=?", (_dump(state), self.namespace))

    @staticmethod
    def _bind(state, identity):
        if identity and state.setdefault("key_fingerprint", identity) != identity:
            raise FeedError("CONFIG", "Cache namespace already belongs to a different key.", 300)

    def bind_stream(self, key):
        if not key.strip():
            raise FeedError("KEY REQUIRED", "Missing stream key.", 300)
        with self.transaction(write=True) as sql:
            state = self._lock(sql)
            self._bind(state, sha256(key.strip().encode()).hexdigest())
            self._save(sql, state)

    def _claim(self, name, params, key, owner, reserve, identity):
        with self.transaction(write=True) as sql:
            state = self._lock(sql)
            now = time.time()
            self._bind(state, identity)
            entry = sql("SELECT payload,stamp,until_at FROM qd_td_cache WHERE namespace=? AND fingerprint=?",
                        (self.namespace, key)).fetchone()
            if entry:
                payload, stamp, until = entry
                if payload and _reuse(name, params, stamp, now):
                    record = json.loads(payload)
                    if (not record["meta"].get("incomplete_sample")
                            and _reuse(name, params, stamp, now, record["meta"].get("http_started_at"))):
                        return Snapshot(record["data"], {**record["meta"], "shared_hit": True}, utc(record["received_at"]))
                if until and until > now:
                    return False
            urgent = name == "timeline" and not any(k in params for k in ("date", "from", "to"))
            _reserve(state, now, name, ENDPOINTS[name].scope, reserve, urgent)
            self._save(sql, state)
            sql("""INSERT INTO qd_td_cache(namespace,fingerprint,owner,until_at,payload,stamp)
                   VALUES (?,?,?,?,NULL,?) ON CONFLICT(namespace,fingerprint) DO UPDATE
                   SET owner=excluded.owner,until_at=excluded.until_at,payload=NULL,stamp=excluded.stamp""",
                (self.namespace, key, owner, now + 20, now))
            return True

    def _finish(self, client, name, params, key, owner, snapshot, fault):
        at = snapshot.received_at if snapshot else datetime.now(UTC)
        record = envelope(snapshot) if snapshot else None
        # An opaque cursor must survive in memory for pagination. Do not persist it or
        # serve a partial page as a complete result to a different consumer.
        if record and snapshot.cursor:
            record["meta"]["incomplete_sample"] = True
        encoded = _dump(record) if record and _ttl(name, params) else None
        sample = {"transport": "rest", "fingerprint": key, "received_at": at.isoformat(timespec="microseconds")}
        if record:
            sample["meta"] = {k: v for k, v in record["meta"].items() if k in
                              ("as_of", "http_ms", "http_started_at", "vendor_elapsed", "request_id",
                               "stale", "delay_minutes", "delayed", "synthetic", "sandbox", "realtime")}
            data = snapshot.data
            sample["event_time"] = data.get("time") if isinstance(data, dict) else None
            # Only current SPX strike snapshots can join shadow decisions. Never
            # mix point-in-time queries, charts or other expiries into this series.
            if name == "gamma_0dte" and params == {"symbol": "SPX", "view": "strikes"}:
                sample.update(record)
            elif name == "exposure" and params == {"symbol":"SPX", "greek":"gamma","by":"strike","dte":0}:
                sample.update(record)  # parity test only, never joined to fast-strike decisions
        budget = client.budget()
        with self.transaction(write=True) as sql:
            state = self._lock(sql)
            now = time.time()
            left = budget["vendor_day_remaining"]
            blocked = state.setdefault("blocked", {})
            if budget.get("vendor_minute_remaining") == 0 and now + 60 > blocked.get("*", (0,))[0]:
                blocked["*"] = [now + 60, "COOLDOWN"]
            if left is not None and state.get("day") == int(now // 86400):
                state["remaining"] = min(left, state["remaining"])
            if fault and fault.status in ("UNSUPPORTED", "SCOPE REQUIRED", "CHECK KEY", "DAILY QUOTA", "COOLDOWN"):
                target = {"UNSUPPORTED": name, "SCOPE REQUIRED": "scope/" + ENDPOINTS[name].scope}.get(fault.status, "*")
                if fault.status == "SCOPE REQUIRED" and not getattr(fault, "scope_missing", False):
                    target = name
                deadline = now + fault.retry_seconds
                if deadline > blocked.get(target, (0,))[0]:
                    blocked[target] = [deadline, fault.status]
            self._save(sql, state)
            published = sql("""UPDATE qd_td_cache SET payload=?,stamp=?,owner=NULL,until_at=NULL
                              WHERE namespace=? AND fingerprint=? AND owner=?""",
                            (encoded, at.timestamp(), self.namespace, key, owner)).rowcount
            if not published:
                raise FeedError("BUSY", "Superseded feed request.", 1)
            self._append(sql, name, str(params.get("symbol", ""))[:50], fault.status if fault else "OK", sample)

    def _append(self, sql, name, symbol, result, sample):
        sql("INSERT INTO qd_td_samples VALUES (?,?,?,?,?,?,?)",
            (uuid4().hex, self.namespace, name, symbol, sample["received_at"], result, _dump(sample)))

    def fetch(self, client, name, params):
        key, owner = fingerprint(name, params), uuid4().hex
        deadline = time.monotonic() + .65
        try:
            while True:
                claim = self._claim(name, params, key, owner, client.budget()["daily_reserve"],
                                    getattr(client, "cache_identity", None))
                if isinstance(claim, Snapshot):
                    return claim
                if claim:
                    break
                if time.monotonic() >= deadline:
                    raise FeedError("BUSY", "Another worker is refreshing this feed.", 1)
                time.sleep(.05)
            try:
                snapshot = client._request(name, **params)
            except FeedError as err:
                self._finish(client, name, params, key, owner, None, err)
                raise
            self._finish(client, name, params, key, owner, snapshot, None)
            return snapshot
        except FeedError:
            raise
        except Exception:
            # Never fall through to a second, unbudgeted network path on storage failure.
            raise FeedError("CACHE", "Shared feed unavailable. Check private storage.", 5) from None

    def read(self, requests):
        result = {}
        with self.transaction() as sql:
            for label, (name, params) in requests.items():
                row = sql("SELECT payload,stamp FROM qd_td_cache WHERE namespace=? AND fingerprint=?",
                          (self.namespace, fingerprint(name, params))).fetchone()
                if row and row[0] and 0 <= time.time() - row[1] <= _visible(name, params):
                    result[label] = json.loads(row[0])
        return result

    def purge(self, before):
        """Explicit retention operation on the separate cache tables only."""
        with self.transaction(write=True) as sql:
            sql("DELETE FROM qd_td_samples WHERE namespace=? AND received_at<?",
                (self.namespace, before.isoformat()))
            sql("DELETE FROM qd_td_cache WHERE namespace=? AND stamp<? AND owner IS NULL",
                (self.namespace, before.timestamp()))


def cached_advisory():
    if os.getenv("TRADYTICS_RESEARCH_ENABLED") != "1":
        return {}
    return SharedCache.from_env().read({name: (name, params) for name, params in ADVISORY.items()})

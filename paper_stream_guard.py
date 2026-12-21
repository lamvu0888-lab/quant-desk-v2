"""One lease per paper journal. No credentials, account IDs or provider text."""
from datetime import datetime, time
import json
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

KEY = "paper_futures_socket_v1"
TTL = 90
RENEW = 25
AMBIGUOUS = 300
CONFLICT = "provider_session_conflict"
UNKNOWN = "ambiguous_disconnect"
BUSY = "stream_owned"
UNAVAILABLE = "ownership_unverified"
REASONS = {CONFLICT, UNKNOWN, BUSY, UNAVAILABLE, "connecting", "receiving",
           "stream_timeout", "stream_closed", "login_declined", "chart_declined",
           "stream_declined", "stream_unavailable", "inactive"}
_DUPLICATE = re.compile(
    r"(?:duplicate (?:login|connection|session)|already logged in|"
    r"(?:another|other) (?:connection|session) (?:is active|has logged in)|"
    r"too many (?:connections|sessions))[.!]?", re.I)


def disconnect(frame):
    """Only explicit error messages count. Never stringify a provider frame."""
    uncertain = False
    for kind in ("notify", "response"):
        for item in frame.get(kind, []):
            body = item.get("content", item)
            if not isinstance(body, dict):
                uncertain = True
                continue
            code = body.get("code")
            if code in (0, "0"):
                continue
            msg = body.get("msg", "")
            if not isinstance(msg, str):
                uncertain = True
                continue
            if (kind == "notify" or (type(code) is int and code != 0)) and _DUPLICATE.fullmatch(msg.strip()):
                return CONFLICT
            if kind == "notify" and "heartbeat" not in item:
                # An explicit all-clear takes precedence over an incidental phrase.
                if code is None and msg.strip().lower() == "no other sessions active":
                    continue
                # Informational notices alone are not evidence of a disconnect.
                if code is not None or not msg or re.search(
                        r"disconnect|terminat|logout|logged out|closed|conflict|"
                        r"duplicate|another session|other connection|other sessions", msg, re.I):
                    uncertain = True
    return UNKNOWN if uncertain else None


class GuardError(Exception):
    pass


class Lease:
    """Serialize via the elected worker's existing metadata table, one fixed row."""
    def __init__(self, journal):
        self.journal = journal
        self.worker = uuid4().hex[:16]

    def change(self, action, day, reason=None):
        try:
            return self._change(action, day, reason)
        except GuardError:
            raise
        except Exception:
            raise GuardError(UNAVAILABLE) from None

    def _change(self, action, day, reason):
        j = self.journal
        with j.connection() as db:
            if not j.dsn:
                db.execute("BEGIN IMMEDIATE")
            empty = json.dumps(["", 0, ""])
            db.execute(j.sql("INSERT INTO qd_paper_meta(key,body) VALUES (?,?) "
                             "ON CONFLICT(key) DO NOTHING"), (KEY, empty))
            lock = " FOR UPDATE" if j.dsn else ""
            row = db.execute(j.sql("SELECT body FROM qd_paper_meta WHERE key=?"+lock), (KEY,)).fetchone()
            record = json.loads(row[0])
            if not isinstance(record, list) or len(record) != 3:
                raise GuardError(UNAVAILABLE)
            owner, until, pause = record
            now = db.execute("SELECT CAST(EXTRACT(EPOCH FROM clock_timestamp()) AS BIGINT)"
                             if j.dsn else "SELECT CAST(strftime('%s','now') AS INTEGER)").fetchone()[0]
            if (type(until) is not int or until < 0 or until > now+86460 or
                    not re.fullmatch(r"(?:[0-9a-f]{16})?", owner) or
                    pause not in ("", CONFLICT, UNKNOWN) or
                    (bool(owner) + bool(pause) != int(until > 0))):
                raise GuardError(UNAVAILABLE)
            if action == "claim":
                if until > now:
                    raise GuardError(pause or BUSY)
            elif action not in ("renew", "release") or owner != self.worker or until <= now:
                raise GuardError(UNAVAILABLE)
            state = [self.worker, now+TTL, ""]
            if action == "release":
                state = ["", 0, ""]
                if reason == CONFLICT:
                    end = datetime.combine(day, time(17), ZoneInfo("America/New_York"))
                    state = ["", max(now+1, min(now+86400, int(end.timestamp()))), CONFLICT]
                elif reason == UNKNOWN:
                    state = ["", now+AMBIGUOUS, UNKNOWN]
            db.execute(j.sql("UPDATE qd_paper_meta SET body=? WHERE key=?"), (json.dumps(state), KEY))

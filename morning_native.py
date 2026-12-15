"""Single-request Windows native messaging bridge for the local Quant Desk extension."""
from __future__ import annotations

import contextlib
from datetime import date, datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import struct
import sys

NAME = "com.quantdesk.morning"
ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / ".venv" / "morning" / (NAME + ".json")
KEY = "QD_MORNING_CHART_DSN"
MAX_BYTES = 7 * (4 * ((220 * 1024 + 2) // 3) + 1024) + 1024
HEADER = struct.Struct("=I")
TICKERS = ("SPX", "SPY", "QQQ")
SYMBOLS = ("SPREADEX:SPX", "AMEX:SPY", "NASDAQ:QQQ", "BATS:SPY", "BATS:QQQ")
INVALID = {"ok": False, "reason": "Invalid morning chart request."}
UNAVAILABLE = {"ok": False, "reason": "Morning chart storage unavailable. Check local setup."}
REJECTED = {"ok": False, "reason": "Morning chart submission was not accepted."}


def authorized(origin):
    if not isinstance(origin, str) or not re.fullmatch(r"chrome-extension://[a-p]{32}/", origin):
        return False
    try:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8-sig"))
        return (manifest.get("name") == NAME and manifest.get("type") == "stdio"
                and manifest.get("allowed_origins") == [origin])
    except (OSError, ValueError, AttributeError):
        return False


def _private_path():
    return Path(os.environ["LOCALAPPDATA"]) / "QuantDesk" / "Morning" / ".env"


def _configured():
    from dotenv import dotenv_values
    path = _private_path()
    if path.is_file():
        return dotenv_values(path, interpolate=False, encoding="utf-8-sig").get(KEY)
    return os.environ.get(KEY)


def _secure_dsn(raw):
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    if not raw or any(ch in raw for ch in "\x00\r\n"):
        raise ValueError
    values = conninfo_to_dict(raw)
    mode = values.get("sslmode", "require")
    if (mode not in ("require", "verify-ca", "verify-full") or values.get("service")
            or not (values.get("host") or values.get("hostaddr"))
            or any(part.startswith(("/", "@")) for part in values.get("host", "").split(","))):
        raise ValueError
    return make_conninfo(raw, sslmode=mode, gssencmode="disable")


def _guard(db, user, view):
    """Reject an owner login, a writable base table or a missing protected view."""
    row = db.execute("""
        SELECT c.relkind='v' AND c.reloptions @> ARRAY['security_barrier=true','check_option=cascaded']
            AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolbypassrls OR r.rolreplication)
            AND NOT pg_has_role(r.oid,c.relowner,'MEMBER')
            AND NOT has_any_column_privilege(r.oid,'public.qd25_observation','SELECT,INSERT,UPDATE,REFERENCES')
            AND NOT has_table_privilege(r.oid,'public.qd25_observation','DELETE,TRUNCATE,TRIGGER')
            AND has_table_privilege(r.oid,c.oid,'SELECT')
            AND NOT has_table_privilege(r.oid,c.oid,'DELETE,TRUNCATE,TRIGGER')
            AND NOT has_any_column_privilege(r.oid,c.oid,'UPDATE,REFERENCES')
            AND NOT has_column_privilege(r.oid,c.oid,'outcome','INSERT')
            AND NOT EXISTS (SELECT FROM unnest(ARRAY['id','kind','symbol','scope','origin','payload']) AS a(att)
                            WHERE NOT has_column_privilege(r.oid,c.oid,a.att,'INSERT'))
        FROM pg_catalog.pg_roles r CROSS JOIN pg_catalog.pg_class c
        WHERE r.rolname=%s AND c.oid=%s::regclass
    """, (user, view)).fetchone()
    if not row or row[0] is not True:
        raise ValueError


def _check_login(dsn):
    import psycopg
    with psycopg.connect(dsn, connect_timeout=8, options="-c statement_timeout=8000") as db:
        _guard(db, db.info.user, "qd25_observation")
        db.execute("SELECT id FROM qd25_observation WHERE false")


def _provision(owner):
    """One installer transaction. Only the new role, schema and view are changed."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    user = "qd_chart_" + secrets.token_hex(10)
    name = sql.Identifier(user)
    secret = secrets.token_urlsafe(36)
    params = conninfo_to_dict(owner)
    with psycopg.connect(owner, connect_timeout=8, options="-c statement_timeout=8000") as db:
        db.execute("SET LOCAL search_path = pg_catalog")
        database = db.info.dbname
        verifier = db.pgconn.encrypt_password(secret.encode(), user.encode(), b"scram-sha-256").decode()
        db.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(name, sql.Literal(verifier)))
        db.execute(sql.SQL("CREATE SCHEMA {}").format(name))
        db.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(name))
        db.execute(sql.SQL("""CREATE VIEW {}.qd25_observation WITH (security_barrier=true) AS
            SELECT id,symbol,kind,scope,origin,payload,outcome FROM public.qd25_observation
            WHERE kind='abc_chart_capture' AND symbol IN ('SPX','SPY','QQQ')
              AND scope ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$'
              AND id='abc_chart_capture:' || scope || ':' || symbol
              AND outcome IS NULL AND octet_length(payload) <= 2110000
            WITH CASCADED CHECK OPTION""").format(name))
        db.execute(sql.SQL("REVOKE ALL ON {}.qd25_observation FROM PUBLIC").format(name))
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(name,name))
        db.execute(sql.SQL("GRANT SELECT,INSERT(id,symbol,kind,scope,origin,payload) ON {}.qd25_observation TO {}")
                   .format(name,name))
        db.execute(sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path = {}")
                   .format(name,sql.Identifier(database),name))
        _guard(db, user, user + ".qd25_observation")
    print("Created chart login and schema " + user + ". Keep the name for revocation.")
    # Build the limited login from scratch. Never copy owner authentication settings.
    target = {k:v for k,v in params.items() if k in ("host","hostaddr","port","sslmode","sslrootcert","gssencmode")}
    return make_conninfo(**target, user=user, password=secret, dbname=database)


def configure():
    """Only the local installer calls this, with the private directory ACL already applied."""
    try:
        current = _configured()
        if current:
            _check_login(_secure_dsn(current))
        else:
            if not sys.stdin.isatty() or _private_path().exists():
                raise ValueError
            print("1  Create one restricted login and chart inbox view using the database owner.")
            print("2  Use an existing restricted chart login.")
            choice = input("Choose 1 or 2 to continue, or press Enter to cancel. ").strip()
            if choice not in ("1","2"):
                raise ValueError
            label = "Owner" if choice == "1" else "Restricted chart"
            raw = getpass.getpass(label + " External Database URL (hidden): ")
            if choice == "1":
                raw = _provision(_secure_dsn(raw))
            _check_login(_secure_dsn(raw))
            escaped = raw.replace("\\", "\\\\").replace("'", "\\'")
            with _private_path().open("x", encoding="utf-8") as f:
                f.write(f"{KEY}='{escaped}'\n")
            if _configured() != raw:
                raise ValueError
        return 0
    except Exception:
        print("Check the chart role, private settings and database access. Use sslmode=require or verify-full.",
              file=sys.stderr)
        return 1


def _session(value):
    return isinstance(value, str) and date.fromisoformat(value).isoformat() == value


def _request(stream):
    size, = HEADER.unpack(stream.read(HEADER.size))
    if not 0 < size <= MAX_BYTES:
        raise ValueError
    raw = stream.read(size)
    if len(raw) != size:
        raise ValueError
    msg = json.loads(raw.decode("utf-8"))
    if msg == {"action": "status"}:
        return msg
    if (not isinstance(msg, dict) or set(msg) != {"action", "symbol", "session", "frames"}
            or msg["action"] != "submit" or msg["symbol"] not in SYMBOLS
            or not _session(msg["session"]) or not isinstance(msg["frames"], list)
            or len(msg["frames"]) != 7):
        raise ValueError
    # morning_capture.submit validates interval order, timestamps and decoded JPEG limits.
    return msg


def _response(value):
    if value.get("ok") is not True:
        return REJECTED
    received = value["received"]
    if (not isinstance(received, list) or len(received) > 3
            or any(x not in TICKERS for x in received) or len(set(received)) != len(received)):
        raise ValueError
    out = dict(ok=True, received=received)
    if "session" in value and _session(value["session"]):
        out["session"] = value["session"]
    if type(value.get("eligible")) is bool:
        out["eligible"] = value["eligible"]
    return out


def handle(origin, stream):
    if not authorized(origin):
        return INVALID
    try:
        request = _request(stream)
    except Exception:
        return INVALID
    try:
        import morning_capture
        from research_journal import Journal
        dsn = _secure_dsn(_configured())
        # Reject a changed credential or expanded role even after initial pairing.
        _check_login(dsn)
        journal = Journal(dsn=dsn, initialize=False)
        now = datetime.now(timezone.utc)
        if request["action"] == "status":
            return _response(morning_capture.status(journal, now))
        return _response(morning_capture.submit(journal, now, request))
    except Exception:
        return UNAVAILABLE


def serve(origin, stream, output):
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        result = handle(origin, stream)
    data = json.dumps(result, separators=(",", ":"), allow_nan=False).encode("utf-8")
    output.write(HEADER.pack(len(data)) + data)
    output.flush()


def main():
    if sys.argv[1:] == ["--configure"]:
        return configure()
    if sys.platform == "win32":
        import msvcrt
        for fd in (sys.stdin.fileno(), sys.stdout.fileno()):
            msvcrt.setmode(fd, os.O_BINARY)
    serve(sys.argv[1] if len(sys.argv) > 1 else "", sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    sys.exit(main())

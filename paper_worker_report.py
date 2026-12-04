"""Inspect the standalone paper worker's saved evidence without starting a worker."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
import sqlite3
import sys

import psycopg

from market_session import ET
from paper_scan_health import worker_status
from research_journal import Journal


class _StatusReader(Journal):
    """Borrow one read-only connection. Journal.__init__ would create tables."""

    def __init__(self, db):
        self.db = db
        self.dsn = not isinstance(db, sqlite3.Connection)

    @contextmanager
    def connection(self):
        # Isolate optional tables that an older deployment or role cannot read.
        if self.dsn:
            with self.db.transaction():
                yield self.db
        else:
            yield self.db


def report(connect, symbols, now):
    with closing(connect()) as db:
        journal = _StatusReader(db)
        if journal.dsn:
            db.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
        checks = {symbol: worker_status(journal, symbol, now) for symbol in symbols}
    return {"checked_at_et": now.astimezone(ET).isoformat(timespec="seconds"), "tickers": checks}


def main():
    dsn = os.getenv("MONITOR_JOURNAL_DSN")
    if not dsn:
        print("Shared PostgreSQL journal is not configured here.", file=sys.stderr)
        return 2

    def connect():
        return psycopg.connect(dsn, connect_timeout=4, options="-c statement_timeout=4500 -c default_transaction_read_only=on")

    try:
        result = report(connect, ("SPX", "SPY", "QQQ"), datetime.now(timezone.utc))
    except (psycopg.Error, OSError, ValueError, KeyError, TypeError):
        print("Cannot verify the saved paper-worker evidence from this journal.", file=sys.stderr)
        return 1
    print(json.dumps(result, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

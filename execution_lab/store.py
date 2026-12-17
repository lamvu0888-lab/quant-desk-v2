"""Transactions are the reconciliation authority. Every event has a monotone cursor."""

import json
import os
from pathlib import Path
from backtest_lab.store import encode
from research_journal import Journal


def journal():
    return Journal(
        path=Path.home() / ".quant-desk" / "mock.sqlite3",
        dsn=os.getenv("QD_EXEC_DSN", ""),
        initialize=False,
    )


class Log:
    def __init__(self, j, key):
        self.j, self.key = j, key
        with j.connection() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS qd_mock_v1 (run TEXT PRIMARY KEY, revision BIGINT NOT NULL, body TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS qd_mock_events_v1 (run TEXT NOT NULL, seq BIGINT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(run,seq))"
            )
        self.revision = 0

    def read(self):
        with self.j.connection() as db:
            row = db.execute(
                self.j.sql("SELECT revision,body FROM qd_mock_v1 WHERE run=?"),
                (self.key,),
            ).fetchone()
            self.revision = row[0] if row else 0
            return json.loads(row[1]) if row else None

    def tail(self, n=100):
        with self.j.connection() as db:
            rows = db.execute(
                self.j.sql(
                    "SELECT body FROM qd_mock_events_v1 WHERE run=? ORDER BY seq DESC LIMIT ?"
                ),
                (self.key, n),
            ).fetchall()
        return [json.loads(x[0]) for x in reversed(rows)]

    def commit(self, d, events):
        with self.j.connection() as db:
            if self.revision == 0:
                db.execute(
                    self.j.sql("INSERT INTO qd_mock_v1 VALUES (?,1,?)"),
                    (self.key, encode(d)),
                )
            else:
                c = db.execute(
                    self.j.sql(
                        "UPDATE qd_mock_v1 SET revision=revision+1,body=? WHERE run=? AND revision=?"
                    ),
                    (encode(d), self.key, self.revision),
                )
                if c.rowcount != 1:
                    raise RuntimeError("Another gateway owns this ledger")
            with_cursor = db.cursor()
            if events:
                with_cursor.executemany(
                    self.j.sql("INSERT INTO qd_mock_events_v1 VALUES (?,?,?)"),
                    [(self.key, x["idx"], encode(x)) for x in events],
                )
        self.revision += 1


def notify(events):
    url = os.getenv("QD_MOCK_DISCORD")
    if not url:
        return
    from discord_monitor import webhook_url, post_message

    lines = []
    for e in events:
        if e["event"] in (
            "ACKNOWLEDGED",
            "PREPARED",
            "WORKING",
            "MARK",
            "RECEIPT",
            "VERIFIED",
        ):
            continue
        lines.append(
            f"{e['idx']} · {e['event']} {e['account']} {e.get('code', '')} {e.get('reason', '')}"[
                :140
            ]
        )
    if lines:
        post_message(webhook_url(url), "MOCK EXECUTION\n" + "\n".join(lines)[:1850])

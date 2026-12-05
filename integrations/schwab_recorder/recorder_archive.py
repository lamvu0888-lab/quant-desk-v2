"""Verified recorder backups and session exports. Never reads the authorization database."""

import argparse
from contextlib import closing
from datetime import date
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from urllib.parse import quote

from recorder_history import bounds, open_db
from recorder_ops import backup

ROOT = Path(__file__).resolve().parent
DATABASES = ("market-history.sqlite3", "schwab-dom.sqlite3", "schwab-es-top.sqlite3")


def verify(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("pragma integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Database failed integrity check")


def restore(source, destination):
    """Build in a staging directory so partial restores can never become active."""
    source, destination = Path(source), Path(destination)
    if destination.exists():
        raise ValueError("Choose a new destination directory")
    hashes = json.loads((source / "checksums.json").read_text())
    if not hashes or set(hashes) - set(DATABASES):
        raise ValueError("Invalid market-data manifest")
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=destination.parent))
    try:
        for name, digest in hashes.items():
            data = stage / name
            with (
                gzip.open(source / (name + ".gz"), "rb") as src,
                data.open("xb") as dst,
            ):
                shutil.copyfileobj(src, dst)
            with data.open("rb") as src:
                if hashlib.file_digest(src, "sha256").hexdigest() != digest:
                    raise ValueError("Backup checksum mismatch")
            verify(data)
        stage.rename(destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def export(folder, destination, day):
    """Write partitioned, compressed Parquet in chunks; publish only a complete verified export."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    date.fromisoformat(day)
    folder, destination = Path(folder), Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / ("trading_date=" + day)
    if target.exists():
        raise FileExistsError("Session export already exists")
    stage = Path(tempfile.mkdtemp(prefix=".export-", dir=destination))
    counts = {}

    def partition(db, table, sql, params, subdir):
        cursor = db.execute(sql, params)
        names = [c[0] for c in cursor.description]
        types = {
            r[1]: r[2].upper() for r in db.execute("pragma table_info(" + table + ")")
        }
        schema = pa.schema(
            [
                (
                    n,
                    {"TEXT": pa.string(), "REAL": pa.float64(), "INTEGER": pa.int64()}[
                        types[n]
                    ],
                )
                for n in names
            ]
        )
        count = 0
        path = stage / subdir / "part.parquet"
        while batch := cursor.fetchmany(4096):
            if not count:
                path.parent.mkdir(parents=True, exist_ok=True)
                writer = pq.ParquetWriter(path, schema, compression="zstd")
            try:
                writer.write_table(
                    pa.Table.from_pylist([dict(r) for r in batch], schema=schema)
                )
            except BaseException:
                writer.close()
                raise
            count += len(batch)
        if count:
            writer.close()
            if pq.ParquetFile(path).metadata.num_rows != count:
                raise ValueError("Export row-count mismatch")
            counts[str(path.relative_to(stage))] = count

    def part(table, symbol, contract):
        return (
            Path("session=full")
            / ("type=" + table)
            / ("symbol=" + quote(symbol, safe=""))
            / ("contract=" + quote(contract or "unidentified", safe=""))
        )

    try:
        with closing(open_db(folder / DATABASES[0])) as db:
            db.execute("begin")
            for table in ("raw", "minutes", "profile"):
                for symbol, contract in db.execute(
                    f"select distinct symbol,contract from {table} where day=?", (day,)
                ):
                    partition(
                        db,
                        table,
                        f"select * from {table} where day=? and symbol=? and contract=? order by rowid",
                        (day, symbol, contract),
                        part(table, symbol, contract),
                    )
            a, b = bounds(day, "full")
            partition(
                db,
                "gaps",
                "select * from gaps where stamp>=? and stamp<?",
                (a, b),
                Path("session=full/type=gaps"),
            )
        for name in DATABASES[1:]:
            if not (folder / name).exists():
                continue
            with closing(open_db(folder / name)) as db:
                db.execute("begin")
                for (symbol,) in db.execute(
                    "select distinct symbol from liquidity where start<? and last>=?",
                    (b, a),
                ):
                    partition(
                        db,
                        "liquidity",
                        "select * from liquidity where symbol=? and start<? and last>=?",
                        (symbol, b, a),
                        part("liquidity", symbol, symbol),
                    )
        if not counts:
            raise ValueError("No recorded rows for requested day")
        (stage / "rows.json").write_text(json.dumps(counts, indent=2))
        stage.rename(target)
        return target
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def thin_archived_raw(folder, archive, day):
    """Remove immutable raw rows only after matching every archived record to SQLite."""
    import pyarrow.parquet as pq

    path = Path(archive) / ("trading_date=" + day)
    if not (path / "rows.json").is_file():
        raise ValueError("Archive incomplete")
    source = Path(folder) / DATABASES[0]

    def digest(rows):
        h = hashlib.sha256()
        count = 0
        for row in rows:
            h.update(
                json.dumps(
                    dict(row), sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode()
            )
            h.update(b"\n")
            count += 1
        return count, h.digest()

    # Immutable IDs permit a high-water mark. A late arrival has a newer ID and survives.
    with closing(open_db(source)) as db:
        db.execute("begin")
        limit = db.execute("select max(id) from raw where day=?", (day,)).fetchone()[0]
        if not limit:
            return
        for sym, contract in db.execute(
            "select distinct symbol,contract from raw where day=?", (day,)
        ):
            file = (
                path
                / "session=full/type=raw"
                / ("symbol=" + quote(sym, safe=""))
                / ("contract=" + quote(contract or "unidentified", safe=""))
                / "part.parquet"
            )
            archived = (
                row
                for batch in pq.ParquetFile(file).iter_batches(batch_size=4096)
                for row in batch.to_pylist()
            )
            if digest(archived) != digest(
                db.execute(
                    "select * from raw where day=? and symbol=? and contract=? order by id",
                    (day, sym, contract),
                )
            ):
                raise ValueError(
                    "Archive differs from live history. Raw data retained."
                )
    # Short commits let the live writer make progress between retention batches.
    with closing(open_db(source)) as db:
        while True:
            with db:
                n = db.execute(
                    "delete from raw where id in (select id from raw where day=? and id<=? limit 500)",
                    (day, limit),
                ).rowcount
            if n < 500:
                break


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--folder", type=Path, default=ROOT / "monitor_data" / "runtime"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check")
    actions.add_parser("test-discord")
    actions.add_parser("sessions")
    for name in ("backup", "export", "test-backup-dir"):
        sub = actions.add_parser(name)
        sub.add_argument("destination", type=Path)
        if name == "export":
            sub.add_argument("day")
    sub = actions.add_parser("restore")
    sub.add_argument("source", type=Path)
    sub.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.action == "test-discord":
        from urllib.request import Request, urlopen

        hook = os.getenv("QD_RECORDER_DISCORD_WEBHOOK")
        if not hook:
            parser.exit(2, "Configure QD_RECORDER_DISCORD_WEBHOOK first.\n")
        try:
            with urlopen(
                Request(
                    hook,
                    data=json.dumps(
                        {"content": "Quant Desk recorder test from this host"}
                    ).encode(),
                    headers={"Content-Type": "application/json"},
                ),
                timeout=5,
            ):
                pass
        except Exception as exc:
            parser.exit(1, "Discord test failed: " + type(exc).__name__ + "\n")
        print("Discord test delivered")
    elif args.action == "backup":
        print(backup(args.folder, args.destination))
    elif args.action == "restore":
        restore(args.source, args.destination)
    elif args.action == "export":
        print(export(args.folder, args.destination, args.day))
    elif args.action == "check":
        for name in DATABASES:
            if (args.folder / name).exists():
                verify(args.folder / name)
                print(name, "OK")
    elif args.action == "test-backup-dir":
        with tempfile.NamedTemporaryFile(dir=args.destination) as tmp:
            tmp.write(b"Quant Desk")
            tmp.flush()
            os.fsync(tmp.fileno())
        print("Destination writable")
    else:
        with closing(open_db(args.folder / DATABASES[0])) as db:
            for row in db.execute(
                "select day,symbol,contract,count(*) from minutes group by day,symbol,contract order by day desc"
            ):
                print(*row)

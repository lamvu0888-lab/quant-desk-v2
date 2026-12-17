"""Optional local or mounted research archive. No network, cleanup or operational writes."""

from pathlib import Path
from datetime import date
from tempfile import TemporaryDirectory
import json
import os
import re

from .store import digest, encode, stamp, save
from .execution import compare

KINDS = {
    "bars",
    "quote",
    "flow",
    "gamma",
    "depth",
    "profile",
    "breadth",
    "sector",
    "darkpool",
    "cvd",
    "levels",
    "rates",
    "events",
}
TIMEFRAMES = (1, 3, 5, 15)


def partition(root, kind, symbol, day):
    if kind not in KINDS or not re.fullmatch("[A-Z0-9.]{1,15}", symbol) or symbol.startswith("."):
        raise ValueError("Invalid partition")
    return Path(root) / "qd_research_v1" / kind / symbol / date.fromisoformat(day).isoformat()


def write(root, kind, symbol, day, events):
    """Immutable content-addressed Parquet. Preserve effective and availability clocks."""
    import duckdb

    folder = partition(root, kind, symbol, day)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    rows = {}
    for e in events:
        if (
            e["symbol"] != symbol
            or not e.get("source")
            or any(e.get(k) for k in ("synthetic", "sandbox", "preview"))
        ):
            raise ValueError("Unverified source")
        if re.search(
            r"(apikey|api_key|authorization|bearer |access_token|password|secret|://)", encode(e), re.I
        ):
            raise ValueError("Non-market payload")
        at, available = stamp(e["time"]), stamp(e["received"])
        if at > available or e["session"] != day:
            raise ValueError("Invalid availability or session")
        if kind == "bars" and (e["interval"] not in TIMEFRAMES or e.get("closed") is not True):
            raise ValueError("Need completed bars marked at close")
        key = digest(e)
        rows[key] = [key, at.isoformat(), available.isoformat(), e["source"], encode(e)]
    if not rows:
        raise ValueError("No observations")
    target = folder / (digest(sorted(rows)) + ".parquet")
    if target.exists():
        return target
    with TemporaryDirectory(dir=folder) as tmp, duckdb.connect(config={"threads": 1}) as db:
        db.execute(
            "CREATE TABLE tape(id VARCHAR, effective VARCHAR, available VARCHAR, source VARCHAR, body VARCHAR)"
        )
        db.executemany("INSERT INTO tape VALUES(?,?,?,?,?)", list(rows.values()))
        file = Path(tmp) / "tape.parquet"
        db.execute(
            "COPY (SELECT * FROM tape ORDER BY available,id) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)",
            [str(file)],
        )
        try:
            os.link(file, target)
        except FileExistsError:
            pass
    return target


def read(root, kind, symbol, day, asof):
    import duckdb

    files = sorted(str(p) for p in partition(root, kind, symbol, day).glob("*.parquet"))
    if not files:
        return []
    with duckdb.connect(config={"threads": 1}) as db:
        rows = db.execute(
            """SELECT DISTINCT available,id,body FROM read_parquet(?)
             WHERE available::TIMESTAMPTZ<=? ORDER BY available,id""",
            [files, stamp(asof)],
        ).fetchall()
    result = []
    for _, key, raw in rows:
        event = json.loads(raw)
        if digest(event) != key or event["session"] != day or event["symbol"] != symbol:
            raise ValueError("Provenance mismatch")
        result.append(event)
    return result


def option_run(j, root, day, intent, candidates, asof):
    symbol = intent["symbol"]
    events = read(root, "quote", symbol, day, asof)
    rows = list(compare(intent, candidates, events))
    save(
        j,
        "option_experiment",
        day,
        symbol,
        dict(
            version="execution.1",
            input_hash=digest(events),
            intent=intent,
            candidates=candidates,
            cutoff=stamp(asof).isoformat(),
            results=rows,
        ),
    )
    return rows

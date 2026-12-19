"""Opt-in, local-only research snapshots from sanitized Executor diagnostics.

    python -m execution_lab.executor_learning reads.json [--journal executor-research.sqlite3]

The input is untrusted. Reports are descriptive and have no path to trading controls.
"""
import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from backtest_lab.metrics import group
from backtest_lab.store import encode, migrate, save
from market_session import ET
from research_journal import Journal

from .research import distribution

KIND = "executor_workflow_v1"
_APP_ID = 0x51445746  # QDWF. Only write a dedicated, explicitly selected SQLite file.
_MAX_BYTES = 2_000_000
_TAGS = {
    "kind": {"demo", "paper"},
    "platform": {"local", "tradovate", "vanquish"},
    "intent": {"entry", "exit"},
    "outcome": {"match", "mismatch", "expired", "invalid", "duplicate", "error", "blocked", "cancelled"},
    "reason": {"selector", "price", "expired", "contract", "layout", "disconnect", "account", "duplicate", "other"},
}
_TIMES = ("created", "arrival", "start", "sent", "search", "match", "quote",
          "prepared", "verified", "confirmed", "origin")
_FLAGS = {"failed", "recovered"}
_ALLOWED = set(_TAGS) | set(_TIMES) | _FLAGS | {"duplicates"}
_INTERVALS = {
    "paper_origin_to_open": ("origin", "created"),
    "created_to_gateway": ("created", "sent"),
    "gateway_to_arrival": ("sent", "arrival"),
    "arrival_to_start": ("arrival", "start"),
    "start_to_search": ("start", "search"),
    "search_to_match": ("search", "match"),
    "arrival_to_match": ("arrival", "match"),
    "start_to_quote": ("start", "quote"),
    "quote_to_match": ("quote", "match"),
    "match_to_prepared": ("match", "prepared"),
    "prepared_to_verified": ("prepared", "verified"),
    "verified_to_confirmed": ("verified", "confirmed"),
}
_ADVICE = {
    "selector": "Check the saved selector against its original control before re-verification.",
    "layout": "Inspect pane headings, expiration groups and strike identity after any layout change.",
    "contract": "Verify the contract root, expiry, strike and right against the displayed chain.",
    "expired": "Compare upstream wait, gateway delay and panel processing before changing any timing rule.",
    "price": "Compare the signal limit with the displayed bid and ask. Preserve the original limit.",
    "disconnect": "Check the gateway connection and reconnect history.",
    "duplicate": "Review repeated deliveries across panel reloads and gateway reconnects.",
    "account": "Check the active context manually. Keep routing locked.",
}


def _check(ok):
    if not ok:
        raise ValueError("Unsupported workflow export or local research destination")


def _unique(pairs):
    obj = dict(pairs)
    _check(len(obj) == len(pairs))
    return obj


def _row(item):
    _check(isinstance(item, dict) and item.keys() <= _ALLOWED)
    row = {key: value for key, value in item.items() if value is not None}
    _check("kind" in row and ("platform" in row or row["kind"] == "paper"))
    for key, value in row.items():
        if key in _TAGS:
            _check(isinstance(value, str) and value in _TAGS[key])
        elif key in _TIMES:
            # Bounded Unix milliseconds. In particular, reject bool and seconds.
            _check(type(value) is int and 946684800000 <= value < 4102444800000)
        elif key in _FLAGS:
            _check(type(value) is bool)
        else:
            _check(type(value) is int and 0 <= value <= 2**31-1)
    # The worker can observe an arrival without a panel ever claiming it.
    row.setdefault("platform", "unassigned")
    stamp = next((row[k] for k in _TIMES if k in row), None)
    row["day"] = datetime.fromtimestamp(stamp / 1000, ET).date().isoformat() if stamp else "undated"
    return row


def _path(path, suffix):
    path = Path(path)
    _check(path.suffix.lower() == suffix and not str(path).startswith(("//", "\\\\")))
    _check(not path.is_symlink() and (not path.exists() or path.is_file()))
    return path


def _read(path):
    with _path(path, ".json").open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    _check(len(raw) <= _MAX_BYTES)
    try:
        packet = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("Invalid workflow export") from None
    _check(isinstance(packet, dict) and packet.keys() == {"schema", "version", "rows"})
    _check(packet["schema"] == "qd-workflow-1" and packet["version"] in ("2.3.0", "2.3.1", "2.3.2", "2.3.3", "2.4.0"))
    _check(isinstance(packet["rows"], list) and len(packet["rows"]) <= 5000)
    return [_row(row) for row in packet["rows"]]


def _rate(yes, total):
    return {"n": total, "rate": round(yes / total, 6) if total else None}


def _report(day, kind, platform, items):
    outcomes = Counter(r.get("outcome", "unobserved") for r in items)
    reasons = Counter(r["reason"] for r in items if "reason" in r)
    duplicates = sum(r.get("duplicates", 0) for r in items)
    flags = [r["failed"] for r in items if "failed" in r]
    recovered = sum(r.get("recovered", False) for r in items)
    unresolved = sum(r.get("reason") == "selector" and not r.get("recovered") for r in items)
    rates = {
        "match": _rate(outcomes["match"], outcomes["match"] + outcomes["mismatch"]),
        "failed": _rate(sum(flags), len(flags)),
        "recovery": _rate(recovered, recovered + unresolved),
    }
    latency, negative = {}, Counter()
    for name, (before, after) in _INTERVALS.items():
        values = []
        for r in items:
            if name == "paper_origin_to_open" and (kind != "paper" or r.get("intent") != "entry"):
                continue
            if before not in r or after not in r:
                continue
            delta = r[after] - r[before]
            if delta < 0:
                negative[name] += 1
            else:
                values.append(delta)
        latency[name] = distribution(values) or {"n": 0}

    advice = [text for key, text in _ADVICE.items() if reasons[key] or
              (key == "duplicate" and (duplicates or outcomes["duplicate"])) or
              (key == "expired" and outcomes["expired"]) or
              (key == "contract" and outcomes["mismatch"])]
    if negative:
        advice.append("Check clock alignment and event ordering before comparing negative intervals.")
    if latency["search_to_match"].get("p95", 0) >= 1000:
        advice.append("Review slow chain reads and redundant navigation on the affected layout.")
    if latency["gateway_to_arrival"].get("p95", 0) >= 1000:
        advice.append("Separate gateway persistence delay from transport with independent timestamps.")
    return dict(kind=kind, platform=platform, day=day, rows=len(items),
                outcomes=dict(outcomes), reasons=dict(reasons), duplicates=duplicates,
                rates=rates, latency_ms=latency, negative_intervals=dict(negative),
                recommendation=" ".join(advice) or "Collect comparable observations before tuning.")


def _journal(path):
    path = _path(path, ".sqlite3")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    _check(path.stat().st_nlink == 1)
    fresh = path.stat().st_size == 0
    journal = Journal(path=path, dsn="", initialize=False)
    with journal.connection() as db:
        if fresh:
            db.execute(f"PRAGMA application_id={_APP_ID}")
        _check(db.execute("PRAGMA application_id").fetchone()[0] == _APP_ID)
    migrate(journal)
    return journal


def learn(export_path, journal_path=None):
    """Validate the entire batch before opening any output. Store aggregate snapshots only."""
    groups = group(_read(export_path), ["day", "kind", "platform"])
    reports = [_report(*key, items) for key, items in sorted(groups.items())]
    inserted = 0
    if journal_path is not None and reports:
        journal = _journal(journal_path)
        for report in reports:
            scope = (report["kind"] + "/" + report["platform"]).upper()
            # Stable aggregate content deduplicates imports even if rows were reordered.
            inserted += save(journal, KIND, report["day"], scope, report)
    return {"reports": reports, "inserted": inserted}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Summarize sanitized Executor reads locally.")
    parser.add_argument("export", help="Local qd-workflow-1 JSON file")
    parser.add_argument("--journal", help="Dedicated local Executor research SQLite file (.sqlite3)")
    args = parser.parse_args(argv)
    try:
        print(encode(learn(args.export, args.journal)))
    except (OSError, ValueError, sqlite3.Error):
        print("Check the diagnostics export and dedicated local research journal.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

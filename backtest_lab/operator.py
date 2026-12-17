"""Private operator commands. Never send prompts or run vendor code."""

import argparse
import json
import os
from pathlib import Path

from research_journal import Journal
from .catalog import inventory
from .store import fetch, encode, migrate, stamp, eastern
from .vendor import SYMBOLS, import_detail


def compare_runs(vendor, native, paper):
    """Only exact identity. Never turn a nearby or date-only match into verified parity."""

    def key(row):
        try:
            return (
                row["symbol"],
                row["strategy"],
                row["version"],
                stamp(row["entry"]),
                row["side"],
                row["contract"],
            )
        except (KeyError, ValueError, TypeError):
            return None

    indexed = {}
    for origin, records in (("vendor", vendor), ("native", native), ("paper", paper)):
        for row in records:
            k = key(row)
            if not k or not all(k):
                yield dict(origin=origin, reason="Missing timestamp, direction, contract or version", row=row)
                continue
            indexed.setdefault(k, {}).setdefault(origin, []).append(row)
    for k, sources in indexed.items():
        missing = sorted({"vendor", "native", "paper"} - sources.keys())
        reason = "Missing " + ", ".join(missing) if missing else "Matched entry only"
        if any(len(v) != 1 for v in sources.values()):
            reason = "Ambiguous match"
        yield dict(
            symbol=k[0],
            strategy=k[1],
            version=k[2],
            entry=eastern(k[3]),
            side=k[4],
            contract=k[5],
            reason=reason,
            records=sources,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "task", choices=["inventory", "prompt", "runs", "import", "report", "compare", "archive", "option-run"]
    )
    parser.add_argument("--symbol", choices=SYMBOLS)
    parser.add_argument("--day")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--kind")
    args = parser.parse_args()
    if args.task == "inventory":
        print(encode(inventory()))
        return
    if args.task == "archive":
        from .archive import write

        print(
            write(
                os.environ["QD_RESEARCH_ROOT"],
                args.kind,
                args.symbol,
                args.day,
                (json.loads(x) for x in args.input.read_text().splitlines()),
            )
        )
        return
    if args.task == "compare":
        print(encode(list(compare_runs(**json.loads(args.input.read_text())))))
        return
    j = Journal(initialize=False)
    if args.task == "option-run":
        from .archive import option_run

        migrate(j)
        print(
            encode(option_run(j, os.environ["QD_RESEARCH_ROOT"], args.day, **json.loads(args.input.read_text())))
        )
        return
    if args.task == "import":
        ids = {x["body"]["id"]: x for x in fetch(j, "prompt", limit=1000)}
        print(import_detail(j, json.loads(args.input.read_text()), ids))
        return
    key = {"prompt": "prompt", "runs": "vendor_run", "report": args.kind or "daily"}[args.task]
    if key not in {
        "prompt",
        "vendor_run",
        "daily",
        "week",
        "month",
        "study",
        "audit",
        "option_experiment",
        "evaluations",
    }:
        parser.error("Unsupported report")
    for x in fetch(j, key, args.day, args.symbol):
        print(x["body"]["text"] if key == "prompt" else encode(x))


if __name__ == "__main__":
    main()

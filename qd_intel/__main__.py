"""One-shot shadow worker. Supply one data source. No daemon, automatic deployment or trade path."""
import os
for variable in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS"):
    if __name__=="__main__":
        os.environ[variable]="1"

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from . import LIMIT, SYMBOLS


def publish(data,path):
    body = json.dumps(data,allow_nan=False,separators=(",",":")).encode()
    if len(body)>LIMIT:
        raise ValueError("snapshot too large")
    path = Path(path)
    if path.suffix!=".json":
        raise ValueError("output must be JSON")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(body)
    try:
        os.replace(f.name,path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sqlite",type=Path)
    source.add_argument("--postgres",action="store_true")
    source.add_argument("--orb",type=Path)
    source.add_argument("--replay",type=Path)
    parser.add_argument("--days",nargs="+")
    parser.add_argument("--symbols",choices=SYMBOLS,nargs="+",default=SYMBOLS)
    parser.add_argument("--optional",nargs="+",choices=("lstm","transformer","lightgbm","xgboost","isolation"),default=[])
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    for src in (args.sqlite,args.orb,args.replay):
        if src and src.resolve()==args.out.resolve():
            parser.error("source cannot be output")
    from .report import report
    from .archive import load_day,reader
    from market_session import rth_bounds
    now = datetime.now(timezone.utc)
    archive,books = [],[]
    if args.orb:
        if args.orb.stat().st_size>8_000_000:
            parser.error("ORB input too large")
        with args.orb.open(encoding="utf-8-sig") as f:
            books = list(csv.DictReader(f))
        if any(b["symbol"] not in SYMBOLS or rth_bounds(b["day"])[1]>now for b in books):
            parser.error("unsupported symbol or unfinished session")
        source = "Historical ORB replay · reported R"
    elif args.replay:
        if args.replay.stat().st_size>64_000_000:
            parser.error("replay input too large")
        archive = json.loads(args.replay.read_text(encoding="utf-8"))
        if len(archive)>250:
            parser.error("too many sessions")
        for row in archive:
            start,end = rth_bounds(row["day"])
            if end>now or row["symbol"] not in SYMBOLS:
                parser.error("unsupported or unfinished session")
            row.update(start=start.timestamp(),end=end.timestamp())
        source = "User-supplied offline replay · unverified"
    else:
        from research_schedule import research_allowed
        if not args.days or len(args.days)>45 or (args.postgres and len(args.days)>1):
            parser.error("supply 1–45 dates for SQLite, exactly one for remote")
        for day in args.days:
            for symbol in args.symbols:
                if args.postgres and not research_allowed(datetime.now(timezone.utc)):
                    parser.error("remote reads deferred during trading")
                with reader(args.sqlite) as conn:
                    archive.append(load_day(conn,symbol,day,now.timestamp()))
        source = "Completed journal replay"
    publish(report(archive,books,args.optional,source),args.out)


if __name__=="__main__":
    main()

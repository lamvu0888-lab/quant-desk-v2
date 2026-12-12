"""Export private, immutable observations. All database connections are read-only."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path

from market_session import rth_bounds
from tradytics_shared import SharedCache, _dump

UTC = timezone.utc


def _record(path, rows):
    digest = sha256()
    count = 0
    with path.open("xb") as stream:
        for row in rows:
            data = (_dump(row) + "\n").encode()
            stream.write(data)
            digest.update(data)
            count += 1
    return {"sha256": digest.hexdigest(), "records": count}


def journal_rows(db, day):
    with db.transaction() as sql:
        for ident, kind, scope, symbol, origin, payload in sql(
            """SELECT id,kind,scope,symbol,origin,payload FROM qd25_observation
                WHERE scope=? AND kind IN ('v3_scan','paper_cash_history')
                AND symbol IN ('SPX','SPY','QQQ') ORDER BY origin,id""", (str(day),)
        ):
            value = json.loads(payload)
            if kind == "v3_scan":
                value = {k: value[k] for k in ("signal", "received", "scope", "source", "preview",
                                               "synthetic", "sandbox", "demo") if k in value}
            yield dict(id=ident, kind=kind, scope=scope, symbol=symbol, origin=origin, payload=value)


def _summary(values):
    values = sorted(values)
    return {"count": len(values), **{f"p{p}": values[ceil(len(values)*p/100)-1] for p in (50, 95, 99)}}


def _comparison(event, name):
    # Compare the two SPX REST queries only for the exact same model time.
    from dealer_integrity import same_day_sample, validate_exposure
    from tradytics_feed import Feed, Snapshot
    from terminal_data import numeric, positive, time_or_none
    from types import SimpleNamespace
    from market_session import ET
    at = time_or_none(event.get("received_at"))
    data, meta = event.get("data"), event.get("meta", {})
    if not at or not isinstance(data, dict) or not isinstance(meta, dict):
        return None
    session = at.astimezone(ET).date()
    ctx = SimpleNamespace(ticker="SPX", now=at, session=session)
    if (not same_day_sample(data, meta, event)
            or data.get("symbol") != "SPX" or not time_or_none(data.get("spot_at"))
            or not positive(data.get("spot")) or numeric(data.get("total")) is None
            or name == "gamma_0dte" and data.get("view") != "strikes"
            or name == "exposure" and data.get("dte", 0) != 0
            or not isinstance(data.get("levels"), dict) or not data.get("rows")):
        return None
    _, issue = validate_exposure(ctx, "gamma", str(session), Feed(Snapshot(data, meta, at)), max_age=60)
    if issue:
        return None
    strikes = [(positive(r.get("strike")), numeric(r.get("net"))) for r in data["rows"]]
    if any(None in row for row in strikes):
        return None
    walls = [numeric(data["levels"].get(k)) for k in ("call_wall", "put_wall", "flip")]
    signature = (time_or_none(data["spot_at"]).isoformat(), positive(data["spot"]), numeric(data["total"]),
                 walls, sorted(strikes))
    return time_or_none(data["time"]), sha256(_dump(signature).encode()).hexdigest()


def samples(cache, bounds, timing):
    status, latencies = Counter(), defaultdict(list)
    versions = defaultdict(lambda: defaultdict(set))
    with cache.transaction() as sql:
        for name, result, payload in sql(
            """SELECT name,result,sample FROM qd_td_samples
                WHERE namespace=? AND received_at>=? AND received_at<? ORDER BY received_at,id""",
            (cache.namespace, *(t.isoformat(timespec="microseconds") for t in bounds))
        ):
            status[f"{name}/{result}"] += 1
            event = json.loads(payload)
            ms = event.get("meta", {}).get("http_ms")
            if isinstance(ms, (int, float)) and ms >= 0:
                latencies[name].append(ms)
            if name in ("gamma_0dte", "exposure") and result == "OK" and "data" in event:
                if pair := _comparison(event, name):
                    versions[pair[0]][name].add(pair[1])
            if name in ("gamma_0dte", "dealer_stream") and result == "OK" and "data" in event:
                yield event
    paired = [v for v in versions.values() if len(v) == 2]
    timing["rest_parity"] = dict(paired_runs=len(paired), unpaired_runs=len(versions)-len(paired),
                                 exact_matches=sum(len(a["gamma_0dte"] | a["exposure"]) == 1 for a in paired))
    timing.update(status_counts=dict(status), http_ms={k: _summary(v) for k,v in latencies.items()})


def export(cache, day, directory):
    bounds = rth_bounds(day)
    if not bounds or datetime.now(UTC) < bounds[1]:
        raise ValueError("Choose a completed regular session.")
    target = Path(directory).resolve()
    if target.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("Choose a private directory outside the repository.")
    target.mkdir(mode=0o700, parents=False, exist_ok=False)
    manifest = {"session": str(day), "created_at": datetime.now(UTC).isoformat(), "files": {}}
    journal = SharedCache("read-only", dsn=os.getenv("QD_REPLAY_DSN", ""), path=os.getenv("QD_REPLAY_PATH", ""))
    manifest["files"]["scans.jsonl"] = _record(target/"scans.jsonl", journal_rows(journal, day))
    manifest["files"]["gamma.jsonl"] = _record(target/"gamma.jsonl", samples(cache, bounds, manifest))
    # Written last. An incomplete directory has no valid manifest.
    with (target/"manifest.json").open("x", encoding="utf-8") as output:
        json.dump(manifest, output, allow_nan=False, indent=2)

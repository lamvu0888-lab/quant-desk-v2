"""Separate opt-in Tradytics collector. No broker, journal writes, AI or trade hooks."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone, timedelta
import json
import os
import time

from market_session import rth_bounds, ET
from tradytics_bridge import sources
from tradytics_feed import FeedError, TradyticsClient
from tradytics_shared import SharedCache, ADVISORY, SYMBOLS, fingerprint

UTC = timezone.utc


def schedule(*, advisory=False, compare=False):
    """Clock-aligned polls. The same worker request may already satisfy a slot."""
    for symbol in SYMBOLS:
        req = sources(symbol)
        for interval, seconds in (("1m", 60), ("5m", 300)):
            yield seconds, "timeline", {"symbol": symbol, "interval": interval}
        yield 30 if symbol == "SPX" else 300, *req["dealer"]
        yield 30, *req["flow"]
        if "darkpool" in req:
            yield 300, *req["darkpool"]
    if compare:
        yield 30, "exposure", dict(symbol="SPX", greek="gamma", by="strike", dte=0)
    if advisory:
        for name, params in ADVISORY.items():
            yield {"insights_market": 1800, "insights_movers": 900, "fund": 3600}[name], name, params


def due(now, last, **options):
    bounds = rth_bounds(now.astimezone(ET).date())
    if not bounds or not bounds[0] <= now < bounds[1]:
        return
    for seconds, name, params in schedule(**options):
        key = fingerprint(name, params)
        slot = int(now.timestamp()) // seconds
        if last.get(key) == slot:
            continue
        last[key] = slot
        yield name, params


def read(client, name, params, *, probe=False):
    """Only allowlisted metadata reaches stdout, even on provider exceptions."""
    t0 = time.monotonic()
    output = {"route": name, "symbol": params.get("symbol"), "interval": params.get("interval")}
    try:
        snap = client.get(name, **params)
        receipt = snap.received_at
        output.update(status="OK", received_at=receipt.isoformat(), shared=bool(snap.meta.get("shared_hit")),
                      http_ms=snap.meta.get("http_ms"))
        if probe:
            output["shape"] = type(snap.data).__name__
            output["count"] = len(snap.data) if isinstance(snap.data, list) else None
            output["quota_left"] = client.budget()["vendor_day_remaining"]
            if isinstance(snap.data, dict):
                output["fields_present"] = [k for k in ("symbol","date","time","spot_at","unit","total",
                    "levels","rows","sections","events","title","positions","heartbeat_ms","replay_supported",
                    "plan_limits") if k in snap.data]
    except FeedError as err:
        output.update(status=err.status, retry_seconds=round(err.retry_seconds, 2))
    except Exception:
        output["status"] = "ERROR"
    output["wall_ms"] = round(1000 * (time.monotonic() - t0), 2)
    return output


def collect(client, once, **options):
    last, pending = {}, {}
    with ThreadPoolExecutor(3) as fast, ThreadPoolExecutor(4) as normal:
        while True:
            for key, future in list(pending.items()):
                if future.done() or once:
                    result = future.result()
                    if once or result["status"] != "OK":
                        print(json.dumps(result), flush=True)
                    del pending[key]
            if once and last:
                return
            for name, params in due(datetime.now(UTC), last, **options):
                key = fingerprint(name, params)
                if key not in pending:
                    pool = fast if name in ("gamma_0dte", "timeline") else normal
                    pending[key] = pool.submit(read, client, name, params)
            if once and not last:
                print("Outside the regular session. No requests.")
                return
            if not once:
                time.sleep(1)


def probe(client):
    requests = [("channels", {}), ("files", {}), ("gamma_0dte", {"symbol": "SPX", "view": "strikes"}),
                ("exposure", {"symbol": "SPX", "greek": "gamma", "by": "strike", "dte": 0}),
                ("dark_flow", {"symbol": "SPY", "interval": "5m"}), *ADVISORY.items()]
    failures = 0
    for name, params in requests:
        result = read(client, name, params, probe=True)
        print(json.dumps(result))
        failures += result["status"] != "OK"
        if result["status"] in ("CHECK KEY", "COOLDOWN", "DAILY QUOTA", "KEY REQUIRED"):
            break
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "probe", "collect", "stream", "export", "purge"])
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--advisory", action="store_true")
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--directory")
    parser.add_argument("--retain-days", type=int)
    args = parser.parse_args()
    remote = args.command in ("probe", "collect", "stream")
    if remote and not args.online:
        parser.error("This command requires explicit --online authorization.")
    try:
        cache = SharedCache.from_env()
        if args.command == "init":
            return cache.initialize()
        if args.command == "export":
            from tradytics_export import export
            if not args.day or not args.directory:
                parser.error("Set --day YYYY-MM-DD and a new private --directory.")
            return export(cache, args.day, args.directory)
        if args.command == "purge":
            if not args.retain_days or args.retain_days < 1:
                parser.error("Provide an approved --retain-days value (at least 1).")
            return cache.purge(datetime.now(UTC) - timedelta(days=args.retain_days))
        key = os.getenv("TRADYTICS_API_KEY", "")
        if not key:
            parser.error("TRADYTICS_API_KEY required in the private runtime.")
        if args.command == "stream":
            from tradytics_stream import listen
            return listen(cache, key)
        client = TradyticsClient(key, "bearer", cache=cache)
        if args.command == "probe":
            return probe(client)
        return collect(client, args.once, advisory=args.advisory, compare=args.compare)
    except (Exception, KeyboardInterrupt) as exc:
        raise SystemExit(f"Collector stopped ({type(exc).__name__}). Check private configuration and access.") from None


if __name__ == "__main__":
    raise SystemExit(main())

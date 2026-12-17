"""Read-only vendor boundary. No private endpoint, prompt submission or code execution."""

import math
import re
import time
from datetime import timedelta

import requests

from market_session import ET, rth_bounds

from .store import digest, eastern, encode, fetch, save, stamp

BASE = "https://tradytics.com/api/public/v1/"
ROUTES = {
    "account/backtests",
    "files",
    "options/exposure",
    "options/exposure/0dte",
    "options/flow/timeline",
    "options/contracts",
    "options/flow",
    "options/flow/net",
    "options/exposure/profile",
    "options/exposure/changes",
    "options/exposure/history",
}
MARKER = re.compile(r"\bQD-[a-f0-9]{16}\b")
SYMBOLS = ("SPX", "SPY", "QQQ")


def safe_snapshot(data, symbol, requested, age=360):
    """Only accept same-session model runs and contemporaneous index spot."""
    try:
        when = stamp(data["time"])
        bounds = rth_bounds(requested.astimezone(ET).date())
        if not bounds or not bounds[0] <= when <= requested < bounds[1]:
            return False
        if data["symbol"] != symbol or data.get("date", str(bounds[0].date())) != str(bounds[0].date()):
            return False
        spot = stamp(data["spot_at"]) if data.get("spot_at") else when
        return (
            bounds[0] <= spot <= when
            and (requested - spot).total_seconds() <= age
            and data.get("greek", "gamma") == "gamma"
            and math.isfinite(float(data["total"]))
        )
    except (ValueError, KeyError, TypeError, OverflowError):
        return False


class Reader:
    def __init__(self, key, auth, get=requests.get, pause=time.sleep):
        self.key, self.auth, self.get, self.pause = key, auth, get, pause
        self.calls, self.limits, self.blocked = [], {}, False

    def read(self, route, **params):
        if route not in ROUTES and not re.fullmatch(r"account/backtests/[0-9]{1,20}", route):
            raise ValueError("Unsupported route")
        if not self.key or self.blocked or len(self.calls) >= 24:
            return None
        if self.calls:
            self.pause(1.5)
        headers = {"Accept": "application/json"}
        if self.auth == "bearer":
            headers["Authorization"] = "Bearer " + self.key
        else:
            params["apiKey"] = self.key
        record = {
            "route": route.split("/")[-1]
            if not route.startswith("account/")
            else ("account detail" if route.count("/") == 2 else "account list"),
            "symbol": params.get("symbol"),
            "status": "unavailable",
        }
        self.calls.append(record)
        try:
            r = self.get(BASE + route, params=params, headers=headers, timeout=(3, 6), allow_redirects=False)
            record["status"] = r.status_code
            for field in ("Limit", "Remaining", "Limit-Day", "Remaining-Day"):
                value = r.headers.get("X-RateLimit-" + field)
                if str(value).isdecimal():
                    self.limits[field] = int(value)
            self.blocked = (
                r.status_code in (401, 429)
                or self.limits.get("Remaining-Day", 50000) <= 10000
                or self.limits.get("Remaining", 300) <= 75
            )
            if r.status_code == 403:
                record["scope_denied"] = True
            if r.status_code != 200:
                return None
            body = r.json()
            data = body.get("data")
            if not isinstance(data, (list, dict)) or self.key in encode(data):
                return None
            if any(
                obj.get(flag)
                for obj in (body, body.get("meta") or {}, data if isinstance(data, dict) else {})
                for flag in ("synthetic", "sandbox", "stale", "delayed")
            ):
                return None
            if route.startswith("options/exposure") and isinstance(data, list):
                meta = body.get("meta") or {}
                data = {
                    "rows": data,
                    **{
                        k: body.get(k, meta.get(k))
                        for k in ("symbol", "total", "time", "levels", "spot_at", "date", "greek", "unit")
                        if k in body or k in meta
                    },
                }
            record["items"] = len(data) if isinstance(data, list) else None
            return data
        except Exception:
            # Never serialize transport errors, which can contain a credential-bearing URL.
            return None


def import_detail(j, detail, ids):
    """Only link by unambiguous exact prompt hash. Never retain conversations."""
    markers = set(
        MARKER.findall(
            str(detail.get("title", ""))
            + " "
            + " ".join(str(m.get("content", "")) for m in detail.get("messages", []) if m.get("role") == "user")
        )
    )
    if len(markers) != 1 or not markers.issubset(ids):
        return 0
    ident = next(iter(markers))
    n = 0
    for run in detail.get("runs") or []:
        if not isinstance(run, dict) or not run.get("run_id") or not isinstance(run.get("stats"), dict):
            continue
        payload = {
            k: run[k]
            for k in (
                "run_id",
                "spec",
                "stats",
                "round_trips",
                "equity",
                "code",
                "strategy_code",
                "summary",
                "name",
            )
            if k in run
        }
        if re.search(r"api[_-]?key[\"' ]*[:=]|authorization[\"' ]*:|bearer\s", encode(payload), re.I):
            continue
        payload.update(prompt=ident, parity="Unverified", source_id=detail["id"])
        n += save(j, "vendor_run", ids[ident]["day"], ids[ident]["symbol"], payload)
    return n


def sync(j, day, client):
    """One bounded pass per completed session. Back off to next scheduled pass on failure."""
    day = str(day)
    if not save(j, "sync_start", day, "ALL", {}, key="v1"):
        return
    requests = {x["body"]["id"]: x for x in fetch(j, "prompt", limit=1000)}
    report = {"ai_quota": None, "imports": 0, "gamma": []}
    try:
        listing = client.read("account/backtests", limit=200)
        if isinstance(listing, dict):
            listing = listing.get("backtests")
        if isinstance(listing, list):
            report["available"] = len(listing)
            known = {x["body"]["ref"] for x in fetch(j, "checked", limit=1000)}
            todo = []
            for row in listing:
                ref = digest([row.get("id"), row.get("updated_at")])
                if ref not in known and str(row.get("id")).isdecimal():
                    todo.append((not bool(MARKER.search(str(row.get("title")))), ref, row))
            for _, ref, row in sorted(todo, key=lambda x: x[0])[:4]:
                detail = client.read("account/backtests/" + str(row["id"]))
                if isinstance(detail, dict) and str(detail.get("id")) == str(row["id"]):
                    runs = detail.get("runs") or []
                    report.setdefault("detail_fields", []).append(
                        sorted(
                            {
                                k
                                for run in runs
                                for k in run
                                if k
                                in {"stats", "equity", "round_trips", "code", "strategy_code", "spec", "run_id"}
                            }
                        )
                    )
                    report["imports"] += import_detail(j, detail, requests)
                    if row.get("updated_at"):
                        save(j, "checked", day, "ALL", {"ref": ref})
        files = client.read("files")
        if isinstance(files, dict):
            files = files.get("datasets")
        if isinstance(files, list):
            report["datasets"] = [
                {
                    k: f[k]
                    for k in (
                        "dataset",
                        "name",
                        "id",
                        "earliest",
                        "latest",
                        "scope",
                        "start_date",
                        "end_date",
                        "first_date",
                        "last_date",
                        "cadence",
                        "file_count",
                    )
                    if k in f
                }
                for f in files
                if isinstance(f, dict)
            ]
        opened, closed = rth_bounds(day)
        for symbol in SYMBOLS:
            timeline = client.read("options/flow/timeline", symbol=symbol, date=day, interval="1m")
            if isinstance(timeline, dict):
                timeline = timeline.get("points")
            if isinstance(timeline, list):
                points = [
                    {
                        k: p.get(k)
                        for k in ("time", "net_premium_usd", "call_premium_usd", "put_premium_usd", "prints")
                    }
                    for p in timeline
                    if isinstance(p, dict)
                    and p.get("symbol", symbol) == symbol
                    and p.get("time")
                    and opened <= stamp(p["time"]) < closed
                ]
                if points:
                    save(j, "timeline", day, symbol, points)
            for minute in (37, 97, 157, 217):
                at = opened + timedelta(minutes=minute, seconds=17)
                if at >= closed:
                    continue
                for scope in ["all", "0dte"] if symbol == "SPX" and minute == 37 else ["all"]:
                    route = "options/exposure" + ("/0dte" if scope == "0dte" else "")
                    data = client.read(route, symbol=symbol, at=at.isoformat())
                    ok = isinstance(data, dict) and safe_snapshot(
                        data, symbol, at, 90 if scope == "0dte" else 360
                    )
                    report["gamma"].append(
                        dict(
                            symbol=symbol,
                            scope=scope,
                            requested=eastern(at),
                            accepted=ok,
                            returned=eastern(data["time"]) if ok else None,
                        )
                    )
                    if ok:
                        save(
                            j,
                            "gamma_" + scope,
                            day,
                            symbol,
                            {
                                k: data.get(k)
                                for k in (
                                    "symbol",
                                    "time",
                                    "date",
                                    "spot_at",
                                    "spot",
                                    "total",
                                    "levels",
                                    "greek",
                                    "unit",
                                    "rows",
                                    "strikes",
                                )
                            }
                            | {"requested": at.isoformat()},
                        )
        contracts = client.read("options/contracts", symbol="SPX", date=day, limit=30)
        if isinstance(contracts, dict):
            contracts = contracts.get("contracts")
        if isinstance(contracts, list):
            report["eod_fields"] = sorted(
                {
                    k
                    for row in contracts
                    for k in row
                    if k
                    in {
                        "contract",
                        "expiry",
                        "strike",
                        "bid",
                        "ask",
                        "delta",
                        "gamma",
                        "theta",
                        "vega",
                        "iv",
                        "open_interest",
                        "volume",
                    }
                }
            )
            report["roots"] = sorted(
                {
                    root
                    for row in contracts
                    for root in ("SPX", "SPXW")
                    if re.match(root + r"\s*\d", str(row.get("contract")))
                }
            )
    finally:
        save(j, "audit", day, "ALL", dict(report, calls=client.calls, headers=client.limits))


def probe_routes(j, day, client):
    """Once per installation. No undated response can enter a historical replay."""
    if fetch(j, "route_probe", limit=1):
        return
    primary = fetch(j, "audit", day, limit=1)
    if not primary:
        return
    audit = primary[0]["body"]
    remaining = 24 - len(audit["calls"])
    if (
        remaining < 5
        or audit["headers"].get("Remaining-Day", 0) <= 10005
        or audit["headers"].get("Remaining", 0) <= 80
    ):
        return
    if any(c["status"] in (401, 429) for c in audit["calls"]):
        return
    if not save(j, "probe_start", day, "ALL", {}, key="secondary.1"):
        return
    routes = [
        ("options/flow", dict(date=day, limit=5)),
        ("options/flow/net", dict(date=day, interval="5m", days=1)),
        ("options/exposure/profile", {}),
        ("options/exposure/changes", dict(period="1d", limit=5)),
        ("options/exposure/history", dict(to=day, limit=5)),
    ]
    start = len(client.calls)
    for route, params in routes:
        if client.blocked:
            break
        payload = client.read(route, symbol="SPX", **params)
        if client.calls[start:]:
            row = client.calls[-1]
            row["path"] = route
            row["shape"] = (
                "object" if isinstance(payload, dict) else "array" if isinstance(payload, list) else "unverified"
            )
            if isinstance(payload, dict):
                row["fields"] = sorted(
                    set(payload).intersection(
                        {
                            "points",
                            "symbol",
                            "time",
                            "rows",
                            "date",
                            "levels",
                            "total",
                            "profile",
                            "spot",
                            "net_premium_usd",
                            "gamma",
                            "change",
                            "changes",
                            "history",
                            "greek",
                            "unit",
                        }
                    )
                )
    save(j, "route_probe", day, "ALL", dict(calls=client.calls[start:], headers=client.limits))

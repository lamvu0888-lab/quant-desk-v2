"""Read-only diagnostics, verified online SQLite backups and optional aggregate publishing."""

import gzip
import hashlib
import html
import json
import os
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
import tempfile
import subprocess
import threading
import time
from urllib.request import Request, urlopen

from recorder_history import ET, open_db, trading_date


def backup(folder, dest):
    """Each SQLite file is an independent consistent snapshot, including its committed WAL."""
    folder, dest = Path(folder), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = dest / ("schwab-" + stamp)
    temp = Path(tempfile.mkdtemp(prefix=".pending-", dir=dest))
    try:
        manifest = {}
        with tempfile.TemporaryDirectory(dir=folder) as scratch:
            for name in (
                "market-history.sqlite3",
                "schwab-dom.sqlite3",
                "schwab-es-top.sqlite3",
            ):
                src = folder / name
                if not src.exists():
                    continue
                copy = Path(scratch) / name
                with closing(open_db(src)) as db, closing(sqlite3.connect(copy)) as out:
                    db.backup(out, pages=256, sleep=0.05)
                    if out.execute("pragma integrity_check").fetchone()[0] != "ok":
                        raise ValueError("Backup integrity failed")
                file = temp / (name + ".gz")
                with (
                    copy.open("rb") as inp,
                    gzip.open(file, "wb", compresslevel=3) as gz,
                ):
                    shutil.copyfileobj(inp, gz)
                with gzip.open(file, "rb") as gz, copy.open("rb") as inp:
                    digest = hashlib.file_digest(inp, "sha256").hexdigest()
                    if hashlib.file_digest(gz, "sha256").hexdigest() != digest:
                        raise ValueError("Backup verification failed")
                manifest[name] = digest
        if "market-history.sqlite3" not in manifest:
            raise ValueError("Recorder database missing")
        (temp / "checksums.json").write_text(json.dumps(manifest, indent=2))
        temp.rename(target)
        return target
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def et(stamp):
    return (
        datetime.fromtimestamp(stamp, ET).strftime("%Y-%m-%d %H:%M:%S %Z")
        if stamp
        else "—"
    )


def dashboard_page(server):
    health = server.history.health()
    rows = {
        "Automatic startup": server.maintenance.task_status,
        "Local raw retention": os.getenv("QD_RAW_KEEP_DAYS", "0") + " days (0 = keep)",
        "Recorder": health["status"],
        "Schedule": os.getenv("QD_SCHEDULE", "full"),
        "Stream": server.streamer.connection,
        "Futures": server.streamer.futures,
        "Stream service response codes (0 = accepted)": server.streamer.service_status,
        "Connection endings": server.streamer.reconnects,
        "Archive": server.maintenance.archive_status,
        "Last data": et(health["received"]),
        "Last commit": et(health["last_write"]),
        "Feed delay (ms)": server.history.provider_ms,
        "Queue wait (ms)": server.history.processing_ms,
        "Messages/s (last sample)": round(server.history.rate, 1),
        "Last batch (ms)": health["write_ms"],
        "Queue / dropped": f"{health['queue']} / {health['dropped']}",
        "Disk free (GiB)": round(
            shutil.disk_usage(server.history.path.parent).free / 2**30, 2
        ),
        "Data files (MiB)": round(
            sum(
                p.stat().st_size
                for p in server.history.path.parent.glob("*sqlite3*")
                if p.is_file()
            )
            / 2**20,
            1,
        ),
        "Backup": server.maintenance.backup_status,
        "PostgreSQL": server.maintenance.pg_status,
        "Discord": server.maintenance.alert_status,
    }
    table = lambda items: "".join(
        "<tr><th>"
        + html.escape(str(k))
        + "</th><td>"
        + html.escape(str(v))
        + "</td></tr>"
        for k, v in items
    )
    body = table(rows.items())
    for row in health["symbols"]:
        v = server.history.view(row["symbol"], row["symbol"])
        body += table(
            [
                (
                    row["contract"],
                    f"{et(row['stamp'])} · estimated delta {v['value']} · buy {v['buy']:g} / sell {v['sell']:g} / unclassified {v['unclassified']:g}",
                )
            ]
        )
    body += table([(et(g["stamp"]), g["reason"]) for g in health["gaps"]])
    return (
        "<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=10><title>Quant Desk Recorder</title>"
        "<style>body{background:#142536;color:#ebf3ff;font:16px system-ui;margin:3vw}th,td{text-align:left;padding:7px;border-bottom:1px solid #536577}</style>"
        "<h1>Market Data Recorder</h1><table>" + body + "</table>"
    )


def publish(history, dsn):
    import psycopg

    now = time.time()
    with psycopg.connect(
        dsn, connect_timeout=4, options="-c statement_timeout=4000"
    ) as db:
        health = history.health()
        heartbeat = {
            k: health[k]
            for k in (
                "status",
                "received",
                "last_write",
                "write_ms",
                "queue",
                "dropped",
            )
        }
        heartbeat["events_per_second"] = history.rate
        heartbeat["provider_delay_ms"] = history.provider_ms
        db.execute(
            "insert into qd25_observation(id,symbol,kind,scope,origin,payload) values(%s,%s,%s,%s,%s,%s) on conflict(id) do nothing",
            (
                f"recorder-health:{int(now // 60)}",
                "DESK",
                "schwab_recorder_health",
                trading_date(now),
                datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                json.dumps(heartbeat, allow_nan=False),
            ),
        )
        for chart, source in [("SPX", "/ES"), ("SPY", "SPY"), ("QQQ", "QQQ")]:
            v = history.view(chart, source, now=now)
            if chart == "SPX" and not v["available"]:
                alt = history.view(chart, "/MES", now=now)
                if alt["available"]:
                    v, source = alt, "/MES"
            if not v["last_trade"]:
                continue
            scope = v["session"]
            for k in ["points", "sessions"]:
                v.pop(k, None)
            v["profile"] = history.profile(
                source, v["contract"], scope, until=now // 60 * 60
            )
            v["periods"] = {}
            for period in ("overnight", "premarket", "regular"):
                part = history.view(chart, source, scope, period, now)
                if part["last_trade"]:
                    v["periods"][period] = {
                        k: part.get(k)
                        for k in (
                            "value",
                            "price_high",
                            "price_low",
                            "classified_fraction",
                            "last_trade",
                        )
                    }
                    v["periods"][period]["profile"] = history.profile(
                        source, v["contract"], scope, period, until=now // 60 * 60
                    )
            with closing(open_db(history.path)) as local:
                prev = local.execute(
                    "select day,contract from minutes where symbol=? and day<? order by day desc,minute desc limit 1",
                    (source, scope),
                ).fetchone()
            if prev:
                v["previous_profile"] = history.profile(
                    source, prev["contract"], prev["day"]
                )
            with closing(open_db(history.path)) as local:
                services = (
                    ("LEVELONE_FUTURES",)
                    if source.startswith("/")
                    else ("NYSE_BOOK", "NASDAQ_BOOK")
                )
                sql = (
                    "select service,received,provider,data from raw where day=? and symbol=? and service in ("
                    + ",".join("?" for _ in services)
                    + ") and received>=? order by id desc limit 1"
                )
                book = local.execute(
                    sql, (scope, source, *services, now - 15)
                ).fetchone()
            if book and book["provider"] and 0 <= now - book["provider"] <= 15:
                from schwab_liquidity import normalize_book

                observed = json.loads(book["data"])
                if book["service"] != "LEVELONE_FUTURES":
                    try:
                        b = normalize_book(observed, book["service"])
                        v["liquidity"] = {
                            side: sorted(
                                b[side], key=lambda level: level[1], reverse=True
                            )[:3]
                            for side in ("bids", "asks")
                        }
                        v["liquidity"].update(service=b["service"], as_of=b["t"])
                    except (KeyError, ValueError, TypeError):
                        pass
                elif (
                    all(k in observed for k in ("1", "2", "4", "5", "10"))
                    and 0 <= now - observed["10"] / 1000 <= 15
                ):
                    v["liquidity"] = dict(
                        service="futures Level One",
                        bid=[observed["1"], observed["4"]],
                        ask=[observed["2"], observed["5"]],
                        as_of=observed["10"] / 1000,
                    )
            v["recorded_at"] = now
            stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            db.execute(
                """insert into qd25_observation(id,symbol,kind,scope,origin,payload) values(%s,%s,%s,%s,%s,%s)
                          on conflict(id) do nothing""",
                (
                    f"recorder:{chart}:{int(now // 60)}",
                    chart,
                    "schwab_recorder_shadow",
                    scope,
                    stamp,
                    json.dumps(v, allow_nan=False),
                ),
            )


class Maintenance(threading.Thread):
    def __init__(self, history, folder, stopped):
        super().__init__(daemon=True, name="recorder-maintenance")
        self.history, self.folder, self.stopped = history, folder, stopped
        self.backup_status = self.pg_status = self.alert_status = "Disabled"
        self.task_status = "Unknown" if os.name == "nt" else "Managed by host"
        self.archive_status = "Disabled"
        self.active_incident = None
        self.streamer = None

    def storage(self):
        last_backup = last_archive = 0
        while not self.stopped.wait(15):
            now = time.time()
            dest = os.getenv("QD_BACKUP_DIR")
            if dest and now - last_backup >= 6 * 3600:
                try:
                    self.backup_status = backup(self.folder, dest).name
                    last_backup = now
                except Exception as exc:
                    self.backup_status = "Failed · " + type(exc).__name__
                    last_backup = now - 6 * 3600 + 900
            archive = os.getenv("QD_ARCHIVE_DIR")
            if archive and now - last_archive >= 600:
                last_archive = now
                try:
                    from recorder_archive import export, thin_archived_raw
                    from recorder_history import bounds

                    with closing(open_db(self.history.path)) as db:
                        days = [
                            r[0]
                            for r in db.execute(
                                "select distinct day from raw order by day"
                            )
                        ]
                    for day in days:
                        closed = bounds(day, "full")[1]
                        if now < closed + 3600:
                            continue
                        if (Path(archive) / ("trading_date=" + day)).exists():
                            keep = int(os.getenv("QD_RAW_KEEP_DAYS", "0"))
                            if keep > 0 and now - closed >= keep * 86400:
                                thin_archived_raw(self.folder, archive, day)
                            continue
                        self.archive_status = str(export(self.folder, archive, day))
                        break
                except Exception as exc:
                    self.archive_status = "Failed · " + type(exc).__name__

    def run(self):
        threading.Thread(
            target=self.storage, daemon=True, name="market-archives"
        ).start()
        last_pg = last_task = last_alert = 0
        while not self.stopped.wait(15):
            now = time.time()
            if os.name == "nt" and now - last_task >= 60:
                last_task = now
                try:
                    r = subprocess.run(
                        [
                            "powershell",
                            "-NoProfile",
                            "-Command",
                            "(Get-ScheduledTask -TaskName 'Quant Desk Schwab Recorder' -ErrorAction SilentlyContinue).State",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    self.task_status = r.stdout.strip() or "Task not installed"
                except (OSError, subprocess.TimeoutExpired):
                    self.task_status = "Unknown"
            dsn = os.getenv("QD_RESEARCH_DSN")
            if dsn and now - last_pg >= 60:
                last_pg = now
                try:
                    publish(self.history, dsn)
                    self.pg_status = "Last sync " + et(now)
                except Exception as exc:
                    self.pg_status = "Failed · " + type(exc).__name__
            hook = os.getenv("QD_RECORDER_DISCORD_WEBHOOK")
            if hook:
                try:
                    from recorder_schedule import current

                    issues = []
                    if self.streamer and (
                        "AUTH" in self.streamer.connection.upper()
                        or "401" in self.streamer.connection
                    ):
                        issues.append("Check Schwab authorization")
                    if self.history.error:
                        issues.append(self.history.error)
                    if current(now) and now - (self.history.received or 0) > 120:
                        issues.append("No fresh market messages")
                    if shutil.disk_usage(self.folder).free < 2 * 2**30:
                        issues.append("Less than 2 GiB free")
                    if (
                        self.history.dropped
                        and now - (self.history.last_write or now) > 15
                    ):
                        issues.append("Queue losses and stalled writes")
                    if self.backup_status.startswith("Failed"):
                        issues.append("Backup failed")
                    if self.archive_status.startswith("Failed"):
                        issues.append("Archive failed")
                    msg = ", ".join(issues)
                    if msg != self.active_incident and (msg or self.active_incident):
                        if now - last_alert < 300:
                            continue
                        body = json.dumps(
                            {"content": "Quant Desk recorder · " + (msg or "Recovered")}
                        ).encode()
                        with urlopen(
                            Request(
                                hook,
                                data=body,
                                headers={"Content-Type": "application/json"},
                            ),
                            timeout=5,
                        ):
                            pass
                        last_alert = now
                    self.active_incident = msg
                    self.alert_status = "Monitoring"
                except Exception as exc:
                    self.alert_status = "Failed · " + type(exc).__name__

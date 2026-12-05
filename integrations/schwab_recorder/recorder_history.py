"""Committed raw market-data rows and observed deltas. All numeric timestamps are UTC seconds."""

from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import math
import queue
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BOOKS = {"NYSE_BOOK", "NASDAQ_BOOK"}
QUOTES = {"LEVELONE_FUTURES", "LEVELONE_EQUITIES"}
MODES = {"full", "overnight", "premarket", "regular", "1m", "3m", "5m", "15m"}


def trading_date(stamp):
    local = datetime.fromtimestamp(stamp, ET)
    return (local.date() + timedelta(days=local.hour >= 18)).isoformat()


def bounds(day, mode):
    day = date.fromisoformat(day)

    def at(d, h, m=0):
        return datetime(d.year, d.month, d.day, h, m, tzinfo=ET).timestamp()

    start = at(day - timedelta(days=1), 18)
    if mode == "regular":
        return at(day, 9, 30), at(day, 16)
    if mode == "premarket":
        return at(day, 4), at(day, 9, 30)
    if mode == "overnight":
        return start, at(day, 9, 30)
    return start, at(day, 17)


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def open_db(path):
    con = sqlite3.connect(path, timeout=5)
    con.row_factory = sqlite3.Row
    return con


class History:
    def __init__(self, path):
        self.path = path
        self.queue = queue.Queue(maxsize=4096)
        self.dropped = 0
        self.error = ""
        self.rate = 0
        self.processing_ms = None
        self.provider_ms = None
        self.rate_start = time.monotonic()
        self.rate_count = 0
        self.last_write = None
        self.write_ms = None
        self.received = None
        self.lock = threading.Lock()
        self.dropped_since_commit = 0
        self.thread = None
        self.fields = {}
        self.epoch = {}
        with closing(open_db(path)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError("Unsupported recorder database version")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS raw(id INTEGER PRIMARY KEY, received REAL, provider REAL, service TEXT,
              symbol TEXT, contract TEXT, day TEXT, data TEXT);
            CREATE INDEX IF NOT EXISTS raw_day ON raw(day,symbol,service);
            CREATE TABLE IF NOT EXISTS checkpoint(symbol TEXT PRIMARY KEY, contract TEXT, day TEXT, stamp REAL, vol REAL);
            CREATE TABLE IF NOT EXISTS minutes(day TEXT,symbol TEXT,contract TEXT,minute INTEGER,epoch INTEGER,
              stamp REAL,buy REAL,sell REAL,unknown_qty REAL,observed REAL,price REAL,high REAL,low REAL,
              PRIMARY KEY(day,symbol,contract,minute,epoch));
            CREATE TABLE IF NOT EXISTS profile(day TEXT,symbol TEXT,contract TEXT,minute INTEGER,price REAL,qty REAL,
              PRIMARY KEY(day,symbol,contract,minute,price));
            CREATE TABLE IF NOT EXISTS gaps(id INTEGER PRIMARY KEY,stamp REAL,reason TEXT);
            CREATE INDEX IF NOT EXISTS minute_history ON minutes(symbol,day,minute);
            PRAGMA user_version=1;
            """)
            self.segment = db.execute(
                "select coalesce(max(id),0) from gaps"
            ).fetchone()[0]
            self.gap(
                db,
                time.time(),
                "Recorder started; continuity before first new trade is unverified",
            )
            db.commit()

    def gap(self, db, stamp, reason):
        self.segment = db.execute(
            "insert into gaps(stamp,reason) values(?,?)", (stamp, reason)
        ).lastrowid
        self.fields.clear()
        self.epoch.clear()

    def start(self):
        self.thread = threading.Thread(
            target=self._writer, daemon=True, name="market-history"
        )
        self.thread.start()

    def put(self, kind, payload, stamp=None):
        received = time.time() if stamp is None else stamp
        try:
            self.queue.put_nowait((kind, received, payload))
        except queue.Full:
            with self.lock:
                self.dropped += 1
                self.dropped_since_commit += 1

    def close(self):
        if self.thread and self.thread.is_alive():
            while self.thread.is_alive():
                try:
                    self.queue.put(None, timeout=0.5)
                    break
                except queue.Full:
                    continue
            self.thread.join()

    def _writer(self):
        try:
            with closing(open_db(self.path)) as db:
                while True:
                    first = self.queue.get()
                    if first is None:
                        return
                    rows = [first]
                    stopping = False
                    for _ in range(127):
                        try:
                            item = self.queue.get_nowait()
                        except queue.Empty:
                            break
                        if item is None:
                            stopping = True
                            break
                        rows.append(item)
                    started = time.monotonic()
                    with db:
                        with self.lock:
                            lost = self.dropped_since_commit
                            self.dropped_since_commit = 0
                        if lost:
                            self.gap(
                                db, time.time(), f"Queue overrun; {lost} messages lost"
                            )
                        for kind, stamp, payload in rows:
                            if kind == "gap":
                                self.gap(db, stamp, payload)
                            else:
                                self.record(db, stamp, payload)
                    self.write_ms = round((time.monotonic() - started) * 1000, 2)
                    self.last_write = time.time()
                    if stopping:
                        return
        except Exception as e:
            self.error = "Recording stopped: " + type(e).__name__

    def record(self, db, received, msg):
        service = msg.get("service")
        if service not in BOOKS | QUOTES:
            return
        self.received = received
        clock = time.monotonic()
        self.rate_count += 1
        if clock - self.rate_start >= 5:
            self.rate = self.rate_count / (clock - self.rate_start)
            self.rate_start, self.rate_count = clock, 0
        self.processing_ms = round((time.time() - received) * 1000, 1)
        for row in msg.get("content", []):
            if not isinstance(row, dict):
                continue
            symbol = row.get("key") or row.get("0")
            if not isinstance(symbol, str):
                continue
            futures = service == "LEVELONE_FUTURES"
            cache = self.fields.setdefault(symbol, {})
            contract = (row.get("34") or cache.get("34") or "") if futures else symbol
            ts = number(msg.get("timestamp"))
            provider = ts / 1000 if ts else None
            if provider:
                self.provider_ms = round((received - provider) * 1000, 1)
            if not isinstance(contract, str):
                contract = ""
            db.execute(
                "insert into raw(received,provider,service,symbol,contract,day,data) values(?,?,?,?,?,?,?)",
                (
                    received,
                    provider,
                    service,
                    symbol,
                    contract,
                    trading_date(provider or received),
                    json.dumps(row, separators=(",", ":")),
                ),
            )
            if service not in QUOTES:
                continue
            if row.get("delayed") is True or msg.get("delayed") is True:
                self.fields.pop(symbol, None)
                self.epoch.pop(symbol, None)
                continue
            trade, qt = ("11", "10") if futures else ("35", "34")
            if futures and contract != cache.get("34", contract):
                cache.clear()
                self.epoch.pop(symbol, None)
            prior = cache.copy()
            if (
                qt in row
                and number(prior.get(qt)) is not None
                and (number(row[qt]) or 0) < number(prior[qt])
            ):
                continue
            cache.update(row)
            if futures and not isinstance(contract, str):
                continue
            if not contract or trade not in row or "8" not in row:
                continue
            ms = number(row[trade])
            vol = number(row["8"])
            if ms is None or vol is None:
                continue
            t = ms / 1000
            if not -2 <= received - t <= 15:
                continue
            day = trading_date(t)
            old = db.execute(
                "select * from checkpoint where symbol=?", (symbol,)
            ).fetchone()
            same = old and old["contract"] == contract and old["day"] == day
            if old and t < old["stamp"]:
                continue
            if same and t == old["stamp"] and vol <= old["vol"]:
                continue
            db.execute(
                "insert or replace into checkpoint values(?,?,?,?,?)",
                (symbol, contract, day, t, vol),
            )
            continuous = self.epoch.get(symbol) == self.segment
            self.epoch[symbol] = self.segment
            if same and vol < old["vol"]:
                self.gap(db, t, "Cumulative volume reset: " + symbol)
                continue
            if not same:
                continue
            inc = vol - old["vol"]
            if inc <= 0:
                continue
            size = number(row.get("9"))
            price = number(row.get("3", cache.get("3")))
            seen = (
                size
                if continuous and t > old["stamp"] and size and size <= inc and price
                else 0
            )
            bid, ask = number(prior.get("1")), number(prior.get("2"))
            bt = number(prior.get("38" if futures else "37", prior.get(qt)))
            at = number(prior.get("37" if futures else "38", prior.get(qt)))
            buy = sell = 0
            if (
                seen
                and bid
                and ask
                and bid < ask
                and bt
                and at
                and 0 <= t - bt / 1000 <= 2
                and 0 <= t - at / 1000 <= 2
            ):
                if price >= ask:
                    buy = seen
                elif price <= bid:
                    sell = seen
            minute = int(t // 60) * 60
            db.execute(
                """insert into minutes values(?,?,?,?,?,?,?,?,?,?,?,?,?)
            on conflict(day,symbol,contract,minute,epoch) do update set stamp=excluded.stamp,
            buy=buy+excluded.buy,sell=sell+excluded.sell,unknown_qty=unknown_qty+excluded.unknown_qty,
            observed=observed+excluded.observed,price=coalesce(excluded.price,price),
            high=max(coalesce(high,excluded.high),coalesce(excluded.high,high)),
            low=min(coalesce(low,excluded.low),coalesce(excluded.low,low))""",
                (
                    day,
                    symbol,
                    contract,
                    minute,
                    self.segment,
                    t,
                    buy,
                    sell,
                    inc - buy - sell,
                    seen,
                    price,
                    price,
                    price,
                ),
            )
            if seen:
                db.execute(
                    """insert into profile values(?,?,?,?,?,?) on conflict(day,symbol,contract,minute,price)
                              do update set qty=qty+excluded.qty""",
                    (day, symbol, contract, minute, price, seen),
                )

    def view(self, symbol, source, day=None, mode="full", now=None):
        now = time.time() if now is None else now
        if mode not in MODES:
            raise ValueError("Invalid CVD mode")
        day = day or trading_date(now)
        start, end = bounds(day, mode)
        with closing(open_db(self.path)) as db:
            latest = db.execute(
                "select contract from minutes where day=? and symbol=? order by minute desc,stamp desc limit 1",
                (day, source),
            ).fetchone()
            contract = latest[0] if latest else ""
            rows = db.execute(
                """select * from minutes where day=? and symbol=? and contract=? and minute>=? and minute<?
                              order by minute,epoch""",
                (day, source, contract, start, min(now + 0.001, end)),
            ).fetchall()
            dates = [
                r[0]
                for r in db.execute(
                    "select distinct day from minutes where symbol=? order by day desc limit 90",
                    (source,),
                )
            ]
        points = []
        buy = sell = unknown = 0
        series = {}
        last_epoch = None
        for r in rows:
            buy += r["buy"]
            sell += r["sell"]
            unknown += r["unknown_qty"]
            t = r["minute"]
            classified = r["buy"] + r["sell"] > 0
            series[t] = (buy - sell, r["epoch"] if classified else None)
            value = buy - sell
            if mode.endswith("m"):
                span = int(mode[:-1])
                base = series.get(t - span * 60)
                value = (
                    value - base[0]
                    if base
                    and all(
                        series.get(t - i * 60, (None, None))[1] == r["epoch"]
                        for i in range(span + 1)
                    )
                    else None
                )
            if not classified:
                value = None
            p = {"t": t, "as_of": r["stamp"], "value": value, "epoch": r["epoch"]}
            if points and points[-1]["t"] == t:
                points[-1] = p
            else:
                points.append(p)
            last_epoch = r["epoch"]
        if rows:
            series_values = list(series.items())

            def slope(offset):
                last = series_values[-1][0] - offset * 60
                window = [series.get(last - i * 60) for i in range(4)]
                if (
                    None in window
                    or any(x[1] is None for x in window)
                    or len({v[1] for v in window}) != 1
                ):
                    return None
                return (window[0][0] - window[-1][0]) / 3

            trend = slope(0)
            prev = slope(3)
            latest_minute = series_values[-1][0]
            past = next(
                (r for r in reversed(rows) if r["minute"] == latest_minute - 180), None
            )
            price_change = (
                rows[-1]["price"] - past["price"]
                if trend is not None and past and past["price"] and rows[-1]["price"]
                else None
            )
        else:
            trend = prev = price_change = None
        last = rows[-1]["stamp"] if rows else None
        total = buy + sell + unknown
        if rows:
            recent = rows[-1]
            recent_classified = recent["buy"] + recent["sell"] > 0
        else:
            recent_classified = False
        fresh = bool(
            last
            and 0 <= now - last <= 15
            and last_epoch == self.segment
            and not self.error
        )
        coverage = (buy + sell) / total if total else None
        return dict(
            version=2,
            provider="schwab",
            source=source,
            symbol=symbol,
            contract=contract,
            mode="estimated",
            scope=mode,
            session=day,
            available=fresh and recent_classified,
            slope_3m=trend,
            acceleration=round((trend - prev) / 3, 3)
            if trend is not None and prev is not None
            else None,
            price_change_3m=price_change,
            price_delta_disagree=(
                price_change * trend < 0
                if price_change is not None and trend is not None
                else None
            ),
            imbalance=(buy - sell) / (buy + sell) if buy + sell else None,
            delta_fraction=(buy - sell) / total if total else None,
            historical=bool(rows) and (now > end or day != trading_date(now)),
            sessions=dates,
            price_high=max(
                (r["high"] for r in rows if r["high"] is not None), default=None
            ),
            price_low=min(
                (r["low"] for r in rows if r["low"] is not None), default=None
            ),
            points=points,
            value=(points[-1]["value"] if mode.endswith("m") else buy - sell)
            if points and buy + sell
            else None,
            started=rows[0]["stamp"] if rows else None,
            last_trade=last,
            buy=buy,
            sell=sell,
            unclassified=unknown,
            classified_fraction=coverage,
            source_units="contracts" if source.startswith("/") else "shares",
            message=self.error
            or (
                "Observed trades only"
                if fresh
                else "Recorded history · waiting for fresh classified trades"
            ),
        )

    def profile(self, source, contract, day, mode="full", until=None):
        from profile_levels import profile_levels

        a, b = bounds(day, mode)
        if until is not None:
            b = min(b, until)
        if mode.endswith("m"):
            a = max(a, b - int(mode[:-1]) * 60)
        with closing(open_db(self.path)) as db:
            rows = db.execute(
                """select price,sum(qty) from profile where day=? and symbol=? and contract=?
                               and minute>=? and minute<? group by price""",
                (day, source, contract, a, b),
            ).fetchall()
        if not rows:
            return None
        tick = 0.25 if source in ("/ES", "/MES", "/NQ", "/MNQ") else 0.01
        bins = Counter()
        for price, qty in rows:
            bins[round(price / tick)] += qty
        return dict(
            profile_levels(bins, tick),
            method="partial observed last-trade volume",
            source=source,
            contract=contract,
        )

    def health(self):
        with closing(open_db(self.path)) as db:
            gaps = [
                dict(r)
                for r in db.execute(
                    "select stamp,reason from gaps order by id desc limit 8"
                )
            ]
            symbols = [
                dict(r)
                for r in db.execute(
                    "select symbol,contract,stamp from checkpoint order by symbol"
                )
            ]
        return dict(
            status=self.error
            or (
                "recording"
                if self.last_write and time.time() - self.last_write < 30
                else "waiting/stale"
            ),
            received=self.received,
            last_write=self.last_write,
            write_ms=self.write_ms,
            queue=self.queue.qsize(),
            dropped=self.dropped,
            symbols=symbols,
            gaps=gaps,
        )

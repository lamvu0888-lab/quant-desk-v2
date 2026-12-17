"""Read-only top of book recorder, scoped to the elected paper worker."""

from collections import Counter, deque
import json
from threading import Event, Lock, Thread
import time
import zlib

from market_session import ET, session_state
from paper_engine import clock, stamp, snapshot_quotes
from ranked_position import approved_series
from terminal_data import time_or_none, positive
from v3_options import contract_spec
from v3_provenance import simulated_feed

SYMBOLS = ("SPX", "SPY", "QQQ")
PERIOD = 2.0
MAX_AGE = 2.5
TABLE = """CREATE TABLE IF NOT EXISTS qd_paper_tape_v1 (
    session TEXT, batch TEXT, n INTEGER NOT NULL, payload BYTEA NOT NULL,
    PRIMARY KEY(session,batch))"""
STATUS = """CREATE TABLE IF NOT EXISTS qd_paper_tape_health (
    id INTEGER PRIMARY KEY, body TEXT NOT NULL)"""


def archive(journal, date, contracts=None):
    """Yield real sampled observations in receipt order. No interpolation."""
    with journal.connection() as db:
        for (blob,) in db.execute(
            journal.sql(
                "SELECT payload FROM qd_paper_tape_v1 WHERE session=? ORDER BY batch"
            ),
            (str(date),),
        ):
            for code, source, ts, seen, bid, ask, bs, az in json.loads(
                zlib.decompress(blob)
            ):
                if contracts is None or code in contracts:
                    yield dict(
                        contract=code,
                        source=source,
                        time=ts,
                        received=seen,
                        bid=bid,
                        ask=ask,
                        bid_size=bs,
                        ask_size=az,
                        evidence="Real quotes",
                    )


class PaperTape:
    def __init__(self, journal, watch, schwab, webull, ready, now=clock):
        self.journal, self.watch, self.schwab, self.webull = (
            journal,
            watch,
            schwab,
            webull,
        )
        self.now, self.ready = now, ready
        self.lock, self.stop, self.refresh = Lock(), Event(), Event()
        self.near, self.priority, self.pending, self.latest = {}, {}, {}, {}
        self.buffer = deque(maxlen=6000)
        self.dropped = self.failed = 0
        self.counts, self.last = Counter(), {}
        self.day = None
        self.threads = []
        self.backoff = 0.0
        self.initialized = False

    def allowed(self, symbol):
        return symbol in SYMBOLS and all(
            self.watch.allows(symbol, f) for f in ("paper", "monitor")
        )

    def discover(self, symbol, expiry, spot, feed, now):
        if (
            not self.allowed(symbol)
            or not positive(spot)
            or not feed
            or feed.error
            or not feed.snapshot
        ):
            return
        if simulated_feed(feed) or feed.snapshot.meta.get("simulated"):
            return
        choices = {}
        for row in feed.rows:
            try:
                if row.get("symbol") != symbol or row.get("expiry") != expiry:
                    continue
                spec = contract_spec(row, symbol)
                if now >= min(spec.last_trade, spec.expires):
                    continue
                right = row["type"]
                key = symbol, expiry, right
                choices[key] = min(
                    choices.get(key, (float("inf"), "")),
                    (abs(spec.strike - spot), spec.code),
                )
            except (TypeError, ValueError, KeyError):
                continue
        with self.lock:
            for key, (_, code) in choices.items():
                self.near[key] = code, now

    def reserve(self, pending, held, now):
        wanted, opened = {}, {}
        for t in pending:
            if self.allowed(t["symbol"]):
                spec, _ = approved_series(t, now)
                if spec:
                    wanted[spec.code] = t["symbol"]
        for t in held:
            if (
                t.get("session") == str(now.date())
                and self.allowed(t["symbol"])
                and t.get("contract")
            ):
                opened[t["contract"]] = t["symbol"]
        with self.lock:
            added = wanted.keys() - self.pending.keys()
            self.pending = wanted
            self.priority = {**wanted, **opened}
            self.priority_date = now.date()
        if added:
            self.refresh.set()

    def selection(self, now, primary=False):
        if session_state(now)["status"] != "OPEN":
            return {}
        with self.lock:
            self.near = {
                k: v
                for k, v in self.near.items()
                if 0 <= (now - v[1]).total_seconds() < 45
            }
            codes = (
                dict(self.pending if primary else self.priority)
                if getattr(self, "priority_date", None) == now.date()
                else {}
            )
            if not primary:
                for (sym, _, _), (code, _) in sorted(self.near.items()):
                    codes[code] = sym
        return {c: s for c, s in codes.items() if self.allowed(s)}

    def books(self, code, now):
        with self.lock:
            candidates = [self.latest.get((code, src)) for src in ("Webull", "Schwab")]
        return [
            q
            for q in candidates
            if q
            and self.allowed(q["symbol"])
            and q["at"] <= q["received_at"] <= now
            and (now - q["at"]).total_seconds() <= MAX_AGE
            and all(
                positive(q[k]) and float(q[k]).is_integer()
                for k in ("bid_size", "ask_size")
            )
        ]

    def record(self, codes, rows, source):
        now = self.now()
        if self.stop.is_set() or session_state(now)["status"] != "OPEN":
            return
        for code, q in rows.items():
            symbol = codes.get(code)
            at, seen = time_or_none(q.get("at")), time_or_none(q.get("received_at"))
            bid, ask = positive(q.get("bid")), positive(q.get("ask"))
            if not (
                source in ("Webull", "Schwab")
                and self.allowed(symbol)
                and at
                and seen
                and at <= seen <= now
                and (now - at).total_seconds() <= 30
                and session_state(at)["status"] == "OPEN"
                and bid
                and ask
                and bid <= ask
                and q.get("contract", code) == code
            ):
                continue
            book = dict(
                contract=code,
                symbol=symbol,
                at=at,
                received_at=seen,
                bid=bid,
                ask=ask,
                bid_size=q.get("bid_size"),
                ask_size=q.get("ask_size"),
                source=source,
            )
            with self.lock:
                if self.day != seen.date():
                    self.day = seen.date()
                    self.counts.clear()
                    self.last.clear()
                    self.latest.clear()
                key = code, source
                old = self.latest.get(key)
                if old and (
                    at < old["at"]
                    or (
                        at == old["at"]
                        and all(
                            old[k] == book[k]
                            for k in ("bid", "ask", "bid_size", "ask_size")
                        )
                    )
                ):
                    continue
                self.latest[key] = book
                if len(self.buffer) == self.buffer.maxlen:
                    self.dropped += 1
                self.buffer.append(
                    [
                        code,
                        source,
                        stamp(at),
                        stamp(seen),
                        bid,
                        ask,
                        book["bid_size"],
                        book["ask_size"],
                    ]
                )
                self.counts[symbol] += 1
                self.last[symbol] = stamp(seen)
                if code in self.pending:
                    self.ready.set()

    def sample(self, codes):
        codes = {c: s for c, s in codes.items() if self.allowed(s)}
        if not codes or session_state(self.now())["status"] != "OPEN":
            return
        rows = {}
        if self.schwab and time.monotonic() >= self.backoff:
            try:
                snap = self.schwab.client.get(
                    "paper_option_quotes", symbol=",".join(codes)
                )
                if (
                    snap.meta.get("delay_minutes") == 0
                    and snap.meta.get("source") == "Schwab"
                ):
                    rows = {
                        q["contract"]: dict(q, received_at=snap.received_at)
                        for q in snap.data
                    }
                    self.record(codes, rows, "Schwab")
            except Exception as exc:
                self.failed += 1
                self.backoff = time.monotonic() + max(
                    10, getattr(exc, "retry_seconds", 0) or 0
                )
        # Share Webull's existing throttled option route. Pending trades are
        # prefetched separately, even during a slow Schwab response.
        if self.webull and any(
            c not in rows or not rows[c].get("ask") or not rows[c].get("bid")
            for c in codes
        ):
            with self.lock:
                fallback = [
                    c
                    for c in codes
                    if c not in self.pending
                    and (
                        c not in rows
                        or not rows[c].get("ask")
                        or not rows[c].get("bid")
                    )
                ]
            if (
                fallback
                and not self.stop.is_set()
                and session_state(self.now())["status"] == "OPEN"
            ):
                self.record(
                    codes, snapshot_quotes(self.webull, fallback, self.now), "Webull"
                )

    def flush(self):
        now = self.now()
        day = str(now.astimezone(ET).date())
        with self.lock:
            items = sorted(self.buffer, key=lambda x: x[3])
            state = dict(
                at=stamp(now),
                status=session_state(now)["status"],
                session=day,
                last=self.last.copy(),
                observations=dict(self.counts) if self.day == now.date() else {},
                dropped=self.dropped,
                errors=self.failed,
                permitted=[s for s in SYMBOLS if self.allowed(s)],
                sources=[
                    k
                    for k, v in (("Webull", self.webull), ("Schwab", self.schwab))
                    if v
                ],
            )
        with self.journal.connection() as db:
            if not self.initialized:
                db.execute(TABLE)
                db.execute(STATUS)
            for date in sorted({x[3][:10] for x in items}):
                # Regular US sessions are contained within one UTC date.
                group = [x for x in items if x[3][:10] == date]
                db.execute(
                    self.journal.sql(
                        "INSERT INTO qd_paper_tape_v1 VALUES (?,?,?,?) ON CONFLICT DO NOTHING"
                    ),
                    (
                        date,
                        group[0][3],
                        len(group),
                        zlib.compress(json.dumps(group).encode(), 3),
                    ),
                )
            db.execute(
                self.journal.sql(
                    "INSERT INTO qd_paper_tape_health VALUES (1,?) "
                    "ON CONFLICT (id) DO UPDATE SET body=excluded.body"
                ),
                (json.dumps(state),),
            )
        self.initialized = True
        with self.lock:
            written = {id(x) for x in items}
            while self.buffer and id(self.buffer[0]) in written:
                self.buffer.popleft()

    def run(self, role):
        while not self.stop.is_set():
            started = time.monotonic()
            codes = {}
            interval = PERIOD
            try:
                now = self.now()
                if role == "archive":
                    interval = 10 if session_state(now)["status"] == "OPEN" else 30
                    self.flush()
                elif role == "pending":
                    interval = 1.5
                    codes = self.selection(now, True)
                    if codes:
                        self.record(
                            codes,
                            snapshot_quotes(self.webull, list(codes), self.now),
                            "Webull",
                        )
                else:
                    codes = self.selection(now)
                    if codes:
                        keys = list(codes)
                        if len(keys) > 20:
                            # Rotate overflow without dropping any tracked series indefinitely.
                            offset = int(started // PERIOD) * 20 % len(keys)
                            keys = (keys[offset:] + keys[:offset])[:20]
                        self.sample({k: codes[k] for k in keys})
            except Exception as exc:
                self.failed += 1
                if self.failed % 30 == 1:
                    print(
                        f"Paper tape {role} unavailable ({type(exc).__name__})",
                        flush=True,
                    )
            wait = max(0.1, started + interval - time.monotonic())
            if role == "pending":
                self.refresh.wait(wait)
                self.refresh.clear()
                self.stop.wait(
                    max(0, started + (1.05 if codes else 0) - time.monotonic())
                )
            else:
                self.stop.wait(wait)

    def start(self):
        for role in ["archive", "sample"] + (["pending"] if self.webull else []):
            thread = Thread(
                target=self.run, args=(role,), name="paper-tape-" + role, daemon=True
            )
            self.threads.append(thread)
            thread.start()

    def close(self):
        self.stop.set()
        self.refresh.set()
        for thread in self.threads:
            thread.join(1)
        if self.buffer and (not self.threads or not self.threads[0].is_alive()):
            try:
                self.flush()
            except Exception as exc:
                print(
                    f"Paper tape shutdown write unavailable ({type(exc).__name__})",
                    flush=True,
                )

"""Paper execution over confirmed Quant Desk journal entries."""
from instrument_universe import DEFAULT_MONITORED, FEATURES, is_security
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
import math
import os
import sqlite3
import threading
import time
import uuid

import psycopg
import paper_scan_timing as timing

from adaptive_exits import POLICY
from chart_match_strategy import NAME as CHART_MATCH, entries_enabled as chart_entries_enabled
from cash_pair import CASH_SOURCES, CASH_STATES, error_code, feed_issue
from contract_sources import clean_broker_record, clean_option_book
from data_utils import DataError, reported_delay
from target_room_ai import required_room
from entry_score import MIN_ENTRY_SCORE
from early_flow import EARLY
from gemini_advisor import BASELINE, SHADOW
from live_chain import contract_symbol, occ_info, unwrap
from v3_provenance import display_plan
from market_session import ET, rth_bounds, session_state
from option_quotes import fresh_option_rows, spread_fraction
from paper_entry_audit import remember_book, save_entry_events
from paper_limits import FEE, PREMIUM_STOP, premium_stop_hit, stop_bid
from rotation import BOOKS as ROTATION_BOOKS, KINDS as ROTATION_KINDS, enabled as rotation_enabled
from profile_books import PROFILE_BOOKS, PROFILE_KINDS, profile_entries_enabled, valid_profile_intent
from ranked_position import approved_series, new_fill_quantity, open_risk, reprice
from structural_risk import BUDGETS, discretionary, pivots
from terminal_data import chart_buckets
from terminal_data import first_listed_dte, listed_dtes, numeric, positive, quote_row, time_or_none
from terminal_views import Desk, read_price
from tradytics_feed import FeedStore

UTC = timezone.utc
MINUTE = timedelta(minutes=1)
QUOTE_AGE = 30
ENTRY_WINDOW = 90
KLI = "Key Level Intelligence"
ACTIVE_BOOKS = (BASELINE, EARLY, KLI)
# Profiles use the same execution checks, each with a separate paper account.
ATM_BOOKS = (*PROFILE_BOOKS, *ROTATION_BOOKS)
INDEPENDENT_BOOKS = (*ATM_BOOKS, CHART_MATCH)
EXECUTION_BOOKS = (*ACTIVE_BOOKS, *INDEPENDENT_BOOKS)
STRATEGY_KINDS = {"early_paper_entry": EARLY, "kli_paper_entry": KLI, **PROFILE_KINDS, **ROTATION_KINDS,
                  "chart_match_entry": CHART_MATCH}
ENTRY = {"ENTER LONG": 1, "ENTER SHORT": -1}
LOSS_KEYS = {CHART_MATCH: "chart_match_loss_stop", KLI: "kli_loss_stop", POLICY: "adaptive_exit_loss_stop", BASELINE: "loss_stop", SHADOW: "gemini_loss_stop", EARLY: "early_loss_stop"}
EXPERIMENTS = {f"Research {parent} USD {b}": (parent,b) for parent in (BASELINE,EARLY,SHADOW) for b in BUDGETS}
LOSS_KEYS.update({name: "halt:" + name for name in (*ATM_BOOKS, *EXPERIMENTS)})
HEARTBEAT_MAX_AGE = 60


def clock():
    return datetime.now(UTC)


def stamp(at):
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def ceil_minute(at):
    start = at.replace(second=0, microsecond=0)
    return start if at == start else start + MINUTE


def dump(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def standalone_comparison(trade):
    return trade.get("track") == SHADOW and trade.get("plan", {}).get("standalone_abc") is True


def requires_verified_book(trade):
    return trade.get("track") in INDEPENDENT_BOOKS or standalone_comparison(trade)


class _LedgerWitness:
    """Report evidence only. A mismatch stays unverified until a new lock lifecycle."""
    _sql = """
        SELECT a.pid, a.backend_start, a.application_name, clock_timestamp(),
               EXISTS (SELECT FROM pg_catalog.pg_locks l
                       WHERE l.pid = a.pid AND l.database = a.datid
                         AND l.locktype = 'advisory' AND l.classid = 0
                         AND l.objid = 283931485 AND l.objsubid = 1
                         AND l.mode = 'ExclusiveLock' AND l.granted)
        FROM pg_catalog.pg_stat_activity a WHERE a.pid = pg_backend_pid()
    """

    def __init__(self, db, tag):
        self.db, self.tag = db, tag
        self.guard = threading.Lock()
        self.due = 0
        self.identity = None
        self.failed = False
        self.sample()

    def sample(self):
        if time.monotonic() < self.due or not self.guard.acquire(False):
            return
        try:
            if time.monotonic() < self.due:
                return
            self.due = time.monotonic() + 30
            event = dict(event="ledger_session_v1", tag=self.tag, process=os.getpid())
            try:
                pid, start, name, observed, held = self.db.execute(self._sql).fetchone()
                current = (pid, start)
                if self.identity is None:
                    self.identity = current
                if (held is not True or current != self.identity or name != self.tag
                        or pid != self.db.info.backend_pid or start is None):
                    self.failed = True
                event.update(backend_pid=pid, backend_start=start.astimezone(UTC).isoformat(),
                             observed=observed.astimezone(UTC).isoformat())
            except Exception:
                self.failed = True
            event["status"] = "HOLD" if self.failed else "HELD_ON_SESSION"
            try:
                print(json.dumps(event, separators=(",", ":")), flush=True)
            except Exception:
                self.failed = True
        finally:
            self.guard.release()

    def __call__(self):
        result = self.db.execute("SELECT 1")
        self.sample()
        return result


class PaperLedger:
    def __init__(self, journal, advisor=None, *, comparison_advisor=None):
        self.journal, self.advisor = journal, advisor
        self.comparison_advisor = comparison_advisor

    def start(self, now):
        with self.journal.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS qd_paper_trade (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, session TEXT NOT NULL,
                updated TEXT NOT NULL, state TEXT NOT NULL, body TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS qd_exit_trial (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, session TEXT NOT NULL,
                updated TEXT NOT NULL, state TEXT NOT NULL, body TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS qd_hold_trial (
                parent_id TEXT NOT NULL, minutes INTEGER NOT NULL, state TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY (parent_id, minutes))""")
            db.execute("CREATE INDEX IF NOT EXISTS qd_hold_active ON qd_hold_trial(state)")
            db.execute("CREATE INDEX IF NOT EXISTS qd_exit_active ON qd_exit_trial(state,updated)")
            db.execute("CREATE INDEX IF NOT EXISTS qd_paper_active ON qd_paper_trade(state,updated)")
            db.execute("""CREATE TABLE IF NOT EXISTS qd_budget_trial (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, session TEXT NOT NULL,
                updated TEXT NOT NULL, state TEXT NOT NULL, body TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS qd_budget_active ON qd_budget_trial(state,updated)")
            db.execute("""CREATE TABLE IF NOT EXISTS qd_exit_observation (
                trade_id TEXT NOT NULL, observed TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY (trade_id,observed))""")
            db.execute("CREATE TABLE IF NOT EXISTS qd_paper_meta (key TEXT PRIMARY KEY, body TEXT NOT NULL)")
            self.execute(db, "INSERT INTO qd_paper_meta VALUES (?,?) ON CONFLICT(key) DO NOTHING",
                         "activated", dump(stamp(now)))
            if self.advisor:
                self.execute(db, "INSERT INTO qd_paper_meta VALUES (?,?) ON CONFLICT(key) DO NOTHING",
                             "gemini_activated", dump(stamp(now)))

    def queue_reviews(self, *, allowed_symbols=None):
        """Closed positions are the durable outbox even if advisory tables or Google are unavailable."""
        settings = self.journal.records("DESK", "watch_permissions", scope="watchlist", limit=1)
        members = settings[0]["payload"].get("ai", []) if settings else None
        if allowed_symbols is not None:
            permitted = set(allowed_symbols)
            members = sorted(permitted if members is None else permitted.intersection(members))
        if members == []:
            return
        flags = ("CAST(p.body AS jsonb)->'plan'->'monitor_features'" if self.journal.dsn
                 else "json_extract(p.body, '$.plan.monitor_features')")
        allowed = (f"({flags} IS NULL OR {flags} @> '[\"ai\"]'::jsonb)" if self.journal.dsn else
                   f"({flags} IS NULL OR EXISTS (SELECT 1 FROM json_each({flags}) WHERE value='ai'))")
        args = [*members] if members else []
        if args:
            symbol = "CAST(p.body AS jsonb)->>'symbol'" if self.journal.dsn else "json_extract(p.body,'$.symbol')"
            allowed += f" AND {symbol} IN ({','.join('?' for item in args)})"
        with self.journal.connection() as db:
            since = self.meta(db, "gemini_activated")
            if since:
                missed = self.execute(db, f"""SELECT p.body FROM qd_paper_trade p
                    WHERE p.state='CLOSED' AND p.updated>=? AND {allowed} AND NOT EXISTS (SELECT 1 FROM qd_gemini_job g
                    WHERE g.id=('review:' || p.id)) ORDER BY p.updated,p.id LIMIT 50""", since, *args).fetchall()
                for (body,) in missed:
                    trade = json.loads(body)
                    self.advisor.review(db, trade, time_or_none(trade["closed"]))

    def execute(self, db, sql, *args):
        return db.execute(self.journal.sql(sql), args)

    @contextmanager
    def lock(self, *, stopping=None):
        """A daemon waits for its predecessor; direct/one-shot callers fail fast."""
        if self.journal.dsn:
            tag = "qd-ledger-" + uuid.uuid4().hex
            connection = self.journal.connection(ledger_tag=tag)
        else:
            connection = closing(sqlite3.connect(str(self.journal.path) + ".paper-lock.sqlite3", timeout=0))
        with connection as db:
            if self.journal.dsn:
                db.autocommit = True

            def take():
                if self.journal.dsn:
                    return db.execute("SELECT pg_try_advisory_lock(283931485)").fetchone()[0]
                try:
                    db.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    return False
                return True

            delay = .5
            while stopping is None or not stopping.is_set():
                if take():
                    yield _LedgerWitness(db, tag) if self.journal.dsn else (lambda: None)
                    return
                if stopping is None:
                    raise RuntimeError("Another paper worker is already active.")
                if delay == .5:
                    print("Paper worker on standby; waiting for the active writer to finish.", flush=True)
                if stopping.wait(delay):
                    break
                delay = min(5., delay * 2)
            # The stop arrived before ownership. No work may run on this branch.
            yield None

    def meta(self, db, key, default=None):
        row = self.execute(db, "SELECT body FROM qd_paper_meta WHERE key=?", key).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, db, key, value):
        self.execute(db, """INSERT INTO qd_paper_meta VALUES (?,?)
                     ON CONFLICT(key) DO UPDATE SET body=excluded.body""", key, dump(value))

    def loss_halts(self, db, day):
        # Older ledger flags are historical only. Never revive a dollar halt on restart.
        return dict.fromkeys(LOSS_KEYS, False)

    def ingest(self, db):
        activated = self.meta(db, "activated")
        alert = ("CAST(o.payload AS jsonb)->>'entry_alert_id'" if self.journal.dsn
                 else "json_extract(o.payload,'$.entry_alert_id')")
        paper_only = ("COALESCE(CAST(o.payload AS jsonb)->>'paper_only','false')='true'" if self.journal.dsn
                      else "json_extract(o.payload,'$.paper_only')=1")
        rows = self.execute(db, f"""SELECT ({alert}),o.symbol,o.origin,o.payload
            FROM qd25_observation o LEFT JOIN qd25_delivery d ON d.id=({alert})
            WHERE o.kind='candidate' AND o.origin>=? AND ({alert}) IS NOT NULL AND (d.state='sent' OR {paper_only})
            AND NOT EXISTS (SELECT 1 FROM qd_paper_trade p WHERE p.id=({alert}))
            ORDER BY o.origin,o.id LIMIT 200""", activated).fetchall()
        entries = [(ident, symbol, origin, json.loads(raw), BASELINE) for ident, symbol, origin, raw in rows]
        kinds = ",".join("?" for _ in STRATEGY_KINDS)
        strategy_entries = self.execute(db, f"""SELECT o.id,o.symbol,o.origin,o.payload,o.kind FROM qd25_observation o
            WHERE o.kind IN ({kinds}) AND o.origin>=?
            AND NOT EXISTS (SELECT 1 FROM qd_paper_trade p WHERE p.id=o.id)
            ORDER BY o.origin,o.id LIMIT 200""", *STRATEGY_KINDS, activated).fetchall()
        entries.extend((ident, symbol, origin, json.loads(raw), STRATEGY_KINDS[kind])
                       for ident, symbol, origin, raw, kind in strategy_entries)
        if self.advisor or self.comparison_advisor:
            standalone = ""
            if not self.advisor:
                standalone = (" AND CAST(o.payload AS jsonb)->'plan'->>'standalone_abc'='true'" if self.journal.dsn
                              else " AND json_extract(o.payload,'$.plan.standalone_abc')=1")
            shadow = self.execute(db, f"""SELECT o.id,o.symbol,o.origin,o.payload FROM qd25_observation o
                WHERE o.kind='gemini_entry' AND o.origin>=? {standalone}
                AND NOT EXISTS (SELECT 1 FROM qd_paper_trade p WHERE p.id=o.id)
                ORDER BY o.origin,o.id LIMIT 200""", activated).fetchall()
            entries.extend((ident, symbol, origin, json.loads(raw), SHADOW) for ident, symbol, origin, raw in shadow)
        for ident, symbol, origin, payload, track in entries:
            if track == BASELINE and payload.get("decision_status") not in ENTRY:
                continue
            day = time_or_none(origin).astimezone(ET).date().isoformat()
            invalid = track in PROFILE_BOOKS and not valid_profile_intent(symbol, track, payload, origin)
            if track in ROTATION_BOOKS:
                from rotation_paper import valid_intent
                invalid = not valid_intent(symbol, track, payload, origin)
            if track == CHART_MATCH:
                from chart_match_paper import valid_chart_intent
                invalid = not valid_chart_intent(symbol, track, payload, origin)
            if invalid:
                payload = {"plan": {}}
            trade = {"id": ident, "symbol": symbol, "origin": origin, "session": day, "track": track,
                     "plan": {**payload["plan"], **({"model": payload["model"]} if payload.get("model") else {})},
                     "state": "PENDING",
                     "reason": "Waiting for a paper fill", "fills": []}
            if invalid:
                skip(trade, "Invalid Trade Plan or unsupported option root")
            elif "paper" not in trade["plan"].get("monitor_features", () if track == KLI else FEATURES):
                skip(trade, "Paper trading disabled for ticker")
            if ((track in EXECUTION_BOOKS or standalone_comparison(trade)) and symbol in DEFAULT_MONITORED and trade["state"] == "PENDING"
                    and (payload.get("paper_producer") == "standalone" or trade["plan"].get("paper_producer") == "standalone")):
                trade["entry_audit"] = True
            inserted = self.execute(db, "INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                                    ident, origin, day, origin, trade["state"], dump(trade))
            if inserted.rowcount == 1 and trade.get("entry_audit"):
                save_entry_events(self.journal, db, trade, time_or_none(origin), reserved=True)

    def rows(self, db, where="", *args, trials=False, budgets=False):
        table = "qd_budget_trial" if budgets else "qd_exit_trial" if trials else "qd_paper_trade"
        result = self.execute(db, f"SELECT body FROM {table} " + where + " ORDER BY origin,id", *args)
        return [json.loads(row[0]) for row in result.fetchall()]

    def save(self, db, row, now):
        table = "qd_exit_trial" if row.get("track") == POLICY else "qd_paper_trade"
        if row.get("track") in EXPERIMENTS:
            table = "qd_budget_trial"
        # The monitor forwards paper_management to Discord. Independent book exits stay local.
        if (table == "qd_paper_trade" and row.get("track") not in INDEPENDENT_BOOKS and not standalone_comparison(row)
                and row.get("exit_status") not in (None,"HOLD") and row.get("opened")):
            status = row["exit_status"]
            identity = [status,row.get("current_stop"),row.get("remaining"),row.get("state")]
            if identity != row.get("last_exit_notice"):
                row["last_exit_notice"] = identity
                event = dict(symbol=row["symbol"],status="PAPER MANAGEMENT",management=status,track=row.get("track"),
                             triggered_at_utc=stamp(now),stop=row.get("current_stop"),contract=row["contract"],
                             remaining=row["remaining"],explanation=row["reason"])
                self.journal._insert(db, f"manage:{row['id']}:{stamp(now)}",row["symbol"],"paper_management",
                                     row["session"],now,event)
        self.execute(db, f"UPDATE {table} SET updated=?,state=?,body=? WHERE id=?",
                     stamp(now), row["state"], dump(row), row["id"])


def begin_exit_trial(book, db, trade, halted, now, *, risk=None):
    proposal = trade["plan"].get("adaptive_exit")
    if trade.get("track", BASELINE) != BASELINE or trade["state"] != "OPEN" or not proposal:
        return None
    plan = dict(trade["plan"])
    side, spot = plan["direction"], trade["spot"]
    reason = proposal.get("reason")
    if not reason:
        if side * (proposal["tp1"] - spot) + 1e-9 < required_room(plan) * side * (spot - plan["stop"]):
            reason = "Adaptive TP1 below minimum reward/risk at fill"
        else:
            plan.update({k: proposal[k] for k in ("tp1", "tp2", "rr", "rr2")})
    # A longer-running comparison may still own a position after its parent closed.
    if not reason and risk is not None:
        _, issue = risk.remaining(POLICY, {})
        _, contracts = risk.buying_power(POLICY)
        if issue or trade["qty"] > contracts:
            reason = issue or "Adaptive comparison exceeds available paper capacity"
    trial = {**trade, "track": POLICY, "fills": [], "plan": plan}
    if reason:
        # Keep the signal link. A skipped trial has no simulated position.
        trial = {k: trial[k] for k in ("id", "origin", "session", "symbol", "track", "plan", "fills")}
        skip(trial, reason)
    book.execute(db, "INSERT INTO qd_exit_trial VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                 trial["id"], trial["origin"], trial["session"], stamp(now), trial["state"], dump(trial))
    return trial


def start_hold_trials(book, db, trade):
    plan = trade["plan"]
    if (trade.get("track") not in ACTIVE_BOOKS or trade["symbol"] not in DEFAULT_MONITORED
            or (plan.get("contract_recommendation") or {}).get("mode") != "paper_atm"
            or not plan.get("structural_risk") or plan.get("hold") != 15
            or plan.get("setup") not in ("Breakout close", "Breakout and retest", "Early confirmed breakout")):
        return
    start = ceil_minute(time_or_none(trade["origin"]))
    cutoff = min(rth_bounds(trade["session"])[1] - timedelta(seconds=30), time_or_none(trade["last_trade_at"]))
    for minutes in (15, 20, 30):
        deadline = start + timedelta(minutes=minutes)
        trial = {**trade, "hold_minutes": minutes, "deadline": stamp(min(deadline, cutoff)),
                 "last_covered": trade["opened"], "coverage_gap": False, "shortened": cutoff < deadline}
        book.execute(db, "INSERT INTO qd_hold_trial VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                     trade["id"], minutes, trial["state"], dump(trial))


def update_hold_trial(trial, ctx, quote, halted):
    now = ctx.now
    if now - time_or_none(trial["last_covered"]) > timedelta(seconds=90):
        trial["coverage_gap"] = True
    if now >= rth_bounds(trial["session"])[1] or now > time_or_none(trial["deadline"]) + timedelta(seconds=90):
        trial.update(state="UNRESOLVED", reason="No verified exit within the observation window")
        return
    receipt = time_or_none(quote.get("received_at")) if quote else None
    sized = (receipt and quote["at"] <= receipt <= now and positive(quote.get("bid_size"))
             and 0 <= (now - quote["at"]).total_seconds() <= QUOTE_AGE)
    cash = ctx.chart_quote if sized else None
    if cash and abs((cash["at"] - quote["at"]).total_seconds()) <= 10:
        trial["last_covered"] = stamp(now)
    before = len(trial["fills"])
    update_trade(trial, ctx, quote if sized else None, halted)
    if len(trial["fills"]) > before:
        trial["fills"][-1].update(source=quote.get("source", "Webull"), received_at=stamp(receipt),
                                  bid_size=quote["bid_size"], ask=quote.get("ask"))


def fast_setup(plan):
    movement = plan.get("movement", {})
    return (not movement.get("range_hold") and movement.get("market") != "SIDEWAYS"
            and bool(movement.get("accelerating") or (
                plan.get("regime") == "Expanding" and movement.get("price_confirmed")
                and movement.get("momentum") == plan.get("direction"))))


def valid_plan(plan):
    direction = ENTRY.get(plan.get("status"))
    prices = [positive(plan.get(k)) for k in ("stop", "entry", "tp1", "tp2")]
    if (plan.get("tp2") is None and (
            plan.get("strategy_family") == "Profile" and plan.get("setup") in PROFILE_BOOKS or
            plan.get("strategy_family") == "Rotation" and plan.get("setup") in ROTATION_BOOKS)):
        prices.pop()  # An optional second reference level is never an exit objective here.
    return bool(direction and direction == plan.get("direction") and not display_plan(plan)
                and (numeric(plan.get("score")) or 0) >= MIN_ENTRY_SCORE
                and 0 < (numeric(plan.get("hold")) or 0) <= 15 and all(prices)
                and all(direction * (b - a) > 0 for a, b in zip(prices, prices[1:]))
                and positive(plan.get("trigger")) and positive(plan.get("invalidation")))


def expiry_for(ctx, day, fast):
    if fast:
        return day.isoformat()
    feed = ctx.get("expirations", symbol=ctx.ticker)
    if first_listed_dte(feed, ctx.ticker, day, ctx.now) is not None:
        dte = next((value for value in listed_dtes(feed, day) if value > 0), None)
        if dte:
            return (day + timedelta(days=dte)).isoformat()
    return None


def candidate_contracts(chain, symbol, expiry, spot, direction, fast, now):
    right, root = (("call", "C") if direction > 0 else ("put", "P")), ("SPXW" if symbol == "SPX" else symbol)
    choices = []
    for row in fresh_option_rows(chain, symbol, expiry, now, max_age=QUOTE_AGE):
        code = row.get("contract")
        if row.get("type") != right[0] or row.get("multiplier") != 100 or not row.get("standard"):
            continue
        try:
            series, expires, side, strike = occ_info(code)
        except (DataError, ValueError, TypeError):
            continue
        if series != root or str(expires) != expiry or side != right[1] or strike != row.get("strike"):
            continue
        distance = direction * (strike / spot - 1)
        if (fast and not 0 < distance <= .005) or (not fast and abs(distance) > .0075):
            continue
        choices.append((abs(distance), spread_fraction(row), code, strike))
    return sorted(choices)


def snapshot_quotes(webull, codes, get_now=clock):
    """Fetch exact option codes so an open strike remains visible as spot moves."""
    result = {}
    if webull is None or getattr(getattr(webull, "settings", None), "endpoint", None) == "api.sandbox.webull.com":
        return result
    codes = sorted(set(codes))
    for offset in range(0, len(codes), 20):
        group = codes[offset:offset + 20]
        raw = webull._option_request("Paper option snapshots",
                                     webull._client().data.option_market_data.get_option_snapshot,
                                     symbols=",".join(group), category="US_OPTION")
        # A per-row zero delay must not mask adverse metadata on a response wrapper.
        rows, _ = unwrap(raw, verify_envelope=lambda row: clean_broker_record(row, "Webull"))
        now = get_now()
        seen, duplicates = set(), set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(contract_symbol(row) or "").replace(" ", "").upper()
            if code not in group:
                continue
            if code in seen:
                duplicates.add(code)
            seen.add(code)
            if not clean_option_book(row, "Webull"):
                continue
            at = time_or_none(row.get("quote_time"))
            delay = reported_delay(row)
            if delay is None:
                delay = reported_delay(raw, code)
            if not at or delay != 0 or not 0 <= (now - at).total_seconds() <= QUOTE_AGE:
                continue
            bid = positive(row.get("bid"))
            bid_size = numeric(row.get("bid_size"))
            ask = positive(row.get("ask"))
            if bid and (bid_size is None or bid_size >= 1) and (ask is None or ask >= bid):
                result[code] = {"at": at, "received_at": now, "bid": bid, "ask": ask,
                                "bid_size": bid_size, "ask_size": numeric(row.get("ask_size"))}
        for code in duplicates:
            result.pop(code, None)
    return result


def executable_quotes(webull, schwab, codes, get_now, *, accept=None):
    """Fetch exact contracts. An optional entry check must pass at either broker."""
    try:
        found = snapshot_quotes(webull, codes, get_now)
    except DataError:
        found = {}
    if accept is not None:
        found = {code: row for code, row in found.items() if accept(row)}
    missing = sorted(set(codes) - found.keys())
    if schwab is not None:
        for offset in range(0, len(missing), 20):
            group = missing[offset:offset+20]
            feed = schwab.get("paper_option_quotes", symbol=",".join(group))
            if feed.error or not feed.snapshot or feed.snapshot.meta.get("delay_minutes") != 0:
                continue
            for row in feed.rows:
                code, at = row.get("contract"), time_or_none(row.get("at"))
                bid, ask = positive(row.get("bid")), positive(row.get("ask"))
                size = numeric(row.get("bid_size"))
                if (code in group and at and 0 <= (get_now()-at).total_seconds() <= QUOTE_AGE
                        and bid and (ask is None or ask >= bid) and (size is None or size >= 1)):
                    quote = {**row, "at":at, "source":"Schwab",
                             "received_at":time_or_none(getattr(feed.snapshot, "received_at", None))}
                    if accept is None or accept(quote):
                        found[code] = quote
    return found


def skip(trade, reason):
    trade.update(state="SKIPPED", reason=reason)


def fill_cash_evidence(ctx, symbol, source, quote, earliest, gate):
    """Summarize the snapshot already consumed by chart_quote. Never poll a feed here."""
    cached = getattr(ctx, "__dict__", {})
    route = getattr(ctx, "price_provider", source)
    feed = None
    raw_at = None
    max_age = None
    source_issue = None
    if route == "Schwab":
        feed = cached.get("schwab_quote")
        raw_at = feed.obj.get("price_at") if feed else None
        state = cached.get("schwab_quote_state")
        if state in CASH_STATES and state != "FRESH QUOTE":
            source_issue = "STALE" if state == "AGED" else state
    elif route == "Webull":
        feed = (cached.get("webull_prices") or {}).get("quote")
        raw_at = (cached.get("webull_quality") or {}).get("price_time_utc")
        settings = getattr(cached.get("webull_store"), "settings", None)
        max_age = numeric(getattr(settings, "quote_max_age", None))
    elif route == "Tradytics":
        feed = cached.get("_quote_feed")
        row = quote_row(feed, symbol) if feed else {}
        raw_at = row.get("price_at") or row.get("time")
        max_age = 120  # Current regular-session cash quote limit in price_quote_issues.
        if (numeric(row.get("delay_minutes")) or 0) > 0:
            source_issue = "DELAYED"
        elif row.get("stale") is True:
            source_issue = "STALE"
    market_at = time_or_none((quote or {}).get("at") or raw_at)
    received = time_or_none(feed.snapshot.received_at) if feed and feed.snapshot else None
    issue = None
    if feed is not None:
        issue = error_code(feed) or feed_issue(feed, symbol, ctx.now, route, market_at)
    if not issue and not quote and feed is not None:
        if source_issue:
            issue = source_issue
        elif market_at is None:
            issue = "NO QUOTE"
        elif max_age is not None and (ctx.now - market_at).total_seconds() > max_age:
            issue = "STALE"
        else:
            issue = "UNVERIFIED"
    return {"checked_at": stamp(ctx.now), "required_from": stamp(earliest), "gate": gate,
            "expected_source": source if source in CASH_SOURCES else None,
            "cash_route": route if route in CASH_SOURCES else None,
            "market_at": stamp(market_at) if market_at else None, "received_at": stamp(received) if received else None,
            "chart_price": positive((quote or {}).get("price")) if gate != "source_mismatch" else None,
            "feed_issue": issue}


def strategy_only_trade(trade):
    return (trade.get("track", BASELINE) in EXECUTION_BOOKS and trade.get("symbol") in DEFAULT_MONITORED
            and (trade.get("plan", {}).get("contract_recommendation") or {}).get("strategy_only") is True)


def _profile_quote(row, code, now):
    received = time_or_none(row.get("received_at"))
    size = positive(row.get("bid_size"))
    return (row.get("contract", code) == code and row.get("source", "Webull") in ("Webull", "Schwab")
            and size and size.is_integer() and received and row["at"] <= received <= now)


def attempt_entry(trade, ctx, webull, halted, get_now=clock, *, remaining_risk=None, available_debit=None, available_contracts=2, pending_alert=None):
    plan, symbol, now = trade["plan"], trade["symbol"], ctx.now
    alert = time_or_none(trade["origin"])
    if getattr(ctx, "preview", False) or display_plan(plan):
        return skip(trade, "Synthetic data excluded from paper execution")
    strategy_only = strategy_only_trade(trade)
    profile = trade.get("track") in PROFILE_BOOKS
    rotation = trade.get("track") in ROTATION_BOOKS
    chart = trade.get("track") == CHART_MATCH
    comparison = standalone_comparison(trade)
    strict_book = requires_verified_book(trade)
    if comparison:
        rec = plan.get("contract_recommendation") or {}
        if (symbol not in DEFAULT_MONITORED or plan.get("symbol") != symbol or plan.get("session") != trade["session"]
                or not {"monitor", "paper", "ai"}.issubset(plan.get("monitor_features") or ())
                or not (plan.get("gemini") or {}).get("plan_id") or not plan.get("rank_contracts")
                or rec.get("capacity_track") != SHADOW or rec.get("daily_capacity_verified") is not True
                or rec.get("strategy_only") or rec.get("mode") == "paper_atm"):
            return skip(trade, "Invalid standalone A/B/C paper authorization or contract risk check")
    if (chart != (plan.get("strategy_family") == "Chart Match")
            or chart and (plan.get("setup") != CHART_MATCH or strategy_only or not chart_entries_enabled()
                          or (plan.get("contract_recommendation") or {}).get("capacity_track") != CHART_MATCH)
            or profile != (plan.get("strategy_family") == "Profile")
            or rotation != (plan.get("strategy_family") == "Rotation")
            or rotation and not rotation_enabled()
            or (profile or rotation) and (plan.get("setup") != trade["track"] or not strategy_only
                            or plan["contract_recommendation"].get("mode") != "paper_atm")):
        return skip(trade, "Invalid Trade Plan or unsupported option root")
    if not valid_plan(plan) or not is_security(symbol):
        return skip(trade, "Invalid Trade Plan or unsupported option root")
    bounds = rth_bounds(trade["session"])
    if not bounds or not bounds[0] <= now < bounds[1] or (now - alert).total_seconds() >= ENTRY_WINDOW:
        return skip(trade, "Fill window elapsed · " + trade["reason"])
    from target_room_ai import fill_issue
    if issue := fill_issue(getattr(ctx, "journal", None), plan, now):
        return skip(trade, issue)
    if plan.get("opening_fallback"):
        from kli_engine import opening_fallback_window
        if not opening_fallback_window(now, bounds):
            return skip(trade, "Opening broker-confirmation entry window elapsed")
    quote = ctx.chart_quote
    source = plan.get("source") or "Tradytics"
    earliest_cash = max(alert, time_or_none(plan.get("quote_at")) or alert)
    scoped = symbol in DEFAULT_MONITORED and (trade.get("track", BASELINE) in EXECUTION_BOOKS or comparison)
    retained = False
    if (not quote and scoped and symbol == "SPX" and source == "Schwab"
            and getattr(ctx, "ticker", None) == symbol and getattr(ctx, "price_provider", None) == source
            and not getattr(ctx, "paused", False)):
        from schwab_feed import verified_spx_quote_view
        feed = vars(ctx).get("schwab_quote")
        if feed and feed.error and (view := verified_spx_quote_view(feed, now)):
            quote = {"at": time_or_none(view.obj["price_at"]), "price": positive(view.obj["price"]), "source": source}
            retained = True
    cash_gate = "passed"
    if (getattr(ctx,"ticker",symbol) != symbol or getattr(ctx,"price_provider",source) != source
            or quote and quote.get("source",source) != source):
        cash_gate = "source_mismatch"
    elif not quote:
        cash_gate = "no_verified_quote"
    elif not 0 <= (now - quote["at"]).total_seconds() <= 45:
        cash_gate = "outside_age_window"
    elif quote["at"] < earliest_cash or (strict_book and quote["at"] == earliest_cash):
        cash_gate = "before_required_time"
    if scoped:
        evidence = fill_cash_evidence(ctx, symbol, source, quote, earliest_cash, cash_gate)
        trade["last_fill_cash"] = evidence
        if retained:
            evidence["cooldown_cache_used"] = True
        elif strict_book and cash_gate == "passed" and (not evidence["received_at"] or evidence["feed_issue"]):
            cash_gate = evidence["gate"] = "no_verified_quote"
    if cash_gate != "passed":
        trade["reason"] = ("Waiting for the originating ticker and cash price provider" if cash_gate == "source_mismatch"
                           else "Waiting for current underlying price")
        return
    side, spot = plan["direction"], quote["price"]
    if (side * (spot - plan["trigger"]) <= 0 or side * (spot - plan["stop"]) <= 0
            or (positive(plan.get("invalidation")) and side * (spot - plan["invalidation"]) <= 0)
            or side * (plan["tp1"] - spot) <= 0):
        return skip(trade, "Underlying no longer inside entry setup")
    if side * (plan["tp1"] - spot) + 1e-8 < required_room(plan) * side * (spot - plan["stop"]):
        return skip(trade, "Scenario reward/risk fell below the minimum at fill time")
    day, fast = now.astimezone(ET).date(), fast_setup(plan)
    ranking = plan.get("contract_recommendation") or {}
    selected = ranking.get("selected") or {}
    if not plan.get("structural_risk") or not positive(selected.get("risk_per_contract")):
        return skip(trade, "WAIT for a structural stop and stressed exact-contract valuation")
    spec, issue = approved_series(trade, now)
    if issue:
        return skip(trade, issue)
    if pending_alert is not None:
        pending_alert.emit("PENDING", trade, ENTRY_WINDOW)
    expiry = selected["expiry"]
    trade["reason"] = "Waiting for a fresh post-alert executable quote on the ranked contract"
    earliest = max(alert, time_or_none(ranking["origin"]))
    try_alternate = scoped
    fill_terms = None

    def entry_quote_fits(row):
        nonlocal fill_terms
        if row["at"] < earliest or (strict_book and row["at"] == earliest):
            return False
        if not row.get("ask"):
            remember_book(trade, spec.code, row, earliest, "missing_ask")
            return False
        if try_alternate and row.get("source") == "Schwab":
            received = row.get("received_at")
            if received is None or not row["at"] <= received <= get_now():
                remember_book(trade, spec.code, row, earliest, "invalid_receipt")
                return False
        if (strict_book or ranking.get("mode") == "paper_atm") and not (positive(row.get("bid_size")) and positive(row.get("ask_size"))):
            trade["reason"] = "Waiting for executable bid and ask size on the selected contract"
            remember_book(trade, spec.code, row, earliest, "missing_size")
            return False
        if strict_book and (not _profile_quote(row, spec.code, get_now()) or not positive(row.get("ask_size")).is_integer()
                        or abs((row["at"] - quote["at"]).total_seconds()) > QUOTE_AGE):
            remember_book(trade, spec.code, row, earliest, "unverified_book")
            return False
        if row["ask"] > selected["ask"]:
            trade["reason"] = "Executable ask exceeds the ranked entry limit"
            remember_book(trade, spec.code, row, earliest, "ask_above_limit")
            return False
        spread = spread_fraction(row)
        if spread is None or spread > .20:
            trade["reason"] = "Executable spread exceeds the 20% maximum"
            remember_book(trade, spec.code, row, earliest, "wide_spread")
            return False
        # Widening since selection reduces the stressed exit bid at this broker.
        extra = max(0., (row["ask"]-row["bid"])-(selected["ask"]-selected["bid"]))
        per = selected["risk_per_contract"] + extra*.75*spec.multiplier
        # ATM setups keep their single lot and structural exits. Account limits
        # apply to every entry, including a second reservation in the same poll.
        qty = min(1 if strategy_only else 2, available_contracts, new_fill_quantity(
            {**selected, "risk_per_contract":per, "multiplier":spec.multiplier}, row,
            None, None, FEE))
        if qty < 1:
            trade["reason"] = "Insufficient executable size or available contract slots"
            remember_book(trade, spec.code, row, earliest, "size_or_capacity")
            return False
        fill_terms = (qty, spread, per)
        remember_book(trade, spec.code, row, earliest, "passed")
        return True

    schwab = getattr(ctx, "schwab_store", None)
    tape = getattr(ctx, "__dict__", {}).get("paper_tape") if try_alternate else None
    trade.setdefault("first_book_check_at", stamp(get_now()))
    row = None
    if tape:
        for candidate in tape.books(spec.code, get_now()):
            if candidate["symbol"] == symbol and entry_quote_fits(candidate):
                row = candidate
                break
    from_tape = row is not None
    if row is None and trade.get("entry_audit") and try_alternate and webull is not None and isinstance(schwab, FeedStore):
        # Start the alternate first. FeedStore coalesces pending reads and respects
        # cooldowns. The ordinary check below still validates both books, Webull first.
        try:
            schwab.get("paper_option_quotes", symbol=spec.code)
        except DataError:
            pass
    if row is None:
        # During prefetch the worker can still process other entries and exits.
        # Keep the original exact-book fallback if the sampler is unavailable.
        waiting = tape and (get_now()-time_or_none(trade["first_book_check_at"])).total_seconds() < 1.25
        row = executable_quotes(None if waiting else webull, schwab, [spec.code], get_now,
                                accept=entry_quote_fits if try_alternate else None).get(spec.code)
    filled_at = get_now()
    if plan.get("opening_fallback") and not opening_fallback_window(filled_at, bounds):
        return skip(trade, "Opening broker-confirmation entry window elapsed during lookup")
    deadline = min(ceil_minute(alert) + timedelta(minutes=plan["hold"]), bounds[1] - timedelta(seconds=30),
                   spec.last_trade, spec.expires)
    if filled_at >= time_or_none(ranking["expires_at"]):
        return skip(trade, "Ranked contract expired during executable quote verification")
    if not quote["at"] <= filled_at < min(alert + timedelta(seconds=ENTRY_WINDOW), deadline):
        return skip(trade, "Entry window elapsed during lookup")
    if ((filled_at-quote["at"]).total_seconds() > 45 or not row
            or not 0 <= (filled_at-row["at"]).total_seconds() <= QUOTE_AGE):
        return
    if not try_alternate and not entry_quote_fits(row):
        return
    qty, spread, per = fill_terms
    trade.update(state="OPEN", reason="Tracking Trade Plan", qty=qty, remaining=qty,
                 fast=fast, dte=(datetime.fromisoformat(expiry).date() - day).days,
                 contract=spec.code, expiry=expiry, strike=spec.strike, spot=spot, spread=spread,
                 multiplier=spec.multiplier, cost=round((row["ask"]*spec.multiplier+FEE)*qty, 2), entry_ask=row["ask"], opened=stamp(filled_at),
                 entry_quote_at=stamp(row["at"]), entry_quote_source=row.get("source", "Webull"),
                 entry_path="prefetched" if from_tape else "lookup",
                 entry_latency_ms=round((filled_at-alert).total_seconds()*1000),
                 entry_quote_received_at=stamp(row["received_at"]) if row.get("received_at") else None,
                 entry_bid=row["bid"], entry_bid_size=row.get("bid_size"), entry_ask_size=row.get("ask_size"),
                 next_bar=stamp(ceil_minute(filled_at)),
                 mark_bid=row["bid"], mark_at=stamp(row["at"]), deadline=stamp(deadline),
                 last_trade_at=stamp(min(spec.last_trade, spec.expires)), current_stop=plan["stop"],
                 risk_limit=None, premium_stop_bid=stop_bid(row["ask"]), exit_status="HOLD", stop_history=[], estimated_risk=qty*per,
                 stressed_fill_bid=max(0.,row["ask"]-(per-2*FEE)/spec.multiplier))


def queue_exit(trade, at, reason):
    qty = 1 if reason == "TP1" else trade["remaining"]
    if reason == "TP1":
        trade["tp1_seen"] = True
        if (trade.get("track") not in ATM_BOOKS and trade.get("qty")==1 and trade["plan"].get("structural_risk")
                and trade["plan"].get("regime")=="Expanding"):
            trade.update(reason="TP1 reached with one contract in expansion; tracking TP2", exit_status="HOLD")
            return
    trade["exit_status"] = {"TP1":"TAKE PARTIAL PROFIT" if trade["remaining"] > 1 else "TP1",
                            "STOP":"STRUCTURAL STOP HIT","TIME LIMIT":"TIME EXIT"}.get(reason, reason)
    trade.update(exit_qty=qty, exit_at=stamp(at), exit_reason=reason, reason=f"{reason} · waiting for bid")


def full_exit_pending(trade):
    return trade.get("exit_qty", 0) >= trade["remaining"]


def price_exit(trade, ctx):
    now, plan = ctx.now, trade["plan"]
    if full_exit_pending(trade):
        return
    direction = plan["direction"]
    tp2 = None if trade.get("track") in ATM_BOOKS else plan["tp2"]
    cursor, deadline = (time_or_none(trade[k]) for k in ("next_bar", "deadline"))
    tightened_at = time_or_none(trade.get("runner_stop_from"))
    def protective_stop(observed):
        if tightened_at and observed >= tightened_at:
            return trade["spot"]
        return trade.get("current_stop", plan["stop"])

    try:
        prices = read_price(ctx)
    except DataError:
        prices = {"bars_usable":False}
    bars = prices["candles"] if prices["bars_usable"] else []
    opened = time_or_none(trade["opened"])
    policy = plan.get("structural_risk") or {}
    width = 3 if plan.get("regime") == "Expanding" else 1
    completed = [b for b in bars if policy and not b.get("forming") and b.get("closed", True)
                 and opened <= time_or_none(b["time_utc"]) <= now - MINUTE]
    swings = {t:v for v,t in pivots(chart_buckets(completed, width), direction, width)} if completed else {}
    for bar in bars:
        at = time_or_none(bar.get("time_utc"))
        if not at or at < cursor:
            continue
        closed = at + MINUTE
        if closed > min(now, deadline) or not bar.get("closed", True) or bar.get("forming"):
            break
        # Accept known later minutes even after a feed gap. Never invent a touch in a gap.
        trade["next_bar"] = stamp(closed)
        adverse, favorable = (bar["low"], bar["high"]) if direction == 1 else (bar["high"], bar["low"])
        if direction * (adverse - protective_stop(at)) <= 0:
            queue_exit(trade, closed, "STOP")
        elif positive(plan.get("invalidation")) and direction * (adverse - plan["invalidation"]) <= 0:
            queue_exit(trade, closed, "INVALIDATED")
        elif tp2 and direction * (favorable - tp2) >= 0:
            queue_exit(trade, closed, "TP2")
        elif not trade.get("tp1_seen") and direction * (favorable - plan["tp1"]) >= 0:
            queue_exit(trade, closed, "TP1")
        if full_exit_pending(trade):
            return
        if closed in swings and direction*(bar["close"]-trade["spot"]) >= abs(trade["spot"]-plan["stop"]):
            new = round(swings[closed]-direction*policy["buffer"], 2)
            if direction*(new-protective_stop(at)) > 0 and direction*(bar["close"]-new) > 0:
                reason = f"Confirmed favorable {width}m swing at {swings[closed]:.2f} after 1R progress"
                trade.update(current_stop=new, exit_status="TRAIL STOP", reason=reason)
                trade.setdefault("stop_history", []).append(dict(at=stamp(closed), stop=new, reason=reason))
    if now >= deadline:
        return queue_exit(trade, deadline, "TIME LIMIT")
    try:
        quote = ctx.chart_quote
    except DataError:
        quote = None
    if not quote or not opened <= quote["at"] < deadline or not 0 <= (now-quote["at"]).total_seconds() <= 45:
        return
    price = quote["price"]
    latest_adjustment = (trade.get("stop_history") or [{}])[-1].get("at")
    if latest_adjustment and quote["at"] < time_or_none(latest_adjustment):
        return
    if direction * (price - protective_stop(quote["at"])) <= 0:
        queue_exit(trade, quote["at"], "STOP")
    elif positive(plan.get("invalidation")) and direction * (price - plan["invalidation"]) <= 0:
        queue_exit(trade, quote["at"], "INVALIDATED")
    elif tp2 and direction * (price - tp2) >= 0:
        queue_exit(trade, quote["at"], "TP2")
    elif not trade.get("tp1_seen") and direction * (price - plan["tp1"]) >= 0:
        queue_exit(trade, quote["at"], "TP1")
    elif policy and not trade.get("exit_qty") and getattr(ctx,"journal",None):
        try:
            samples = [r["payload"] for r in ctx.journal.records(trade["symbol"], "exit_pressure",
                       scope=trade["session"], limit=8) if time_or_none(r["origin"]) <= now]
        except (sqlite3.Error, psycopg.Error, OSError):
            samples = []
        status = discretionary(trade, samples, now)
        if status == "EARLY EXIT":
            return queue_exit(trade, now, status)
        if status and (status != "HOLD" or trade.get("exit_status") == "WATCH EXIT"):
            trade["exit_status"] = status
        elapsed = (now-opened).total_seconds()/60
        progress = direction*(price-trade["spot"])
        selected = ((plan.get("contract_recommendation") or {}).get("selected") or {})
        theta = abs(numeric(selected.get("theta")) or 0)
        fast = "sweep" in str(plan.get("setup")).lower() or plan.get("range_reversal")
        fraction = (.40 if fast else .55) if trade.get("dte")==0 else (.65 if fast else .80)
        target_room = max(.01,(selected.get("target_premium") or trade["entry_ask"]) - trade["entry_ask"])
        carry_fraction = min(.15, theta * plan["hold"] / (1440 * target_room))
        stagnant = progress < .2*abs(plan["tp1"]-trade["spot"])
        if (status in ("WATCH EXIT","HOLD") and theta and stagnant and
                elapsed >= plan["hold"]*(fraction-carry_fraction) and
                (status=="WATCH EXIT" or (progress<=0 and not fast_setup(plan)))):
            queue_exit(trade, now, "TIME EXIT")


def option_pnl(trade, bid, qty):
    return round(qty * ((bid - trade["entry_ask"]) * trade.get("multiplier",100) - 2 * FEE), 2)


def update_trade(trade, ctx, quote, halted):
    now = ctx.now
    if now >= (time_or_none(trade.get("last_trade_at")) or rth_bounds(trade["expiry"])[1]):
        trade.update(state="UNRESOLVED", reason="Contract expired without a verified exit bid")
        return
    price_exit(trade, ctx)
    if not quote or quote["at"] < time_or_none(trade["opened"]):
        return
    strict_book = requires_verified_book(trade)
    if strict_book and not _profile_quote(quote, trade["contract"], now):
        return
    at, bid = quote["at"], quote["bid"]
    if at < time_or_none(trade["mark_at"]) or not 0 <= (now - at).total_seconds() <= QUOTE_AGE:
        return
    trade.update(mark_bid=bid, mark_at=stamp(at))
    if premium_stop_hit(trade["entry_ask"], bid) and not full_exit_pending(trade):
        queue_exit(trade, at, PREMIUM_STOP)
    if trade.get("track") not in EXPERIMENTS and trade["plan"].get("contract_recommendation") and not full_exit_pending(trade):
        try:
            view = reprice(trade, ctx, quote, FEE)
        except (TypeError, ValueError, ArithmeticError, DataError):
            view = None
        trade["position_scenario"] = view
    if "mae_per_contract" in trade:
        excursion = (bid - trade["entry_ask"]) * trade.get("multiplier",100)
        trade["mae_per_contract"] = min(trade["mae_per_contract"], excursion)
        trade["mfe_per_contract"] = max(trade["mfe_per_contract"], excursion)
    last_exit = time_or_none(trade.get("last_exit_quote"))
    if not trade.get("exit_qty") or (last_exit and at <= last_exit):
        return
    exit_at = time_or_none(trade["exit_at"])
    if at < exit_at or (strict_book and at == exit_at):
        return
    size = quote["bid_size"]
    qty = min(trade["exit_qty"], math.floor(size) if size is not None else 1)
    if qty <= 0:
        return
    trade["fills"].append({"at": stamp(now), "quote_at": stamp(at), "qty": qty, "bid": bid,
                           "pnl": option_pnl(trade, bid, qty), "reason": trade["exit_reason"]})
    if strict_book:
        trade["fills"][-1].update(source=quote.get("source", "Webull"), received_at=stamp(time_or_none(quote["received_at"])),
                                  bid_size=size, ask=quote.get("ask"))
    trade["last_exit_quote"] = stamp(at)
    trade["remaining"] -= qty
    trade["exit_qty"] -= qty
    if not trade["remaining"]:
        trade.update(state="CLOSED", closed=stamp(now), reason=trade["exit_reason"])
    elif not trade["exit_qty"]:
        trade["reason"] = "TP1 filled · tracking remaining contract"
        if (not trade["plan"].get("structural_risk") and trade.get("track") == POLICY and trade["exit_reason"] == "TP1"
                and trade["plan"]["adaptive_exit"]["profile"] in ("Ordinary trend", "Range rotation")):
            # Use the actual underlying fill reference and only later observations.
            trade["runner_stop_from"] = stamp(now + timedelta(microseconds=1))
            trade["reason"] = "TP1 filled · runner protected at underlying entry"


def realized(trade):
    return round(sum(fill["pnl"] for fill in trade["fills"]), 2)


def unrealized(trade, now):
    at = time_or_none(trade.get("mark_at"))
    if trade["state"] == "OPEN" and at and 0 <= (now - at).total_seconds() <= QUOTE_AGE:
        return option_pnl(trade, trade["mark_bid"], trade["remaining"])
    return None


class SessionRisk:
    """Realized P/L today, current bid marks, and uncommitted modeled stop risk for each paper book."""

    def __init__(self):
        books = LOSS_KEYS
        self.pnl = dict.fromkeys(books, 0.)
        self.reserved = dict.fromkeys(books, 0.)
        self.unmarked = set()
        self.debit = dict.fromkeys(books, 0.)
        self.contracts = dict.fromkeys(books, 0)

    def include(self, row, now):
        track = row.get("track", BASELINE)
        day = now.astimezone(ET).date()
        self.pnl[track] += sum(fill["pnl"] for fill in row["fills"]
                               if time_or_none(fill["at"]).astimezone(ET).date() == day)
        if row["state"] == "OPEN":
            self.contracts[track] += row["remaining"]
            self.debit[track] += (row["entry_ask"] * row.get("multiplier", 100) + FEE) * row["remaining"]
            mark = unrealized(row, now)
            if mark is None:
                self.unmarked.add(track)
            else:
                self.pnl[track] += mark
            self.reserved[track] += open_risk(row, FEE)
        self.pnl[track] = round(self.pnl[track], 2)

    def buying_power(self, track):
        books = ACTIVE_BOOKS if track in ACTIVE_BOOKS else (track,)
        return None, max(0, 2 - sum(self.contracts[t] for t in books))

    def remaining(self, track, halted):
        """None with no issue means unlimited dollars. Slots and quote integrity still apply."""
        books = ACTIVE_BOOKS if track in ACTIVE_BOOKS else (track,)
        if self.unmarked.intersection(books):
            return None, "Waiting for fresh executable bid marks on open paper positions"
        if not self.buying_power(track)[1]:
            return 0., "Open positions consume the two-contract limit"
        return None, ""


def ledger_risk(book, db, now):
    midnight = now.astimezone(ET).replace(hour=0, minute=0, second=0, microsecond=0)
    totals = SessionRisk()
    for trials in (False, True):
        for row in book.rows(db, "WHERE state='OPEN' OR updated>=?", stamp(midnight), trials=trials):
            totals.include(row, now)
    for row in book.rows(db, "WHERE state='OPEN' OR updated>=?", stamp(midnight), budgets=True):
        totals.include(row, now)
    return totals


def ranking_capacity(journal, now, track):
    """Verify worker freshness and simultaneous contract slots without monetary limits."""
    if not journal:
        return None, "Paper risk ledger unavailable", None
    book = PaperLedger(journal)
    try:
        with journal.connection() as db:
            heartbeat = time_or_none(book.meta(db, "heartbeat"))
            # Observe the live ledger clock after reading the independently updated heartbeat.
            now = now() if callable(now) else now
            if not heartbeat or not 0 <= (now - heartbeat).total_seconds() <= HEARTBEAT_MAX_AGE:
                return None, "Waiting for a current paper worker heartbeat", None
            risk = ledger_risk(book, db, now)
            capacity, issue = risk.remaining(track, {})
            return capacity, issue, risk.buying_power(track)
    except (OSError, sqlite3.Error, psycopg.Error, ValueError, TypeError, KeyError):
        return None, "Paper risk ledger unreadable", None


class PaperWorker:
    push = None

    def __init__(self, ledger, webull, tradytics, get_now=clock, *, schwab=None, permission_check=None):
        self.ledger, self.webull, self.tradytics, self.get_now = ledger, webull, tradytics, get_now
        self.schwab = schwab
        self.permission_check = permission_check
        self._qd8 = None
        if os.getenv("QD8_ENABLE") == "PAPER_ONLY":
            try:
                from qd_mirror8.publisher import configured
                self._qd8 = configured()
                print("QD8 paper observation configured, regular sessions only", flush=True)
            except Exception:
                print("QD8 paper observation disabled", flush=True)

    def permits_entry(self, trade):
        if standalone_comparison(trade):
            return self.permission_check is not None and all(
                self.permission_check(trade["symbol"], f) for f in ("monitor", "paper", "ai"))
        if trade.get("track") in INDEPENDENT_BOOKS:
            enabled = (chart_entries_enabled if trade["track"] == CHART_MATCH else
                       rotation_enabled if trade["track"] in ROTATION_BOOKS else profile_entries_enabled)
            return (enabled() and self.permission_check is not None
                    and all(self.permission_check(trade["symbol"], f) for f in ("monitor", "paper")))
        if self.permission_check is None:
            return True
        return self.permission_check(trade["symbol"], "paper") and (
            trade.get("track") != SHADOW or self.permission_check(trade["symbol"], "ai"))

    def poll(self, assert_lock=lambda: None):
        """Return true if an authorized live reservation still awaits its first book."""
        retry_entry = False
        book, now = self.ledger, self.get_now()
        day = now.astimezone(ET).date()
        with book.journal.connection() as db:
            timing.timed("ALL", "ingest", book.ingest, db)
            active = book.rows(db, "WHERE state IN ('OPEN','PENDING')")
            if self._qd8 is not None or self.push:
                primary = tuple(active)
            if self.push:
                previous = {id(t): len(t.get("fills", ())) for t in primary if t["state"] == "OPEN"}
            active.extend(book.rows(db, "WHERE state='OPEN'", trials=True))
            active.extend(book.rows(db, "WHERE state='OPEN'", budgets=True))
            holds = [json.loads(row[0]) for row in db.execute("SELECT body FROM qd_hold_trial WHERE state='OPEN'")]
            recent_closed = book.rows(db, "WHERE session=? AND state='CLOSED' AND updated>=?", str(day),
                                      stamp(now-timedelta(minutes=19)))
        if self._qd8 is not None:
            self._qd8.tick(primary, initial=True)
        settings = book.journal.records("DESK","watch_permissions",scope="watchlist",limit=1)
        config = settings[0]["payload"] if settings else None
        members = config.get("paper") if isinstance(config, dict) else None
        paper_allowed = {s for s in members if is_security(s)} if isinstance(members, list) else (set() if settings else None)
        monitored = config.get("monitor") if isinstance(config, dict) else None
        profile_allowed = {s for s in paper_allowed or () if isinstance(monitored, list) and s in monitored}
        open_rows = [trade for trade in active if trade["state"] == "OPEN"]
        follow = [t for t in recent_closed if t["plan"].get("structural_risk") and
                  now <= time_or_none(t["deadline"])+timedelta(minutes=2)]
        observed = open_rows + follow
        current_holds = [t for t in holds if t["session"] == str(day)]
        tape = getattr(self, "tape", None)
        pending = []
        if tape and session_state(now)["status"] == "OPEN":
            pending = [t for t in active if t["state"] == "PENDING" and t["symbol"] in profile_allowed
                       and self.permits_entry(t) and tape.allowed(t["symbol"])]
            try:
                tape.reserve(pending, observed + current_holds, now)
                if self.webull and pending:
                    self.webull.expedite_paper_cash({t["symbol"] for t in pending if t["plan"].get("source") == "Webull"}, tape.ready)
                if self.schwab:
                    for sym in {t["symbol"] for t in pending if t["plan"].get("source") == "Schwab"}:
                        self.schwab.expedite_paper_cash(sym, tape.ready)
            except Exception as exc:
                print(f"Paper prefetch unavailable ({type(exc).__name__})", flush=True)
                tape = None
        symbols = sorted({t["symbol"] for t in active+follow+current_holds if t["plan"].get("source") == "Webull"})
        try:
            snapshots = self.webull.prices(symbols) if self.webull and symbols else {}
        except DataError:
            snapshots = {}
        quotes = {}
        if (observed or current_holds) and session_state(now)["status"] == "OPEN":
            codes = {row["contract"] for row in observed + current_holds}
            if tape:
                for code in codes:
                    if books := tape.books(code, self.get_now()):
                        quotes[code] = max(books, key=lambda q:q["at"])
            if missing := sorted(codes - quotes.keys()):
                try:
                    quotes.update(executable_quotes(self.webull, self.schwab, missing, self.get_now))
                except DataError:
                    pass

        # Existing books can mark an unsized bid. Independent books need verified size,
        # so check the other venue without replacing any shared account quote.
        profile_quotes = {}
        codes = {t["contract"] for t in open_rows if requires_verified_book(t)}
        if codes and self.schwab and quotes:
            checked = self.get_now()
            missing = sorted(c for c in codes if c in quotes and quotes[c].get("source", "Webull") == "Webull"
                             and not _profile_quote(quotes[c], c, checked))
            if missing:
                try:
                    profile_quotes = executable_quotes(None, self.schwab, missing, self.get_now)
                except DataError:
                    pass

        def current_quote(trade):
            code = trade["contract"]
            if requires_verified_book(trade):
                return profile_quotes.get(code, quotes.get(code))
            return quotes.get(code)

        def desk(trade):
            symbol = trade["symbol"]
            return Desk(symbol, self.get_now(), self.tradytics, False, False, None, True,
                        trade["plan"].get("source") or "Tradytics",
                        journal=book.journal, webull_store=self.webull, webull_prices=snapshots.get(symbol), schwab_store=self.schwab)

        for trade in open_rows:
            try:
                update_trade(trade, desk(trade), current_quote(trade), False)
            except DataError:
                trade["reason"] = "Waiting for verified market data"
        assert_lock()
        with book.journal.connection() as db:
            for t in observed:
                q = current_quote(t)
                if not q or t.get("track") in (*EXPERIMENTS, POLICY) or not t["plan"].get("structural_risk"):
                    continue
                try:
                    underlying = desk(t).chart_quote
                except DataError:
                    continue
                if not underlying or abs((q["at"]-underlying["at"]).total_seconds()) > 10:
                    continue
                point = dict(at=stamp(q["at"]), bid=q["bid"], ask=q.get("ask"), size=q.get("bid_size"),
                             spot=underlying["price"], spot_at=stamp(underlying["at"]))
                book.execute(db, "INSERT INTO qd_exit_observation VALUES (?,?,?) ON CONFLICT DO NOTHING",
                             t["id"],point["at"],dump(point))
            for trade in open_rows:
                book.save(db, trade, self.get_now())
            risk = ledger_risk(book, db, self.get_now())
        if self._qd8 is not None:
            self._qd8.tick(row for row in primary if row["state"] in ("OPEN", "CLOSED"))

        if self.push:
            for row in primary:
                if id(row) in previous:
                    if len(row.get("fills", ())) > previous[id(row)]:
                        self.push.emit("EXIT", row)
                    elif row["state"] == "UNRESOLVED":
                        self.push.emit("UNRESOLVED", row)

        shadow_open = {t["symbol"] for t in open_rows if t["state"] == "OPEN" and t.get("track") == SHADOW}
        account_open = {t["symbol"] for t in open_rows if t["state"] == "OPEN" and t.get("track", BASELINE) in ACTIVE_BOOKS}
        independent_open = {(t["track"], t["symbol"]) for t in open_rows
                            if t["state"] == "OPEN" and t.get("track") in INDEPENDENT_BOOKS}
        for trade in active:
            if trade["state"] != "PENDING":
                continue
            track = trade.get("track", BASELINE)
            checked_ns = None
            try:
                if (trade["plan"].get("standalone_abc") and
                        (not book.comparison_advisor or not (trade["plan"].get("gemini") or {}).get("plan_id"))):
                    skip(trade, "Standalone ABC comparison disabled or scenario ID missing")
                elif track in ROTATION_BOOKS and not rotation_enabled():
                    skip(trade, "New rotation paper entries are paused")
                elif track in PROFILE_BOOKS and not profile_entries_enabled():
                    skip(trade, "New profile paper entries are paused")
                elif track == CHART_MATCH and not chart_entries_enabled():
                    skip(trade, "New chart match paper entries are paused")
                elif track in INDEPENDENT_BOOKS and trade["symbol"] not in profile_allowed:
                    skip(trade, "Paper trading disabled for ticker")
                elif (track, trade["symbol"]) in independent_open:
                    skip(trade, "Another position is open for this chart match and ticker" if track == CHART_MATCH
                         else "Another position is open for this independent setup and ticker")
                elif not self.permits_entry(trade):
                    trade["reason"] = "Waiting for fresh watchlist permission for this ticker"
                    if now-time_or_none(trade["origin"]) >= timedelta(seconds=ENTRY_WINDOW):
                        skip(trade, "Fill window elapsed without fresh watchlist permission")
                elif track == KLI and os.getenv("QD_KLI_NEW_ENTRIES", "true").strip().lower() not in ("1","true","yes"):
                    skip(trade, "New KLI paper entries are paused")
                elif (track == KLI and not paper_allowed) or (paper_allowed is not None and trade["symbol"] not in paper_allowed):
                    skip(trade, "Paper trading disabled for ticker")
                elif track == SHADOW and trade["symbol"] in shadow_open:
                    skip(trade, "Another Gemini paper position is open for this ticker")
                elif track in ACTIVE_BOOKS and trade["symbol"] in account_open:
                    skip(trade, "An active account strategy already holds this ticker")
                else:
                    available, issue = risk.remaining(track, {})
                    if issue and available is None and trade["plan"].get("rank_contracts"):
                        trade["reason"] = issue
                        if now - time_or_none(trade["origin"]) >= timedelta(seconds=ENTRY_WINDOW):
                            skip(trade, "Fill window elapsed · " + issue)
                    else:
                        debit, contracts = risk.buying_power(track)
                        ctx = desk(trade)
                        if tape and trade in pending:
                            ctx.paper_tape = tape
                        first = "first_fill_check" not in trade
                        trade.setdefault("first_fill_check", stamp(self.get_now()))
                        if first and trade.get("entry_audit"):
                            checked_ns = time.monotonic_ns()
                        attempt_entry(trade, ctx, self.webull, False, self.get_now, remaining_risk=available,
                                      available_debit=debit, available_contracts=contracts,
                                      **({"pending_alert": self.push} if self.push else {}))
                        if tape and trade in pending and trade["state"] == "PENDING" and approved_series(trade, self.get_now())[0]:
                            retry_entry = True
                        elif trade.get("entry_audit") and trade["state"] == "PENDING" and not trade.get("first_book_recorded"):
                            # Quotes refresh asynchronously. Recheck until the first
                            # post-reservation book only, never past rank expiry.
                            if not trade.get("_entry_observations") and approved_series(trade, self.get_now())[0]:
                                retry_entry = True
                    if trade["state"] == "OPEN":
                        excursion = (trade["mark_bid"] - trade["entry_ask"]) * trade.get("multiplier",100)
                        trade.update(mae_per_contract=min(0., excursion), mfe_per_contract=max(0., excursion))
            except DataError:
                trade["reason"] = "Webull or market feed temporarily unavailable"
            assert_lock()
            with book.journal.connection() as db:
                scenario = trade["plan"].get("gemini") or {}
                if trade["state"] == "OPEN" and not self.permits_entry(trade):
                    trade = json.loads(book.execute(db,"SELECT body FROM qd_paper_trade WHERE id=?",trade["id"]).fetchone()[0])
                    skip(trade, "Watchlist permission changed during paper fill verification")
                validator = book.advisor or (book.comparison_advisor if trade["plan"].get("standalone_abc") else None)
                if track == SHADOW and scenario and validator and trade["state"] == "OPEN":
                    validator.lock_plan(db,trade["symbol"],trade["session"])
                    active_plan = validator.session_plan(db,trade["symbol"],trade["session"])
                    if not active_plan or active_plan["state"] != "ready" or active_plan["id"] != scenario["plan_id"]:
                        trade = json.loads(book.execute(db,"SELECT body FROM qd_paper_trade WHERE id=?",trade["id"]).fetchone()[0])
                        skip(trade,"Scenario superseded before the paper fill")
                if track in ACTIVE_BOOKS and trade["state"] == "OPEN":
                    account_open.add(trade["symbol"])
                if track in INDEPENDENT_BOOKS and trade["state"] == "OPEN":
                    independent_open.add((track, trade["symbol"]))
                if track == SHADOW and trade["state"] == "OPEN":
                    shadow_open.add(trade["symbol"])
                risk.include(trade, self.get_now())
                saved_at = self.get_now()
                save_entry_events(book.journal, db, trade, saved_at)
                book.save(db, trade, saved_at)
                if trade["state"] == "OPEN":
                    start_hold_trials(book, db, trade)
                trial = begin_exit_trial(book, db, trade, False, self.get_now(), risk=risk)
                if trial and trial["state"] == "OPEN":
                    risk.include(trial, self.get_now())
            if checked_ns is not None:
                family = ("original" if track == BASELINE else "early" if track == EARLY else
                          "profile" if track in PROFILE_BOOKS else "rotation" if track in ROTATION_BOOKS else None)
                timing.report_first(trade, family, checked_ns)
            if self._qd8 is not None:
                self._qd8.tick((trade,))
            if self.push and trade["state"] in ("OPEN", "SKIPPED"):
                self.push.emit("FILLED" if trade["state"] == "OPEN" else "CANCELLED", trade)
        for trial in holds:
            try:
                update_hold_trial(trial, desk(trial), quotes.get(trial["contract"]), False)
            except DataError:
                trial["coverage_gap"] = True
            assert_lock()
            with book.journal.connection() as db:
                book.execute(db, "UPDATE qd_hold_trial SET state=?,body=? WHERE parent_id=? AND minutes=?",
                             trial["state"], dump(trial), trial["id"], trial["hold_minutes"])
        with book.journal.connection() as db:
            book.set_meta(db, "heartbeat", stamp(self.get_now()))
        return retry_entry

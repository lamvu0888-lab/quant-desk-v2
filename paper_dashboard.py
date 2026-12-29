"""Separate Streamlit app and background worker for paper trading."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import os
import signal
from pathlib import Path
import sqlite3
import psycopg
import sys
from threading import Event
import time

from dotenv import dotenv_values

from adaptive_exits import performance_by_profile
from gemini_advisor import AdvisorQueue, BASELINE, SHADOW, OpenAIAdvisor, configured_advisor
from gemini_views import paper_comparison
from early_flow import EARLY, STANDARD
from entry_comparison import paired_entries, summarize
from instrument_universe import DEFAULT_MONITORED
from market_session import ET, active_session, rth_bounds, session_state
from paper_engine import HEARTBEAT_MAX_AGE, PaperLedger, PaperWorker, clock, option_pnl, realized, stamp, unrealized
from paper_review import day_report
from profile_books import PROFILE_BOOKS
from rotation import BOOKS as ROTATION_BOOKS
from chart_match_strategy import NAME as CHART_MATCH
from research_journal import Journal
from settings import Settings
from terminal_data import eastern_timestamp, time_or_none
from tradytics_feed import FeedStore, TradyticsClient
from webull_feed import WebullFeedStore
from schwab_feed import feed_store as make_schwab_store

ROOT = Path(__file__).resolve().parent
LOCAL = dotenv_values(ROOT / ".env")


def config(name, default=""):
    return os.getenv(name) or LOCAL.get(name) or default


def _swing_quote_reader(webull, schwab, get_now):
    """Only the five-minute Swing lane waits for an outstanding Schwab batch."""
    from paper_engine import executable_quotes
    from tradytics_feed import Feed
    from v3_provenance import simulated_feed

    class SwingBooks:
        def get(self, name, *, symbol):
            # One normal request, then cache-only reads. Without this wait a
            # cold book would not be seen until the next poll, when it is stale.
            feed = schwab.get(name, symbol=symbol)
            deadline = time.monotonic() + 3
            while feed.loading and time.monotonic() < deadline:
                time.sleep(.05)
                feed = schwab.get(name, symbol=symbol, paused=True)
            if (feed.loading or simulated_feed(feed) or
                    feed.snapshot and feed.snapshot.meta.get("source") != "Schwab"):
                return Feed()
            return feed

    books = SwingBooks() if schwab is not None else None

    def read(codes, accept):
        return executable_quotes(webull, books, codes, get_now,
                                 accept=lambda row: bool(row.get("received_at")) and accept(row))

    return read


def run_worker(once=False):
    stopping = Event()
    previous = signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    try:
        _serve_worker(once, stopping)
    finally:
        signal.signal(signal.SIGTERM, previous)


def _serve_worker(once, stopping):
    journal = Journal(path=config("MONITOR_JOURNAL_PATH"), dsn=config("MONITOR_JOURNAL_DSN"), initialize=False)
    ledger = PaperLedger(journal)
    with ledger.lock(stopping=None if once else stopping) as assert_lock:
        if assert_lock is None or stopping.is_set():
            return
        # Keep this session lock until active tasks have drained and the worker is closed.
        journal.initialize()
        _run_active_worker(journal, ledger, assert_lock, once, stopping)


def _regular_scan_due(now, previous):
    """Start one regular-session pass per minute after the completed-bar feeds settle."""
    # Scheduling 60s from each actual start accumulates polling/ledger latency
    # and eventually skips bars. A delayed pass must never trigger a catch-up burst.
    if now.second < 12:
        return False
    return previous is None or (previous < now.replace(second=0, microsecond=0)
                                and now - previous >= timedelta(seconds=30))


def _wait_for_poll(stopping, entry_ready, retry_entry, next_warm):
    """Wake the single ledger owner on commit and recheck asynchronous prices promptly."""
    if session_state()["status"] != "OPEN":
        stopping.wait(15)
        return
    now = time.monotonic()
    deadline = now + (1 if retry_entry else 5)
    if next_warm > now:
        deadline = min(deadline, next_warm)
    # SIGTERM sets only stopping, so bound how long we wait on the other event.
    while not stopping.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0 or entry_ready.wait(min(remaining, .25)):
            return


def _run_active_worker(journal, ledger, assert_lock, once, stopping):
    key = config("TRADYTICS_API_KEY")
    app_key, secret = config("WEBULL_APP_KEY"), config("WEBULL_APP_SECRET")
    settings = Settings.load(config)
    schwab = make_schwab_store(config)
    webull_ready = bool(app_key and secret and settings.endpoint == "api.webull.com")
    if not key or not (webull_ready or schwab):
        raise SystemExit("Paper simulation requires Tradytics and a production Webull or Schwab market-data connection.")
    advisor = client = None
    try:
        client = configured_advisor(journal, config)
        if client:
            advisor = AdvisorQueue(journal)
            advisor.start()
    except Exception as exc:
        print(f"AI advisor setup unavailable ({type(exc).__name__}). Check the model and journal permissions.", flush=True)
        advisor = client = None
    target_room_enabled = isinstance(client, OpenAIAdvisor) and config("QD_AI_TARGET_ROOM", "true").strip().lower() in ("1", "true", "yes")
    scheduler_requested = config("QD_PAPER_ABC_SCHEDULER").strip().lower() in ("1", "true", "yes")
    comparison_entries = scheduler_requested and config("QD_PAPER_ABC_COMPARISON_ENTRIES").strip().lower() == "true"
    ledger.advisor = None if scheduler_requested else advisor
    ledger.comparison_advisor = None
    webull = WebullFeedStore(settings, app_key, secret, config("WEBULL_REGION", "us")) if webull_ready else None
    tradytics = FeedStore(TradyticsClient(key, config("TRADYTICS_AUTH_MODE", "query")))

    last_review = None
    reviews = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-paper") if advisor else None
    pending = None
    swing = swing_pool = swing_task = None
    next_swing = 0.0
    scheduler = scan_pool = scan_task = None
    watchlist = watch_pool = watch_task = None
    next_scan = 0.0
    last_regular_scan = None
    next_warm = 0.0
    next_advice = 0.0
    entry_ready = Event()
    research = None
    next_research = 0.0
    next_chart_cleanup = 0.0
    lab_future = None
    next_lab = 0.0
    research_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paper-session-review") if not once and journal.dsn else None

    lab_pool = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="research-lab")
                if research_pool and config("QD_BACKTEST_LAB", "1").lower() not in ("0", "false", "off") else None)

    def fresh_permission(symbol, feature):
        return watchlist is not None and watchlist.allows(symbol, feature)

    worker = PaperWorker(ledger, webull, tradytics, schwab=schwab, permission_check=fresh_permission)
    if not once:
        try:
            from paper_push import start
            worker.push = start()
        except Exception:
            print("QD_PUSH inactive - initialization failed", flush=True)
    tape = None
    futures_stream = None
    futures_pool = futures_task = futures_fast = None
    next_futures = 0.0
    if (not once and getattr(getattr(schwab,"client",None),"supports_futures_proxy",False) is True
            and config("QD_SCHWAB_FUTURES_STREAM","true").lower() in ("1","true","yes")):
        from schwab_stream import FuturesStream
        futures_stream = FuturesStream(schwab.client.tokens)
        schwab.paper_stream = futures_stream

    def process_advice():
        if stopping.is_set():
            return False
        allowed = watchlist.symbols("ai") if watchlist else ()
        if not allowed:
            return False
        if not scheduler_requested:
            ledger.queue_reviews(allowed_symbols=allowed)
        allowed = watchlist.symbols("ai")
        return advisor.process_one(client, clock, plan_symbols=(allowed if scheduler else ()) if scheduler_requested else None,
                                   allowed_symbols=allowed, target_room_enabled=target_room_enabled)

    try:
        ledger.start(clock())
        print("Paper worker connected to the Trade Plan journal.", flush=True)
        from paper_watchlist import PaperWatchlist, watchlist_source
        try:
            source = watchlist_source(config)
        except ValueError:
            source = None
        watchlist = PaperWatchlist(journal, source)
        if once:
            watchlist.refresh(clock)
        else:
            watch_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paper-watchlist")
        if research_pool:
            from paper_abc_scheduler import context_window, paper_closeout, scan_plans
            from v3_daily import paper_daily
            preference = {"auto": "Auto", "webull": "Webull", "schwab": "Schwab",
                          "tradytics": "Tradytics"}.get(config("MONITOR_PRICE_SOURCE", "Auto").strip().lower(), "Auto")
            scan_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paper-abc-schedule")
            print("Paper session review and permission-gated KLI paper scanning enabled.", flush=True)
        if scan_pool and config("QD_PAPER_TAPE", "true").lower() not in ("0", "off", "false"):
            from paper_tape import PaperTape
            tape = PaperTape(journal, watchlist, schwab, webull, entry_ready)
            worker.tape = tape
            watchlist.paper_tape = tape
            tape.start()
            print("Paper quote recorder started (regular hours, watchlist gated).", flush=True)
        if not once and scheduler_requested:
            if not advisor or not journal.dsn:
                print("Paper A/B/C scheduler requires an enabled advisor and shared PostgreSQL journal.", flush=True)
            else:
                try:
                    from gemini_strategy import ScenarioMonitor
                    from paper_abc_scheduler import context_window, scan_plans
                    preference = {"auto": "Auto", "webull": "Webull", "schwab": "Schwab",
                                  "tradytics": "Tradytics"}.get(config("MONITOR_PRICE_SOURCE", "Auto").strip().lower(), "Auto")
                    scheduler = ScenarioMonitor(journal, webull=webull, schwab=schwab)
                    print("Paper A/B/C scheduler enabled for permitted tickers.", flush=True)
                except Exception as exc:
                    print(f"Paper A/B/C scheduler setup failed ({type(exc).__name__}).", flush=True)
        # Do not accept pending comparison entries if initialization failed.
        comparison_entries = comparison_entries and scheduler is not None
        ledger.comparison_advisor = advisor if comparison_entries else None
        watchlist.abc_scheduler = scheduler is not None
        watchlist.abc_comparison_entries = comparison_entries
        if scheduler:
            print("Standalone A/B/C paper comparison entries " +
                  ("enabled for permitted tickers." if comparison_entries else "disabled."), flush=True)
        if not once and journal.dsn and config("QD_SWING_ENABLED").strip().lower() in ("1", "true", "yes"):
            try:
                from swing_leaps import Worker as SwingWorker
                from swing_market_data import SwingMarketData

                swing_quotes = _swing_quote_reader(webull, schwab, clock)
                swing = SwingWorker(journal, SwingMarketData(tradytics.client, schwab, webull), config,
                                    entry_option_quotes=swing_quotes, exit_option_quotes=swing_quotes)
                swing.push = getattr(worker, "push", None)
                swing_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="swing-leaps")
                print("Swing & LEAPS scanner enabled; separate simulation only.", flush=True)
            except Exception as exc:
                print(f"Swing & LEAPS setup unavailable ({type(exc).__name__}).", flush=True)
        if not once and journal.dsn and config("QD_FUTURES_LAB", "1").strip().lower() in ("1","true","yes"):
            if config("QD_FUTURES_FAST_EXECUTION", "1").strip().lower() in ("1","true","yes"):
                from futures_lab.fast_execution import FastPaperExecution
                fast_exits = config("QD_FUTURES_FAST_EXITS", "1").strip().lower() in ("1","true","yes")
                parity = config("QD_FUTURES_PARITY", "1").strip().lower() in ("1","true","yes")
                futures_fast = FastPaperExecution(journal,webull,schwab,clock,assert_lock,stopping,
                                                  fast_exits=fast_exits,parity=parity,
                                                  advisor=client if config("QD_FUTURES_PARITY_AI", "1").strip().lower() in ("1","true","yes") else None)
                futures_fast.start()
                print(f"Futures Lab MES/MNQ: 250ms paper pending checks; fast exits={fast_exits}; parity research={parity}; bounded quote fetch; 15s scans.",flush=True)
            else:
                from futures_lab.worker import cycle as futures_cycle
                futures_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="futures-paper-lab")
                print("Futures Lab MES/MNQ enabled; independent PAPER ONLY books.", flush=True)
        while not stopping.is_set():
            assert_lock()
            if futures_pool and (futures_task is None or futures_task.done()) and time.monotonic() >= next_futures:
                if futures_task is not None and futures_task.exception() is not None:
                    print(f"Futures Lab cycle failed ({type(futures_task.exception()).__name__}).", flush=True)
                next_futures = time.monotonic() + 15
                futures_task = futures_pool.submit(futures_cycle,journal,webull,schwab,clock(),assert_lock,stopping)
            if (watch_pool and (watch_task is None or watch_task.done()) and time.monotonic() >= watchlist.next_attempt):
                watch_task = watch_pool.submit(watchlist.refresh, clock)
            if swing_pool and (swing_task is None or swing_task.done()) and time.monotonic() >= next_swing:
                if swing_task is not None:
                    error = swing_task.exception()
                    if error:
                        from tradytics_feed import FeedError
                        issue = error.status if isinstance(error, FeedError) else type(error).__name__
                        print(f"Swing & LEAPS cycle: {issue}.", flush=True)
                next_swing = time.monotonic() + 300
                swing_task = swing_pool.submit(swing.poll)
            retry_entry = False
            try:
                # Clear before polling. Any commit during the poll wakes the next pass.
                entry_ready.clear()
                if scan_pool and watchlist.ready() and time.monotonic() >= next_warm:
                    from paper_abc_scheduler import warm_paper_inputs
                    warm_paper_inputs(watchlist, webull, schwab, tradytics, clock())
                    next_warm = time.monotonic() + 5
                retry_entry = worker.poll(assert_lock)
                if stopping.is_set():
                    break
                now = clock()
                session = active_session(now)
                opened, closed = rth_bounds(session)
                if now < closed:
                    session = active_session(opened - timedelta(seconds=1))
                if last_review != session and watchlist.ready():
                    with journal.connection() as db:
                        review_key = "review:" + str(session)
                        review = ledger.meta(db, review_key)
                        if review is None:
                            baseline = [r for r in ledger.rows(db) if r.get("track", BASELINE) == BASELINE]
                            ml = set(watchlist.symbols("ml"))
                            review = day_report(baseline, session, ml_symbols=ml)
                        if "paper_evidence" not in review:
                            from paper_evidence import session_report
                            review["paper_evidence"] = {}
                            for symbol in sorted(set(watchlist.symbols("paper")).intersection(("SPX", "SPY", "QQQ"))):
                                evidence = session_report(db, journal.sql, symbol, session)
                                review["paper_evidence"][symbol] = {
                                    k: evidence[k] for k in ("scan_count", "first_scan_et", "last_scan_et", "phases", "gates", "comparison")}
                                review["paper_evidence"][symbol].update(candidates=len(evidence["candidates"]),
                                                                      reservations=len(evidence["intents"]))
                            ledger.set_meta(db, review_key, review)
                    last_review = session
            except Exception as exc:
                print(f"Paper poll failed ({type(exc).__name__}).", flush=True)
                if once:
                    raise
            if stopping.is_set():
                break
            now = clock()
            # Run once at startup to catch recent sessions, then poll only in the
            # scheduled report/feedback window rather than searching all night.
            if research_pool and time.monotonic() >= next_chart_cleanup:
                # Scrub only expired extension images. Use the background research
                # executor, never the paper quote, entry, exit or plan hot paths.
                from morning_capture import cleanup
                next_chart_cleanup = time.monotonic() + 300
                research_pool.submit(cleanup, journal, now)
            review_close = rth_bounds(active_session(now))[1] if research_pool else None
            if lab_pool and review_close and time.monotonic() >= next_lab and (lab_future is None or lab_future.done()):
                next_lab = time.monotonic() + 900
                hour = now.astimezone(ET).hour
                if (hour < 9 or hour >= 16) and now >= review_close + timedelta(minutes=30):
                    def run_lab():
                        from backtest_lab.cycle import background
                        background(journal, key, config("TRADYTICS_AUTH_MODE", "query"), stopping)
                    lab_future = lab_pool.submit(run_lab)
            review_window = review_close and timedelta(minutes=15) <= now - review_close <= timedelta(minutes=90)
            if (research_pool and (research is None or research.done()) and time.monotonic() >= next_research
                    and watchlist and watchlist.ready()
                    and session_state(now)["status"] != "OPEN" and (research is None or review_window)):
                if research is not None and research.exception() is not None:
                    print(f"Paper session review failed ({type(research.exception()).__name__}).", flush=True)
                next_research = time.monotonic() + 120
                research = research_pool.submit(paper_daily, journal, now, permissions=watchlist.permissions,
                                                schwab=schwab,webull=webull)
            regular = session_state(now)["status"] == "OPEN"
            if (scan_pool and (scan_task is None or scan_task.done())
                    and (_regular_scan_due(now, last_regular_scan) if regular else
                         time.monotonic() >= next_scan and (scheduler and context_window(now)
                         or watchlist and watchlist.ready() and paper_closeout(now)))):
                if scan_task is not None and scan_task.exception() is not None:
                    print(f"Paper A/B/C scheduler pass failed ({type(scan_task.exception()).__name__}).", flush=True)
                next_scan = time.monotonic() + 60
                if regular:
                    last_regular_scan = now
                scan_task = scan_pool.submit(scan_plans, scheduler, tradytics, webull, schwab, preference,
                                             review_journal=journal, watchlist=watchlist, comparison_entries=comparison_entries,
                                             stopping=stopping,
                                             target_room_enabled=target_room_enabled, entry_ready=entry_ready)
            if advisor and (pending is None or pending.done()) and time.monotonic() >= next_advice:
                if pending is not None:
                    try:
                        pending.result()
                    except Exception as exc:
                        print(f"AI queue unavailable ({type(exc).__name__}).", flush=True)
                pending = reviews.submit(process_advice)
                next_advice = time.monotonic() + 5
            if once:
                return
            _wait_for_poll(stopping, entry_ready, retry_entry, next_warm)
    finally:
        if futures_fast:
            futures_fast.close()
        if futures_pool:
            futures_pool.shutdown(wait=True, cancel_futures=True)
        if tape:
            tape.close()
        if futures_stream:
            futures_stream.close()
        if lab_pool:
            lab_pool.shutdown(wait=False, cancel_futures=True)
        if research_pool:
            research_pool.shutdown(wait=True, cancel_futures=True)
        if swing_pool:
            swing_pool.shutdown(wait=True, cancel_futures=True)
        if scan_pool:
            scan_pool.shutdown(wait=True, cancel_futures=True)
        if watch_pool:
            watch_pool.shutdown(wait=True, cancel_futures=True)
        if scheduler:
            scheduler.close()
        if reviews:
            reviews.shutdown(wait=True, cancel_futures=stopping.is_set())
        if webull:
            webull.close()
        if schwab:
            schwab.close()
        tradytics.close()


def demo():
    day = date(2026, 11, 13)
    opened, _ = rth_bounds(day)
    now = opened + timedelta(hours=1)
    rows = []
    for index in range(6):
        ticker = "SPY" if index % 2 == 0 else "SPX"
        spot = 675 if ticker == "SPY" else 6750
        at = now - timedelta(minutes=5 + index * 8)
        fast = ticker == "SPY"
        trade = {"id": f"demo-{index}", "session": str(day), "symbol": ticker, "origin": stamp(at),
                 "opened": stamp(at), "state": "OPEN" if index == 0 else "CLOSED",
                 "qty": 2, "remaining": 2 if index == 0 else 0, "fills": [], "entry_ask": 2.40,
                 "mark_bid": 2.72, "mark_at": stamp(now), "fast": fast, "dte": 0 if fast else 3,
                 "expiry": "2026-11-13" if fast else "2026-11-16", "strike": spot + (1 if fast else 0),
                 "cost": 481.30, "spread": .08, "spot": spot,
                 "contract": "SPY261113C00676000" if fast else "SPXW261116C06750000",
                 "plan": {"setup": "EMA pullback" if fast else "Range break",
                          "score": 76 + index * 2, "direction": 1, "rr": 1.5,
                          "stop": spot - 2, "tp1": spot + 3, "tp2": spot + 5},
                 "reason": "Tracking Trade Plan" if index == 0 else "TP2" if index % 3 else "STOP"}
        if index:
            closed = at + timedelta(minutes=3)
            bid = 2.95 + index / 10 if index % 3 else 1.80
            trade["closed"] = stamp(closed)
            trade["fills"] = [{"at": stamp(closed), "bid": bid, "qty": 2,
                               "pnl": option_pnl(trade, bid, 2), "reason": trade["reason"]}]
        rows.append(trade)
    rows.append({"id": "demo-skip", "symbol": "QQQ", "session": str(day), "origin": stamp(now),
                 "state": "SKIPPED", "reason": "No fresh post-alert option quote", "plan": {}, "fills": []})
    return rows, [day_report(rows, day)], now, now, False


def _profile_summary(trades, session):
    """Each row is a separate paper book. A missing exit has no closed P/L."""
    summary = []
    for book in PROFILE_BOOKS:
        rows = [t for t in trades if t["track"] == book and t["session"] == session]
        closed = [realized(t) for t in rows if t["state"] == "CLOSED"]
        summary.append({"Profile strategy": book, "Reserved": sum(bool(t.get("entry_audit")) for t in rows),
                        "Pending": sum(t["state"] == "PENDING" for t in rows),
                        "Open": sum(t["state"] == "OPEN" for t in rows),
                        "Closed": len(closed),
                        "Skipped": sum(t["state"] == "SKIPPED" for t in rows),
                        "Unresolved": sum(t["state"] == "UNRESOLVED" for t in rows),
                        "Closed P/L ($)": round(sum(closed), 2) if closed else None,
                        "Win rate (%)": round(100 * sum(p > 0 for p in closed) / len(closed), 1) if closed else None})
    return summary


def _read_paper_meta(db, *, include_reports=True):
    """Read historical reports only on an app rerun, not a quote poll."""
    reports, meta = [], {}
    query = "SELECT key,body FROM qd_paper_meta WHERE key='heartbeat'"
    if include_reports:
        query += " OR key LIKE 'review:%'"
    for name, raw in db.execute(query + " ORDER BY key DESC"):
        if name.startswith("review:"):
            reports.append(json.loads(raw))
        else:
            meta[name] = json.loads(raw)
    return reports, meta


def dashboard(selected_symbol=None, *, preview=None, paused=False):
    import pandas as pd
    import streamlit as st

    if selected_symbol is None:
        st.set_page_config(page_title="Quant Desk · Paper Trading", layout="wide")
        st.html("""<style>
        .st-key-qd_live_paper [data-testid="stMetric"] {padding:10px 14px;border:1px solid #314158;border-radius:12px;background:#111c2b}
        .st-key-qd_live_paper [data-testid="stMetricValue"] {font-size:1.4rem}
        .st-key-qd_live_paper [data-testid="stTabs"] [role="tablist"] {gap:1.3rem}
        .qd-head {font-size:clamp(24px,3vw,34px);font-weight:700;letter-spacing:-.03em}
        .qd-brand {font-size:12px;color:#7de2bb;letter-spacing:.14em;font-weight:650}
        .qd-pl table th:first-child {position:sticky;left:0;background:#142236;min-width:116px}
        .qd-pl table thead th {z-index:2}
        </style><div class="qd-brand">QUANT DESK &nbsp; / &nbsp; SIMULATION</div>
        <div class="qd-head" role="heading" aria-level="1">Paper Trading</div>""")
        book_page = st.segmented_control("Paper market", ["Options","MES","MNQ"], default="Options", key="paper_market") or "Options"
        with st.container(horizontal=True, vertical_alignment="center"):
            paused = not st.toggle(
                "Live updates",
                value=not paused,
                help="Update numbers every five seconds. Pause to hold this view.",
            )
            is_demo = book_page == "Options" and st.toggle(
                "Show demo data", value=not config("PAPER_HIDE_DEMO"), help="Displays a fixed sample ledger."
            )
            st.button("Refresh reports", help="Reload the ledger, research and saved reports.")
    else:
        st.subheader(f"{selected_symbol} Paper Trading")
        is_demo = preview
    if selected_symbol is not None or book_page == "Options":
        st.caption("Simulated options · New York time · estimated $0.65 per contract per side")
    from live_updates import install

    install()

    def read_connection():
        try:
            dsn = st.secrets.get("MONITOR_JOURNAL_DSN") or config("MONITOR_JOURNAL_DSN")
        except FileNotFoundError:
            dsn = config("MONITOR_JOURNAL_DSN")
        path = Path(config("MONITOR_JOURNAL_PATH") or ROOT / "monitor_data/runtime/quant_desk.sqlite3")
        # Read-only dashboard access. The worker initializes and writes the tables.
        if dsn:
            import psycopg

            return psycopg.connect(
                dsn, connect_timeout=4, options="-c statement_timeout=4500 -c default_transaction_read_only=on"
            )
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)

    if selected_symbol is None and book_page != "Options":
        from futures_lab.paper_public import public_book
        @st.fragment(run_every=None if paused else 15)
        def futures_report():
            public_book(read_connection, book_page)
        futures_report()
        return

    from swing_leaps_view import paper_view

    try:
        swing_ui = st.secrets.get("QD_SWING_PRIVATE_UI") or config("QD_SWING_PRIVATE_UI")
    except FileNotFoundError:
        swing_ui = config("QD_SWING_PRIVATE_UI")
    include_swing = str(swing_ui).lower() in ("1", "yes", "true")

    def read_reviews(day):
        db = read_connection()
        try:
            param = "?" if isinstance(db, sqlite3.Connection) else "%s"
            return db.execute(
                "SELECT id,state,model,result,issue FROM qd_gemini_job WHERE kind='review' "
                f"AND session={param} ORDER BY created DESC,id",
                (day,),
            ).fetchall()
        finally:
            db.close()

    def comparison_signals():
        db = read_connection()
        try:
            rows = db.execute(
                "SELECT id,symbol,origin,kind,payload FROM qd25_observation "
                "WHERE kind IN ('candidate','early_paper_entry') ORDER BY origin,id"
            )
            signals = []
            for ident, symbol, origin, kind, raw in rows:
                p = json.loads(raw)
                if kind == "candidate":
                    if p.get("decision_status") not in ("ENTER LONG", "ENTER SHORT") or not p.get(
                        "entry_alert_id"
                    ):
                        continue
                    ident = p["entry_alert_id"]
                signals.append(
                    {
                        "id": ident,
                        "symbol": symbol,
                        "origin": origin,
                        "plan": p["plan"],
                        "mode": EARLY if kind == "early_paper_entry" else STANDARD,
                    }
                )
            return signals
        finally:
            db.close()

    def live_data(*, include_reports=True):
        now = clock()
        db = read_connection()
        try:
            rows = [
                json.loads(raw) for (raw,) in db.execute("SELECT body FROM qd_paper_trade ORDER BY origin,id")
            ]
            reports, meta = _read_paper_meta(db, include_reports=include_reports)
            swing = None
            if selected_symbol is None and include_swing:
                try:
                    swing = [json.loads(raw) for (raw,) in db.execute("SELECT payload FROM qd_swing_paper")]
                except (ValueError, sqlite3.Error, psycopg.Error):
                    # The optional ledger can be unavailable during worker setup.
                    pass
            scans = {}
            if selected_symbol is None:
                try:
                    cursor = db.execute(
                        "SELECT symbol,payload FROM qd25_observation WHERE id IN "
                        "('paper_scan_health:SPX','paper_scan_health:SPY','paper_scan_health:QQQ')"
                    )
                    scans = {sym: json.loads(value).get("rotation") for sym, value in cursor}
                except (ValueError, sqlite3.Error, psycopg.Error):
                    pass
            return rows, reports, now, time_or_none(meta.get("heartbeat")), swing, scans
        finally:
            db.close()

    interval = None if paused or is_demo else 5

    def view():
        from paper_engine import KLI, INDEPENDENT_BOOKS
        from paper_pnl import panels
        from paper_positions import new_fills, open_positions, open_rows, trade_heading

        show_profiles = not is_demo and (selected_symbol is None or selected_symbol in DEFAULT_MONITORED)
        if is_demo:
            st.info("Demo data · example fills and P/L")
            trades, reports, now, heartbeat, _ = demo()
            swing, scans = None, {}
        else:
            try:
                trades, reports, now, heartbeat, swing, scans = live_data()
            except Exception:
                st.warning("Waiting for the paper worker and shared journal. Check the setup guide.")
                return
        if selected_symbol:
            trades = [t for t in trades if t["symbol"] == selected_symbol]
        comparison_trades = [t for t in trades if t.get("track") not in INDEPENDENT_BOOKS]
        profiles = [t for t in trades if t.get("track") in PROFILE_BOOKS]
        if selected_symbol is None:
            status = st.empty()
            cards = st.empty()
            heading_panel = st.empty()
            positions_panel = st.empty()
            seen_fills = set()
            watch_start = now
            notice = st.empty()
            overview, compare, details, research = st.tabs(["Overview", "Strategies", "Trades", "Research"])
            with overview:
                st.subheader("Daily P/L")
                days_panel = st.empty()
                scope_slot = st.empty()
            with compare:
                st.subheader("Automatic selection")
                if not is_demo:
                    latest_picks = st.empty()
                comparison_symbol = (
                    st.segmented_control(
                        "Compare by ticker",
                        ["All", "SPX", "SPY", "QQQ"],
                        default="All",
                        label_visibility="collapsed",
                    )
                    or "All"
                )
                st.caption(
                    "The first row tracks the selector’s picks from the eight simulations below. "
                    "These trades count once in total P/L. Win rates use closed trades only."
                )
                selection = st.empty()
                st.subheader("Other strategies")
                others = st.empty()
        else:
            details, research = st.container(), st.container()
            status = details.empty()
        with details:
            choices = (
                [BASELINE, EARLY, KLI, *PROFILE_BOOKS, CHART_MATCH, *ROTATION_BOOKS, SHADOW, "Automatic picks"]
                if show_profiles
                else [BASELINE, KLI]
            )
            if show_profiles and selected_symbol is None:
                selected_book = st.selectbox(
                    "Paper strategy",
                    choices,
                    key="paper_strategy_filter",
                    format_func=lambda n: "ABC paper" if n == SHADOW else n,
                )
            else:
                selected_book = st.radio(
                    "Paper strategy", choices, horizontal=True, key="paper_strategy_filter"
                )
            slots = [column.empty() for column in st.columns(4)]
            health = st.empty()
            positions, history = st.tabs(["Open positions", "Trade history"])
        from research_schedule import completed_date, deferred, research_allowed
        research_ready = is_demo or research_allowed(now)
        with research:
            st.caption("Saved reports · Historical calculations are deferred during trading.")
            # A segmented selector has explicit widget state and does not render
            # hidden research sections (including on Streamlit app reruns).
            research_choice = st.segmented_control(
                "Research section", ["Daily learning", "ABC comparison", "Experiments"],
                default="Daily learning", key="paper_research_tabs") or "Daily learning"
            learning, gemini, advanced = st.container(), st.container(), st.container()
        snapshot = [trades, reports, now, heartbeat, swing, scans]

        def matches(t):
            if selected_book == "Automatic picks":
                return t.get("track") in ROTATION_BOOKS and t["plan"].get("auto_pick") is True
            return t.get("track", BASELINE) == selected_book

        first = True

        @st.fragment(run_every=interval)
        def live():
            # Re-emit only the fixed data slots. Navigation, filters and research
            # are outside this fragment, so a polling tick never recreates them.
            nonlocal first
            warnings = []
            initial = first
            if not first and not is_demo:
                try:
                    fresh = live_data(include_reports=False)
                    snapshot[:] = (fresh[0], snapshot[1], *fresh[2:])
                except Exception:
                    warnings.append("Disconnected · showing the last successful snapshot")
                    snapshot[2] = clock()
            first = False
            rows, _, stamp, beat, multi, scans = snapshot
            if selected_symbol:
                rows = [t for t in rows if t["symbol"] == selected_symbol]
            if not beat or (stamp - beat).total_seconds() > HEARTBEAT_MAX_AGE:
                warnings.append("The paper worker has not reported in the last minute.")
            if selected_symbol is None:
                if include_swing and not is_demo and multi is None:
                    warnings.append("Swing & LEAPS could not be loaded. Totals cover intraday options only.")
                scope = "Intraday, Swing & LEAPS options" if multi is not None else "Intraday options only"
                scope_slot.caption(
                    f"{scope} · Daily and running P/L use realized fills by New York date. "
                    "Total includes open P/L. Independent simulations may overlap."
                )
                if not is_demo:
                    from paper_pnl import choices_table

                    latest_picks.html(choices_table(scans, stamp))
                data = panels(rows, stamp, multi, comparison_symbol)
                for key, slot in (
                    ("cards", cards),
                    ("days", days_panel),
                    ("strategy", selection),
                    ("other", others),
                ):
                    slot.html(data[key])
                if data["notice"]:
                    notice.warning(data["notice"])
                else:
                    notice.empty()
                active, _ = open_rows(rows, multi)
                fresh = new_fills(active, seen_fills, None if initial else watch_start) if interval else []
                with heading_panel.container():
                    trade_heading(len(active), fresh, bool(interval))
                positions_panel.html(open_positions(rows, stamp, multi))
            if warnings:
                status.warning(" ".join(warnings))
            else:
                status.empty()
            group = [t for t in rows if matches(t)]
            opened = [t for t in group if t["state"] == "OPEN"]
            marks = [m for t in opened if (m := unrealized(t, stamp)) is not None]
            closed = [t for t in group if t["state"] == "CLOSED"]
            slots[0].metric("Realized P/L", f"${sum(map(realized, group)):,.2f}")
            slots[1].metric(
                "Unrealized P/L",
                f"${sum(marks):,.2f}" if len(marks) == len(opened) else "—",
                f"{len(marks)}/{len(opened)} fresh bids" if opened else None,
            )
            slots[2].metric("Open positions", len(opened))
            slots[3].metric(
                "Closed trades",
                len(closed),
                f"{sum(realized(t) > 0 for t in closed) / len(closed):.0%} win rate" if closed else None,
            )
            if selected_book in INDEPENDENT_BOOKS:
                health.caption(
                    f"Independent simulation · {sum(t['state'] == 'PENDING' for t in group)} pending · "
                    f"{sum(t['state'] == 'SKIPPED' for t in group)} skipped · {sum(t['state'] == 'UNRESOLVED' for t in group)} unresolved"
                )
            else:
                health.empty()

        live()

        def selected():
            return [
                t for t in snapshot[0] if matches(t) and (not selected_symbol or t["symbol"] == selected_symbol)
            ]

        display_time = eastern_timestamp

        def table(rows, *, compare=False):
            frame = pd.DataFrame([{"Ticker": t["symbol"], "State": t["state"], "Contract": t.get("contract"),
                                   "DTE": t.get("dte"), "Alert ET": display_time(t["origin"]),
                                   "Entry ET": display_time(t.get("opened")), "Exit ET": display_time(t.get("closed")),
                                   "Setup": t["plan"].get("setup"), "Price source": t["plan"].get("source"),
                                   "Score": t["plan"].get("score"), "Scenario": (t["plan"].get("gemini") or {}).get("leg"),
                                   "Plan version": (t["plan"].get("gemini") or {}).get("revision"), "Qty": t.get("qty"), "Remaining": t.get("remaining"),
                                   "Entry ask": t.get("entry_ask"), "Last bid": t.get("mark_bid"),
                                   "Bid ET": display_time(t.get("mark_at")), "Invalidation": t["plan"].get("invalidation"), "Stop": t["plan"].get("stop"),
                                   "Trailing stop": t.get("current_stop"), "Management": t.get("exit_status"),
                                   "Estimated risk $": t.get("estimated_risk"), "30% stop bid": t.get("premium_stop_bid"),
                                   "TP1": t["plan"].get("tp1"), "TP2": t["plan"].get("tp2"),
                                   "Realized $": realized(t), "Unrealized $": unrealized(t, now),
                                   "Details": t["reason"]} for t in rows])
            if any(t.get("first_fill_check") for t in rows):
                def check_delay(trade):
                    checked, reserved = time_or_none(trade.get("first_fill_check")), time_or_none(trade["origin"])
                    if checked and reserved and checked >= reserved:
                        return round((checked - reserved).total_seconds(), 3)
                frame["First fill check (s after reservation)"] = [check_delay(t) for t in rows]
            if any(t.get("track") in ROTATION_BOOKS for t in rows):
                frame.insert(1,"Automatic pick",[bool(t["plan"].get("auto_pick")) for t in rows])
                if selected_book == "Automatic picks":
                    frame.insert(1,"Selected strategy",[t["track"] for t in rows])
            if compare:
                frame.insert(0, "Paper strategy", ["ABC paper" if t.get("track") == "Gemini paper" else t.get("track", BASELINE) for t in rows])
            elif not frame.empty and selected_book in INDEPENDENT_BOOKS:
                # Preserve the proposed contract even for a pending or rejected entry.
                selected = [(t["plan"].get("contract_recommendation") or {}).get("selected") or {} for t in rows]
                frame.rename(columns={"Alert ET": "Reserved ET", "Contract": "Filled contract"}, inplace=True)
                frame.insert(2, "Reserved contract", [s.get("contract") for s in selected])
                frame.insert(3, "Rank venue", [s.get("source") for s in selected])
                frame.insert(4, "Limit ask", [s.get("ask") for s in selected])
                frame.insert(6, "Fill venue", [t.get("entry_quote_source") for t in rows])
                frame["Reserved ET"] = [display_time(t["origin"]) if t.get("entry_audit") else None for t in rows]
                frame["Reservation ID"] = [t["id"] if t.get("entry_audit") else None for t in rows]
                frame["Realized $"] = [realized(t) if t["fills"] else None for t in rows]
                frame.drop(columns=["Scenario", "Plan version"], inplace=True)
            if frame.empty:
                st.caption("No records yet.")
            else:
                st.dataframe(frame, hide_index=True, width="stretch")
            return frame

        @st.fragment(run_every=interval)
        def open_table():
            nonlocal now
            now = snapshot[2]
            trades = selected()
            opened = [t for t in trades if t["state"]=="OPEN"]
            if selected_book in INDEPENDENT_BOOKS and (pending := [t for t in trades if t["state"] == "PENDING"]):
                st.write("Pending reservations")
                table(pending)
                st.write("Open positions")
            table(opened)
            managed = [t for t in opened if t["plan"].get("contract_recommendation")]
            if managed:
                with st.expander("Open contract repricing"):
                    from contract_plan_view import position_panel
                    for trade in managed:
                        position_panel(trade, now)
        with positions:
            open_table()
        with history:
            if st.toggle("Show paper ledger", key="show_paper_ledger",
                         help="Show saved simulated trades and exit fills. Hiding this does not change any records."):
                ticker = selected_symbol or st.selectbox("Ticker", ["All"] + sorted({t["symbol"] for t in selected()}))

                @st.fragment(run_every=interval)
                def ledger():
                    nonlocal now
                    now = snapshot[2]
                    results = [t for t in reversed(selected()) if ticker in ("All",t["symbol"])]
                    table_data = table(results)
                    if not table_data.empty:
                        st.download_button("Download trade history", table_data.to_csv(index=False), "paper-trades.csv")
                    exits = [{"Ticker": t["symbol"], "Contract": t["contract"], "Alert ID": t["id"], **fill}
                             for t in results for fill in t["fills"]]
                    if exits:
                        frame = pd.DataFrame(exits)
                        frame["_instant"] = pd.to_datetime(frame["at"].map(time_or_none), utc=True)
                        frame.sort_values("_instant", inplace=True, kind="stable")
                        frame["Cumulative P/L"] = frame["pnl"].cumsum()
                        frame["Fill time (ET)"] = frame["at"].map(display_time)
                        chart = frame[["_instant", "Cumulative P/L"]].copy()
                        chart["Fill time (ET)"] = chart.pop("_instant").dt.tz_convert(ET).dt.tz_localize(None)
                        shown = frame.drop(columns=["_instant", "at"])
                        import plotly.graph_objects as go
                        curve = go.Figure(go.Scatter(x=chart["Fill time (ET)"].tolist(), y=chart["Cumulative P/L"].tolist(),
                            hovertemplate="%{x|%b %d %I:%M:%S %p} ET<br>%{y:$.2f}<extra></extra>"))
                        curve.update_layout(xaxis_title="Fill time (ET)", yaxis_title="Cumulative P/L")
                        from stable_plot import render_plot
                        from terminal_style import style_chart
                        render_plot(style_chart(curve,450),"paper_pnl_history",
                                    scope=(str(active_session(now)),selected_symbol or ticker,selected_book,is_demo),
                                    alt="Cumulative paper trading profit and loss")
                        st.dataframe(shown, hide_index=True, width="stretch")
                        st.download_button("Download exit fills", shown.to_csv(index=False), "paper-exits.csv")
                ledger()
        with gemini:
            if research_choice != "ABC comparison":
                pass
            elif is_demo:
                st.caption("Live ABC plans and reviews appear in journal mode.")
            elif not research_ready:
                deferred(st)
            else:
                paper_comparison([t for t in comparison_trades if t.get("track") not in (EARLY, KLI)], table, read_reviews, realized, active_session(now), scoped=bool(selected_symbol))
        with advanced:
            if research_choice == "Experiments" and not research_ready:
                deferred(st)
            if research_ready and research_choice == "Experiments" and not is_demo and st.toggle("Compare Early 3m and Standard 5m", key="show_entry_modes"):
                group = st.selectbox("Group signals by", ["Score band", "Former score gate", "Volatility regime", "Market / setup"])
                slip = st.number_input("Additional slippage per option per side ($)", min_value=0., value=.01, step=.01)
                try:
                    signals = [row for row in comparison_signals() if not selected_symbol or row["symbol"] == selected_symbol]
                except Exception:
                    st.warning("Comparison journal unavailable.")
                else:
                    st.caption("Signals count unique worker-qualified opportunities. A fill requires an executable ask. "
                               "Closed returns use exit bids, both commissions and the selected extra slippage. "
                               "A stop before any TP1 fill is the false-positive measure. MAE/MFE use observed executable bids. "
                               "Small or unmatched samples cannot establish a timing advantage.")
                    st.dataframe(summarize(signals, comparison_trades, group, slip), hide_index=True)
                    pairs = paired_entries(signals, comparison_trades)
                    st.caption(f"{len(pairs)} matched signals. Pairs share session, ticker, provider, expiry, side, setup "
                               "and trigger within ten minutes. Positive values favor Early. Premium comparisons require the same contract.")
                    if pairs:
                        st.dataframe([{**{"Standard time (ET)":display_time(row.get("Standard UTC"))},
                                       **{k:v for k,v in row.items() if k!="Standard UTC"}}
                                      for row in pairs], hide_index=True)
            if research_ready and research_choice == "Experiments" and not is_demo and st.toggle("Compare breakout holding periods", key="compare_breakout_holds"):
                from contextlib import closing
                try:
                    with closing(read_connection()) as db:
                        trials = [json.loads(row[0]) for row in db.execute(
                            "SELECT body FROM qd_hold_trial ORDER BY parent_id,minutes")]
                except (sqlite3.Error, OSError, psycopg.Error):
                    st.info("Holding-period journal unavailable.")
                else:
                    pairs = {}
                    for trial in trials:
                        if not selected_symbol or trial["symbol"] == selected_symbol:
                            pairs.setdefault(trial["id"], {})[trial["hold_minutes"]] = trial
                    comparison = []
                    for arms in pairs.values():
                        first = next(iter(arms.values()))
                        row = {"Entry (ET)": display_time(first["opened"]), "Ticker": first["symbol"],
                               "Strategy": first["track"], "Contract": first["contract"]}
                        for minutes in (15, 20, 30):
                            arm = arms.get(minutes)
                            result = "Missing" if not arm else arm["state"]
                            if arm and (arm["coverage_gap"] or arm["shortened"]):
                                result = "Incomplete coverage or shortened window"
                            elif arm and arm["state"] == "CLOSED":
                                result = realized(arm)
                            row[f"{minutes} min"] = result
                        comparison.append(row)
                    if comparison:
                        st.caption("Matched entry asks and quantities. Net dollars include exit bids and commissions.")
                        st.dataframe(comparison, hide_index=True)
                    else:
                        st.info("Waiting for the first eligible breakout paper fill.")
            if research_ready and research_choice == "Experiments" and not is_demo and st.toggle("Compare adaptive paper exits", key="compare_adaptive_exits"):
                from contextlib import closing
                from exit_performance import replay_premium_baseline, summarize as exit_summary
                group = st.selectbox("Exit performance by", ["strategy","ticker","DTE","regime","entry score","confirmation","stop method","contract selection"])
                slip = st.number_input("Exit research slippage per side, dollars per option share",
                                       min_value=0.,value=.01,step=.01)
                try:
                    with closing(read_connection()) as db:
                        experiments = [json.loads(row[0]) for row in db.execute("SELECT body FROM qd_budget_trial")]
                except Exception:
                    experiments = []
                    st.caption("Budget-trial journal unavailable.")
                if selected_symbol:
                    experiments = [t for t in experiments if t["symbol"] == selected_symbol]
                st.dataframe(exit_summary(comparison_trades+experiments, group, slip),hide_index=True)
                with st.expander("Matched fixed-stop research replay"):
                    from collections import defaultdict
                    tapes = defaultdict(list)
                    try:
                        with closing(read_connection()) as db:
                            for ident, raw in db.execute("SELECT trade_id,body FROM qd_exit_observation ORDER BY trade_id,observed"):
                                tapes[ident].append(json.loads(raw))
                    except Exception:
                        st.caption("Waiting for recorded bid and underlying observations.")
                    matched = []
                    stopped = recovered = 0
                    for t in comparison_trades:
                        if t.get("state") != "CLOSED" or t["id"] not in tapes:
                            continue
                        tape = tapes[t["id"]]
                        replay = replay_premium_baseline(t,tape)
                        if replay:
                            matched.extend([t,replay])
                        if t.get("exit_status")=="STRUCTURAL STOP HIT":
                            later = [p for p in tape if time_or_none(t["closed"]) < time_or_none(p["spot_at"]) <= time_or_none(t["deadline"])]
                            if later:
                                stopped += 1
                                recovered += any(t["plan"]["direction"]*(p["spot"]-t["plan"]["tp1"])>=0 for p in later)
                    st.caption(f"{len(matched)//2} completed pairs · {recovered}/{stopped} observed stopped positions later reached TP1. "
                               "Replay uses the same entry, original underlying stop, targets and deadline plus the historical premium rule. "
                               "Observed quotes only; intervals longer than 90 seconds censor the comparison.")
                    if matched:
                        st.dataframe(exit_summary(matched,group,slip),hide_index=True)
                st.caption("Budget books compare identical admitted series. Historical paper results cover a different period. "
                           "Stop before TP1 is a proxy. A premature exit requires later target observations. "
                           "Drawdown uses realized fills. Peak potential uses observed bids.")
                try:
                    with closing(read_connection()) as db:
                        pairs = [(json.loads(a), json.loads(b)) for a, b in db.execute(
                            "SELECT p.body,t.body FROM qd_exit_trial t JOIN qd_paper_trade p ON p.id=t.id "
                            "ORDER BY t.origin DESC,t.id")]
                except Exception:
                    st.info("Adaptive comparison unavailable. Check the paper worker version and journal connection.")
                else:
                    if selected_symbol:
                        pairs = [(a, b) for a, b in pairs if a["symbol"] == selected_symbol]
                    closed_pairs = [(a, b) for a, b in pairs if a["state"] == b["state"] == "CLOSED"]
                    skipped = sum(b["state"] == "SKIPPED" for _, b in pairs)
                    sessions = len({a["session"] for a, _ in closed_pairs})
                    st.caption(f"{len(pairs)} Standard fills evaluated · {len(closed_pairs)} completed pairs over "
                               f"{sessions} sessions · {skipped} adaptive skips · "
                               f"{len(pairs)-skipped-len(closed_pairs)} pending or unresolved. "
                               "Both simulations use the same entry ask and quantity. Exits use observed bids and "
                               "modeled fees. The paired mean excludes skips and incomplete outcomes.")
                    if closed_pairs:
                        mean = sum(realized(b) - realized(a) for a, b in closed_pairs) / len(closed_pairs)
                        st.metric("Mean adaptive minus Standard per completed pair", f"${mean:,.2f}")
                    if pairs:
                        st.caption("Per-opportunity figures count a skipped adaptive entry as $0 once its "
                                   "Standard trade closes. Open and unresolved outcomes are excluded.")
                        st.dataframe(performance_by_profile(pairs, realized), hide_index=True)
                        st.dataframe([{"Ticker": a["symbol"], "Entry ET": display_time(a["opened"]),
                                       "Profile": b["plan"]["adaptive_exit"]["profile"], "Standard": a["state"],
                                       "Adaptive": b["state"], "Adaptive detail": b["reason"],
                                       "Standard net $": realized(a) if a["state"] == "CLOSED" else None,
                                       "Adaptive net $": realized(b) if b["state"] == "CLOSED" else None,
                                       "Adaptive TP1": b["plan"].get("tp1") if b["state"] != "SKIPPED" else None,
                                       "Adaptive TP2": b["plan"].get("tp2") if b["state"] != "SKIPPED" else None}
                                      for a, b in pairs], hide_index=True)
        with learning:
            if research_choice != "Daily learning":
                return
            days = {report["day"] for report in reports
                    if is_demo or completed_date(report["day"], now)}
            if not is_demo and research_ready:
                days.update(t["session"] for t in profiles if completed_date(t["session"], now))
            if not research_ready:
                deferred(st)
            if not days:
                st.caption("A report appears after a completed market session.")
                return
            chosen = st.selectbox("Session", sorted(days, reverse=True))
            if show_profiles and research_ready:
                if st.toggle("Volume profile & market structure · Paper ledger",
                             key="paper_profile_learning"):
                    st.caption("Each strategy has a separate book and can hold the same option. "
                               "Reserved counts include only recorded reservations. P/L and win rate use closed trades only. "
                               "Check session evidence for scan coverage.")
                    st.dataframe(_profile_summary(profiles, chosen), hide_index=True, width="stretch")
            if not is_demo:
                from contextlib import closing
                from paper_worker_report import _StatusReader
                from paper_learning import KIND, render_report
                from paper_scan_health import DB_ERRORS
                ticker = selected_symbol or st.selectbox("Replay ticker", ("SPX", "SPY", "QQQ"))
                try:
                    with closing(read_connection()) as db:
                        replay = _StatusReader(db).records(ticker,KIND,scope=chosen,limit=1)
                    if replay:
                        render_report(replay[0]["payload"])
                    else:
                        st.caption("Rejected-setup replay has not been saved for this session yet.")
                except DB_ERRORS:
                    st.caption("The saved rejected-setup replay could not be read.")
                with st.expander("Session decisions and volume-profile research", on_change="rerun",
                                 key="paper_session_evidence") as evidence:
                    if evidence.open and not research_ready:
                        deferred(st)
                    elif evidence.open:
                        from paper_evidence import review_panel
                        from paper_scan_health import DB_ERRORS
                        ticker = selected_symbol or st.selectbox("Evidence ticker", ("SPX", "SPY", "QQQ"))
                        try:
                            review_panel(read_connection, ticker, chosen)
                        except DB_ERRORS:
                            st.caption("The shared journal could not verify session decisions.")
            review = next((report for report in reports if report["day"] == chosen), None)
            if show_profiles:
                st.write("Original strategy · Daily learning")
            if not review:
                st.caption("The after-close learning report is pending.")
                return
            if selected_symbol:
                review = review.get("by_symbol", {}).get(selected_symbol)
                if not review:
                    st.caption(f"No per-ticker learning report for {selected_symbol} in this session." if is_demo else
                               f"No closed option-fill learning sample for {selected_symbol} in this session.")
                    return
            st.metric("Realized P/L of that session's setups", f"${review['pnl']:,.2f}")
            if review.get("by_symbol"):
                ticker = st.selectbox("Learning ticker", sorted(review["by_symbol"]), key="learning_ticker")
                review = review["by_symbol"][ticker]
            st.write(review["recommendation"])
            st.caption(f"{review['trades']} closed trades across {review['sessions']} sessions · {review['test_sessions']} evaluation sessions")
            if review["cohorts"]:
                st.dataframe(review["cohorts"], hide_index=True, width="stretch")
            if review["skips"]:
                st.write("Skipped entries", review["skips"])
            if review["seen"]:
                st.write(f"Model kept {review['kept']}/{review['seen']} observed trades in chronological replay. "
                         f"Paper P/L was ${review['selected']:,.2f} versus ${review['baseline']:,.2f} for all fills.")
            if review["model"]:
                with st.expander("Model inputs and estimated effects"):
                    st.dataframe(review["model"], hide_index=True, width="stretch")
            st.caption("Recommendations are advisory. Small samples and unfilled alerts limit what the model can learn.")

    with st.container(key="qd_live_paper"):
        view()
    with st.expander("Risk limits and system status"):
        st.caption("Paper exits at setup invalidation or a 30% loss on the option premium, whichever comes first. "
                   "Fills need a verified bid and can be worse after a gap. No daily trade quota or dollar caps.")
        st.caption("Original, Early and KLI share two simultaneous contract slots. Independent intraday strategies "
                   "have their own slots. Single-contract setups still use one lot.")

        if selected_symbol is None and not is_demo:
            with st.expander("Paper worker status", on_change="rerun", key="standalone_worker_status") as diagnostics:
                if diagnostics.open:
                    from paper_scan_health import DB_ERRORS, render_status
                    from paper_worker_report import report

                    symbol = st.radio("Worker ticker", ("SPX", "SPY", "QQQ"), horizontal=True)
                    st.button("Refresh worker evidence", key="refresh_standalone_evidence")
                    try:
                        evidence = report(read_connection, (symbol,), clock())
                    except DB_ERRORS:
                        st.caption("The saved worker evidence could not be read.")
                    else:
                        render_status(evidence["tickers"][symbol])
                        st.download_button("Download worker evidence", json.dumps(evidence, indent=2),
                                           file_name=f"paper-worker-{symbol}.json", mime="application/json",
                                           on_click="ignore")
    if is_demo or include_swing:
        paper_view(read_connection, selected_symbol, preview=is_demo)


if __name__ == "__main__":
    if "--worker" in sys.argv[1:]:
        parser = argparse.ArgumentParser()
        parser.add_argument("--worker", action="store_true")
        parser.add_argument("--once", action="store_true")
        run_worker(parser.parse_args().once)
    else:
        dashboard()

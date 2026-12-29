"""Standalone reservations wake the sole execution worker without bypassing its checks."""
from datetime import timedelta
from functools import partial
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import paper_abc_scheduler as scheduler
import paper_dashboard as dashboard
import paper_engine as engine
from tests.test_paper_dashboard import START
from tests.test_profile_paper_ledger import grants, market
from tests.test_profile_paper_path import run_profile
from tests.test_standalone_fill_replay import replay
from tests.test_ranked_paper_path import CODE, desk, snap, trade
from tradytics_feed import Feed, FeedStore, Snapshot


@pytest.mark.parametrize("family", [engine.BASELINE, engine.EARLY, engine.KLI, "profile"])
def test_committed_reservation_wakes_worker(tmp_path, monkeypatch, family):
    ready = Event()
    monkeypatch.setattr(scheduler, "scan_plans", partial(scheduler.scan_plans, entry_ready=ready))
    if family == "profile":
        trades, *_ = run_profile(tmp_path, monkeypatch, "QQQ")
    else:
        trades, *_ = replay(tmp_path, monkeypatch, "QQQ", family)
    assert ready.is_set() and trades
    assert all(t.get("first_fill_check") for t in trades if t.get("entry_audit"))


def test_paced_poll_wait_and_signal(monkeypatch):
    now = [0.]
    monkeypatch.setattr(dashboard, "session_state", lambda: {"status": "OPEN"})
    monkeypatch.setattr(dashboard, "time", SimpleNamespace(monotonic=lambda: now[0]))
    def wait(seconds):
        now[0] += seconds
        return False
    ready = Mock()
    ready.wait.side_effect = wait
    stop = Event()
    dashboard._wait_for_poll(stop, ready, False, 0)
    assert now[0] == 5
    dashboard._wait_for_poll(stop, ready, True, 10)
    assert now[0] == 6
    dashboard._wait_for_poll(stop, ready, False, 10)
    assert now[0] == 10
    ready.wait.side_effect = lambda _: True
    dashboard._wait_for_poll(stop, ready, False, 15)
    assert now[0] == 10
    stop.set()
    ready.wait.side_effect = lambda _: pytest.fail("blocked during shutdown")
    dashboard._wait_for_poll(stop, ready, False, 15)


@pytest.mark.parametrize("fault", [None, "expired", "revoked", "high_ask"])
def test_waiting_for_post_reservation_cash_retries_only_until_first_book(market, fault):
    grants(market)
    market.enqueue("first")
    market.now = START
    assert market.worker.poll() is True
    assert market.rows()["first"]["state"] == "PENDING"
    market.now += timedelta(seconds=31 if fault == "expired" else 1)
    if fault == "revoked":
        market.flags.clear()
    if fault == "high_ask":
        market.overrides["ask"] = 2.50
    assert market.worker.poll() is False
    trade_row = market.rows()["first"]
    assert trade_row["first_fill_check"] == engine.stamp(START)
    assert trade_row["state"] == {None:"OPEN", "expired":"SKIPPED", "revoked":"PENDING", "high_ask":"PENDING"}[fault]


def test_schwab_exact_book_warms_in_parallel_but_webull_remains_primary(monkeypatch):
    order = dict(trade(), entry_audit=True)
    now = START + timedelta(seconds=2)
    ctx = desk(now)
    ctx.schwab_store = Mock(spec=FeedStore)
    ctx.schwab_store.get.return_value = Feed(loading=True)
    def primary(*_):
        ctx.schwab_store.get.assert_called_once_with("paper_option_quotes", symbol=CODE)
        return snap(now)
    monkeypatch.setattr(engine,"snapshot_quotes",primary)
    engine.attempt_entry(order, ctx, object(), False, lambda:now, remaining_risk=100.)
    assert order["state"] == "OPEN" and order["entry_quote_source"] == "Webull"
    assert ctx.schwab_store.get.call_count == 1


def test_cold_alternate_finishes_during_primary_request_and_still_checks_ask(monkeypatch):
    now = START + timedelta(seconds=2)
    ctx = desk(now)
    for ask, state in [(2.40, "OPEN"), (2.50, "PENDING")]:
        order = dict(trade(), entry_audit=True)
        ctx.schwab_store = Mock(spec=FeedStore)
        row = dict(contract=CODE, bid=2.30, ask=ask, bid_size=1, ask_size=1, at=now)
        ctx.schwab_store.get.side_effect = [
            Feed(loading=True),
            Feed(Snapshot([row], {"source":"Schwab", "delay_minutes":0}, now)),
        ]

        def primary(*_):
            ctx.schwab_store.get.assert_called_once_with("paper_option_quotes", symbol=CODE)
            return {}

        monkeypatch.setattr(engine, "snapshot_quotes", primary)
        engine.attempt_entry(order, ctx, object(), False, lambda:now, remaining_risk=100.)
        assert order["state"] == state
        if state == "OPEN":
            assert order["entry_quote_source"] == "Schwab"


def test_legacy_loss_halts_ignored_without_queries(market):
    ledger = market.worker.ledger
    with ledger.journal.connection() as db:
        for key in engine.LOSS_KEYS.values():
            ledger.set_meta(db, key, str(START.date()))
        statements = []
        db.set_trace_callback(statements.append)
        halted = ledger.loss_halts(db, START.date())
        assert not statements
        assert not any(halted.values())
        ledger.set_meta(db, engine.LOSS_KEYS[engine.BASELINE], "older day")
        assert not ledger.loss_halts(db, START.date())[engine.BASELINE]


@pytest.mark.parametrize("schedule,fault,expected", [
    ("batch_end", None, "SKIPPED"),
    ("commit", None, "OPEN"),
    ("commit", "wrong_contract", "SKIPPED"),
    ("commit", "stale", "SKIPPED"),
    ("commit", "high_ask", "SKIPPED"),
    ("commit", "missing_size", "SKIPPED"),
    ("commit", "invalid_cash", "SKIPPED"),
])
def test_short_lived_reservation_wakes_before_next_rank(market, monkeypatch, schedule, fault, expected):
    """Frozen clocks model 4s remaining to approval expiry; not a historical fill."""
    import profile_paper as producer
    from profile_books import PROFILE_BOOKS
    from tests.test_profile_paper_ledger import intent

    grants(market)
    plan = intent(PROFILE_BOOKS[0])
    plan["plan"]["contract_recommendation"]["expires_at"] = engine.stamp(START + timedelta(seconds=4))
    if fault == "wrong_contract":
        market.code = market.code.replace("675", "676")
    if fault == "stale":
        market.overrides["at"] = START - timedelta(seconds=35)
    if fault == "high_ask":
        market.overrides["ask"] = 2.50
    if fault == "missing_size":
        market.overrides["ask_size"] = 0
    if fault == "invalid_cash":
        market.spot = 673.

    # The producer boundary is mocked, but the candidate is persisted and
    # ingested by the ordinary PaperLedger and filled by PaperWorker.poll.
    ctx = SimpleNamespace(ticker="SPY", paused=False, paper_atm_selection=True,
                          paper_risk_clock=lambda: market.now, monitor_features=("monitor", "paper"))
    obs = dict(available=True, symbol="SPY", signals=[{"setup": name} for name in PROFILE_BOOKS[:2]])
    monkeypatch.setattr(producer, "simulated_context", lambda *_: False)
    calls = []

    def consider(journal, ctx, read, obs, signal, row, clock, allowed):
        if not calls:
            market.enqueue("short-approval", payload=plan)
            row["ref"] = "short-approval"
        else:
            # A different strategy's rank consumes the remaining approval.
            market.now = START + timedelta(seconds=6)
        calls.append(signal["setup"])

    monkeypatch.setattr(producer, "_consider", consider)
    woke = []

    def wake():
        # The already-committed reservation must be visible on a different connection.
        assert market.journal.records("SPY", row_kind)
        woke.append(market.now)
        market.worker.poll()

    row_kind = producer.KINDS[PROFILE_BOOKS[0]]
    producer.reserve(market.journal, ctx, {}, obs, clock=lambda: market.now, still_allowed=lambda: True,
                     **({"entry_ready": SimpleNamespace(set=wake)} if schedule == "commit" else {}))
    assert len(calls) == 2
    if schedule == "batch_end" or fault:
        market.worker.poll()
    row = market.rows()["short-approval"]
    assert row["state"] == expected, row["reason"]
    if schedule == "commit":
        assert woke == [START + timedelta(seconds=2)]
    else:
        assert row["first_fill_check"] == engine.stamp(START + timedelta(seconds=6))
        assert "expired" in row["reason"]
    if expected == "OPEN":
        assert row["entry_ask"] == 2.40 and row["contract"] == market.code
        assert row["first_fill_check"] == engine.stamp(START + timedelta(seconds=2))
    else:
        assert not row.get("opened")


def test_passive_profile_capture_follows_live_reservations(tmp_path, monkeypatch):
    import paper_session_profile as archive
    from profile_books import PROFILE_KINDS
    from rotation import KINDS as ROTATION_KINDS

    captured = []
    original = archive.capture

    def inspect(ctx, read, plans, **kwargs):
        if not kwargs.get("archive"):
            # Both real producers must already have committed. Research still
            # uses the immutable scan clock and runs in the same scan.
            profile = [r for kind in PROFILE_KINDS for r in ctx.journal.records(ctx.ticker, kind)]
            rotation = [r for kind in ROTATION_KINDS for r in ctx.journal.records(ctx.ticker, kind)]
            captured.append((len(profile), len(rotation), ctx.now))
        return original(ctx, read, plans, **kwargs)

    monkeypatch.setattr(archive, "capture", inspect)
    trades, _, journal, _ = run_profile(tmp_path, monkeypatch, "SPY")
    assert len(trades) == 2
    assert captured and captured[0][0] == 2 and captured[0][1] >= 1
    scan, = journal.records("SPY", "paper_scan_event")
    assert "session_profile" in scan["payload"]


def test_commit_wakeup_visible_in_disposable_postgres(tmp_path, monkeypatch):
    """Separate connections must see a committed intent before another rank starts."""
    import os
    import uuid
    import psycopg
    import profile_paper as producer
    from profile_books import PROFILE_BOOKS
    from research_journal import Journal
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from psycopg import sql

    dsn = os.getenv("QUANT_DESK_TEST_PG_DSN")
    if not dsn:
        pytest.skip("requires disposable PostgreSQL")
    # The explicit test DSN is never inferred from runtime settings.
    config = conninfo_to_dict(dsn)
    if config.get("host") not in ("localhost", "127.0.0.1", "::1") or config.get("dbname") != "qd_test":
        pytest.skip("requires the isolated local qd_test PostgreSQL service")
    database = "qd_latency_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            journal = Journal(tmp_path / "unused.db", dsn=make_conninfo(dsn, dbname=database))
            ctx = SimpleNamespace(ticker="SPY", paused=False, paper_atm_selection=True,
                                  paper_risk_clock=lambda: START, monitor_features=("monitor", "paper"))
            obs = dict(available=True, symbol="SPY", signals=[{"setup": name} for name in PROFILE_BOOKS[:2]])
            monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "true")
            monkeypatch.setattr(producer, "simulated_context", lambda *_: False)
            kind = producer.KINDS[PROFILE_BOOKS[0]]
            ready = Event()

            def consider(j, ctx, read, obs, sig, row, clock, allowed):
                if sig["setup"] == PROFILE_BOOKS[0]:
                    with j.connection() as conn:
                        assert j._insert(conn, "test-reservation", "SPY", kind, str(START.date()), START, {"test": True})
                    row["ref"] = "test-reservation"
                else:
                    assert ready.is_set()
                    assert j.records("SPY", kind)[0]["id"] == "test-reservation"

            monkeypatch.setattr(producer, "_consider", consider)
            rows = producer.reserve(journal, ctx, {}, obs, clock=lambda: START, still_allowed=lambda: True, entry_ready=ready)
            assert ready.is_set() and rows[0]["ref"] == "test-reservation"
            assert rows[1]["phase"] == "not scanned"
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


def test_every_committed_independent_entry_has_its_own_wakeup(tmp_path, monkeypatch):
    import sqlite3
    from profile_books import PROFILE_KINDS
    from rotation import KINDS as ROTATION_KINDS

    seen = []

    def observe_wakeup():
        # Separate connection observes only committed records, not uncommitted
        # rows owned by the scan thread.
        with sqlite3.connect(tmp_path / "replay.sqlite") as conn:
            counts = dict(conn.execute("SELECT kind, count(*) FROM qd25_observation GROUP BY kind"))
        seen.append((sum(counts.get(kind, 0) for kind in PROFILE_KINDS),
                     sum(counts.get(kind, 0) for kind in ROTATION_KINDS)))

    monkeypatch.setattr(scheduler, "scan_plans", partial(scheduler.scan_plans,
                                                        entry_ready=SimpleNamespace(set=observe_wakeup)))
    trades, _, _, _ = run_profile(tmp_path, monkeypatch, "SPY")
    assert len(trades) == 2
    assert (1, 0) in seen and (2, 0) in seen
    assert any(profile == 2 and rotation >= 1 for profile, rotation in seen)

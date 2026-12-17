from datetime import timedelta
from threading import Event
from types import SimpleNamespace
import os

import pytest

import paper_engine as pe
import paper_tape as mod
from paper_tape import PaperTape, archive
from research_journal import Journal
from tests.test_ranked_paper_path import CODE, trade, desk, snap, START
from tests.test_profile_paper_ledger import grants, market
from tradytics_feed import Feed, Snapshot

NOW = START + timedelta(seconds=2)


def build(j=None, now=lambda: NOW):
    watch = SimpleNamespace(allows=lambda s, f: s in mod.SYMBOLS)
    return PaperTape(j, watch, None, None, Event(), now)


def record(tape, source="Webull", **override):
    row = dict(snap(NOW)[CODE], received_at=NOW)
    row.update(override)
    tape.record({CODE: "SPY"}, {CODE: row}, source)


@pytest.mark.parametrize("pg", [False, True])
def test_capture_three_underlyings_and_replay(tmp_path, pg):
    dsn = os.getenv("QUANT_DESK_TEST_PG_DSN") if pg else ""
    if pg and not dsn:
        pytest.skip("disposable PG")
    journal = Journal(tmp_path / "tape.db", dsn=dsn)
    t = build(journal)
    for s in mod.SYMBOLS:
        root = "SPXW" if s == "SPX" else s
        for exp in ("2026-11-13", "2026-11-16"):
            rows = [
                dict(
                    contract=f"{root}{exp[2:].replace('-', '')}{right}{strike * 1000:08}",
                    symbol=s,
                    type="call" if right == "C" else "put",
                    strike=strike,
                    expiry=exp,
                )
                for strike in (671, 675, 676)
                for right in "CP"
            ]
            t.discover(s, exp, 675.3, Feed(Snapshot(rows, {}, NOW)), NOW)
    selected = t.selection(NOW)
    assert len(selected) == 12 and all(c.endswith("00675000") for c in selected)
    assert not t.selection(NOW + timedelta(minutes=1))
    assert not t.selection(NOW + timedelta(hours=7))

    def provider(name, symbol):
        assert name == "paper_option_quotes"
        return Snapshot(
            [
                dict(contract=c, at=NOW, bid=1.15, ask=1.2, bid_size=4, ask_size=3)
                for c in symbol.split(",")
            ],
            {"delay_minutes": 0, "source": "Schwab"},
            NOW,
        )

    t.schwab = SimpleNamespace(client=SimpleNamespace(get=provider))
    t.sample(selected)
    t.sample(selected)
    assert t.counts == {"SPX": 4, "SPY": 4, "QQQ": 4}
    t.flush()
    t.flush()
    saved = list(archive(journal, NOW.date()))
    assert len(saved) == 12 and all(q["received"] == pe.stamp(NOW) for q in saved)
    assert {q["contract"] for q in saved} == set(selected)
    assert list(archive(journal, NOW.date(), [CODE]))[0]["bid_size"] == 4


@pytest.mark.parametrize(
    "fault",
    [
        "revoked",
        "cross",
        "stale",
        "zero",
        "wrong",
        "future",
        "unsized",
        "late",
        "before",
        "excess",
        "closed",
        "wide",
    ],
)
def test_fail_closed(fault, monkeypatch):
    t = build()
    change = {
        "cross": dict(bid=2.6),
        "stale": dict(at=NOW - timedelta(seconds=4)),
        "zero": dict(bid=0),
        "wrong": dict(contract="QQQ"),
        "future": dict(at=NOW + timedelta(seconds=1)),
        "unsized": dict(ask_size=None),
        "late": dict(received_at=NOW + timedelta(seconds=1)),
        "before": dict(at=START - timedelta(milliseconds=10)),
        "excess": dict(ask=2.41),
        "wide": dict(bid=1.0),
    }
    if fault == "closed":
        t.now = lambda: NOW + timedelta(hours=8)
    record(t, **change.get(fault, {}))
    if fault == "revoked":
        t.watch.allows = lambda s, f: False
    ctx = desk(NOW)
    ctx.paper_tape = t
    order = trade()
    monkeypatch.setattr(pe, "snapshot_quotes", lambda *_: {})
    pe.attempt_entry(order, ctx, None, False, lambda: NOW)
    assert order["state"] == "PENDING"


@pytest.mark.parametrize("source", ["Webull", "Schwab"])
def test_fill_without_blocking_on_network(source, monkeypatch):
    t = build()
    order = trade()
    t.reserve([order], [], NOW)
    assert t.selection(NOW, True) == {CODE: "SPY"}
    record(t, source)
    assert t.ready.is_set()
    ctx = desk(NOW)
    ctx.paper_tape = t
    monkeypatch.setattr(
        pe, "executable_quotes", lambda *_args, **_kw: pytest.fail("blocked")
    )
    pe.attempt_entry(order, ctx, None, False, lambda: NOW)
    assert order["entry_path"] == "prefetched" and order["entry_latency_ms"] == 2000
    assert (
        order["qty"] == 2
        and order["premium_stop_bid"] == 1.68
        and order["entry_quote_source"] == source
    )


def test_paper_poll_waits_for_cash_and_uses_sized_book(market, monkeypatch):
    grants(market)
    market.enqueue("fast")
    t = market.worker.tape = build(market.journal, lambda: market.now)
    market.worker.webull.expedite_paper_cash = lambda symbols, ready: None
    market.now = START
    assert market.worker.poll()
    assert market.rows()["fast"]["state"] == "PENDING"
    market.now = NOW
    row = dict(snap(NOW)[CODE], received_at=NOW)
    t.record(t.pending, {market.code: row}, "Webull")
    monkeypatch.setattr(
        pe, "executable_quotes", lambda *_args, **_kw: pytest.fail("blocked")
    )
    market.worker.poll()
    assert market.rows()["fast"]["entry_path"] == "prefetched"


def test_reader_thread_wakes_worker_and_persists(tmp_path, monkeypatch):
    j = Journal(tmp_path / "thread.db", dsn="")
    t = build(j)
    t.webull = object()
    monkeypatch.setattr(
        mod,
        "snapshot_quotes",
        lambda *a: {CODE: {**snap(NOW)[CODE], "received_at": NOW}},
    )
    t.start()
    try:
        t.reserve([trade()], [], NOW)
        assert t.ready.wait(3)
    finally:
        t.close()
    assert len(list(archive(j, NOW.date()))) == 1


def test_real_cash_cache_wakeup_and_cooldown():
    import time
    from tradytics_feed import FeedStore, FeedError
    from webull_feed import WebullFeedStore

    ready = Event()
    client = SimpleNamespace(
        configured=True,
        refresh_delay=lambda x: x,
        get=lambda name, symbol: Snapshot({"price": 675}, {"source": "Schwab"}, NOW),
    )
    store = FeedStore(client, cadence=lambda *a: 5)
    try:
        store.get("quote", symbol="SPX", paused=True)
        store.expedite_paper_cash("SPX", ready)
        assert ready.wait(2)
        ready.clear()
        entry = next(iter(store._entries.values()))
        entry.feed = Feed(error=FeedError("COOLDOWN", "wait", 60))
        previous = entry.next_due = time.monotonic() + 60
        store.expedite_paper_cash("SPX", ready)
        assert entry.next_due == previous and not ready.is_set()
    finally:
        store.close()
    w = WebullFeedStore(
        SimpleNamespace(
            history_count=610,
            max_requests=45,
            endpoint="api.webull.com",
            quote_seconds=10,
        )
    )
    try:
        entry = w._entry("quote", ("SPY", "US_STOCK"))
        entry.completed = entry.started = time.monotonic() - 3
        entry.successful = True
        entry.due = time.monotonic() + 10
        w.expedite_paper_cash({"SPY"}, ready)
        assert entry.due <= time.monotonic()
        from concurrent.futures import Future

        f = Future()
        f.set_result({("SPY", "US_STOCK"): Snapshot({}, {}, NOW)})
        w._pending["quote"] = 1
        w._finish("quote", {("SPY", "US_STOCK"): entry}, f)
        assert ready.is_set()
    finally:
        w.close()


def test_coverage_in_streamlit(tmp_path):
    from streamlit.testing.v1 import AppTest

    j = Journal(tmp_path / "view.db", dsn="")
    t = build(j)
    record(t)
    t.flush()
    ui = AppTest.from_string(
        f"""from execution_lab.view import render
from research_journal import Journal
render(Journal({str(j.path)!r},dsn=""),local=True)""",
        default_timeout=20,
    ).run()
    assert not ui.exception
    assert ui.dataframe[0].value.iloc[:, 2].tolist() == [0, 1, 0]


def test_closed_market_never_prefetches(market, monkeypatch):
    grants(market)
    market.enqueue("late")
    market.now = START + timedelta(hours=7)
    tape = market.worker.tape = build(market.journal, lambda: market.now)
    monkeypatch.setattr(tape, "reserve", lambda *_: pytest.fail("outside session"))
    market.worker.poll()
    assert market.rows()["late"]["state"] == "SKIPPED"

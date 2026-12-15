"""Real local ingestion, exact series, fill audits and independent profile exits."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

import paper_engine as pe
from profile_books import PROFILE_BOOKS, PROFILE_KINDS
from research_journal import Journal
from tests.test_paper_dashboard import PLAN, START, qualified
from tradytics_feed import Feed, Snapshot

DAY = str(START.date())
CONTRACT = "SPY261113C00675000"


def intent(track):
    plan = qualified(dict(PLAN, symbol="SPY", hold=15, strategy_family="Profile", setup=track,
                          quote_at=pe.stamp(START), entry_bar=pe.stamp(START), tp2=None,
                          monitor_features=["monitor", "paper"], paper_producer="standalone",
                          regime="Expanding", confirmed=True, rank_contracts=True), START, 675)
    plan["structural_risk"]["stop"] = plan["stop"]
    rec = plan["contract_recommendation"]
    rec.update(capacity_track=track, spot=675., daily_capacity=5000., daily_capacity_verified=True, strategy_only=True, mode="paper_atm")
    rec["selected"].update(quantity=1, eligible=True, standard=True, multiplier=100, source="Webull", delay_minutes=0,
                           bid_size=1, ask_size=1, received_at=pe.stamp(START))
    return dict(plan=plan, paper_only=True, paper_producer="standalone")


@pytest.fixture
def market(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "profiles.db", dsn="")
    book = pe.PaperLedger(journal)
    book.start(START)
    now = START + timedelta(seconds=2)
    data = SimpleNamespace(now=now, spot=675., bid=2.30, overrides={}, code=CONTRACT, flags={"monitor","paper"},
                           cash_offset=timedelta())

    def desk(symbol, *args, **kwargs):
        quote = Feed(Snapshot({"symbol": symbol}, {"source": "Webull"}, data.now+data.cash_offset))
        return SimpleNamespace(ticker=symbol, now=data.now, price_provider="Webull", preview=False,
                               webull_prices={"quote": quote},
                               chart_quote={"at": data.now, "price": data.spot}, journal=None)

    def quotes(client, codes, clock):
        assert list(codes) == [CONTRACT]
        if client is None:
            return {}
        return {data.code: {**dict(at=data.now, bid=data.bid, ask=max(data.bid+.01, 2.40),
                                   received_at=data.now, bid_size=1, ask_size=1), **data.overrides}}

    monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "true")
    monkeypatch.setattr(pe, "Desk", desk)
    monkeypatch.setattr(pe, "read_price", lambda _: {"bars_usable": False, "candles": []})
    monkeypatch.setattr(pe, "snapshot_quotes", quotes)
    data.worker = pe.PaperWorker(book, SimpleNamespace(prices=lambda symbols: {}), None, lambda: data.now,
                                 permission_check=lambda s, f: f in data.flags)

    def enqueue(ident, track=PROFILE_BOOKS[0], payload=None):
        kind = next(key for key, name in PROFILE_KINDS.items() if name == track)
        assert journal.insert(ident, "SPY", kind, DAY, START, payload or intent(track))

    def rows():
        with journal.connection() as db:
            return {t["id"]: t for t in book.rows(db)}

    data.rows, data.enqueue, data.journal = rows, enqueue, journal
    return data


def grants(market, **features):
    market.journal.insert("permissions", "DESK", "watch_permissions", "watchlist", START,
                          {"monitor": ["SPY"], "paper": ["SPY"], **features})


def test_profile_books_fill_independently_then_exit_when_paused(market, monkeypatch):
    grants(market)
    book = market.worker.ledger
    for track in PROFILE_BOOKS:
        market.enqueue(track, track)
    market.enqueue("zz-duplicate")
    market.worker.poll()
    trades = market.rows()
    assert len(trades) == 5
    assert trades["zz-duplicate"]["state"] == "SKIPPED"
    for track in PROFILE_BOOKS:
        row = trades[track]
        assert row["track"] == track and row["state"] == "OPEN", row
        assert row["contract"] == CONTRACT and row["qty"] == 1 and row["risk_limit"] is None
        assert row["entry_ask"] == 2.40 and row["entry_quote_source"] == "Webull"
    with market.journal.connection() as db:
        risk = pe.ledger_risk(book, db, market.now)
        assert risk.buying_power(pe.BASELINE) == (pe.MAX_DEBIT, 2)
        assert all(risk.contracts[track] == 1 for track in PROFILE_BOOKS)
        assert not book.rows(db, trials=True) and not book.rows(db, budgets=True)
    assert {r["payload"]["stage"] for r in market.journal.records("SPY", "paper_entry_event")
            if r["payload"]["ref"] == PROFILE_BOOKS[0]} == {"reserved", "first_book", "qualified_book", "opened"}
    monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "false")
    market.enqueue("zz-paused")
    market.now += timedelta(seconds=4)
    market.spot, market.bid = 678., 3.10
    market.overrides = {"bid_size": None}
    market.worker.poll()
    assert market.rows()["zz-paused"]["state"] == "SKIPPED"
    assert all(market.rows()[t]["state"] == "OPEN" for t in PROFILE_BOOKS)
    market.flags.clear()
    market.overrides.clear()
    market.now += timedelta(seconds=3)
    market.worker.poll()
    trades = market.rows()
    assert len(trades) == 6
    for track in PROFILE_BOOKS:
        row = trades[track]
        assert row["state"] == "CLOSED" and row["reason"] == "TP1"
        assert pe.realized(row) == pytest.approx(68.70)
        fill, = row["fills"]
        assert fill["source"] == "Webull" and fill["received_at"] == pe.stamp(market.now)
    assert not market.journal.records("SPY", "paper_management")


@pytest.mark.parametrize("feature", ["monitor", "paper"])
@pytest.mark.parametrize("missing", ["saved", "fresh", "during_fill"])
def test_profile_fail_closed_on_grants(market, missing, feature):
    market.enqueue("first")
    grants(market, **({feature: []} if missing == "saved" else {}))
    if missing == "fresh":
        market.flags.remove(feature)
    if missing == "during_fill":
        checks = []
        def revoked(symbol, grant):
            checks.append(grant)
            return checks.count(feature) < 2
        market.worker.permission_check = revoked
    market.worker.poll()
    market.now += timedelta(seconds=100)
    market.worker.poll()
    assert market.rows()["first"]["state"] == "SKIPPED"
    assert not market.rows()["first"].get("opened")


@pytest.mark.parametrize("fault", ["wrong_contract", "pre_queue", "stale", "no_size", "missing_receipt", "cash_clock",
                                   "late_receipt", "high_ask", "wide"])
def test_profile_cannot_fill_without_an_executable_book(market, fault):
    grants(market)
    market.enqueue("first")
    if fault == "wrong_contract":
        market.code = CONTRACT.replace("675", "676")
    elif fault == "cash_clock":
        market.cash_offset = timedelta(seconds=-5)
    else:
        market.overrides = dict(pre_queue={"at": START - timedelta(seconds=1)},
                                stale={"at": START - timedelta(seconds=35)}, no_size={"ask_size": 0},
                                missing_receipt={"received_at": None}, late_receipt={"received_at": START},
                                high_ask={"ask": 2.50}, wide={"bid": 1.})[fault]
    market.worker.poll()
    assert market.rows()["first"]["state"] == "PENDING"
    market.now += timedelta(seconds=100)
    market.worker.poll()
    assert market.rows()["first"]["state"] == "SKIPPED"


def test_missing_second_target_only_on_verified_profile_track(market):
    plan = intent(PROFILE_BOOKS[0])["plan"]
    assert pe.valid_plan(plan)
    assert not pe.valid_plan(dict(plan, strategy_family="Original"))
    assert not pe.valid_plan(dict(plan, setup="unregistered"))
    assert not pe.valid_plan(dict(plan, tp2=plan["tp1"] - .1))
    row = dict(track=pe.BASELINE, plan=plan, symbol="SPY", origin=pe.stamp(START), session=DAY)
    pe.attempt_entry(row, SimpleNamespace(now=market.now), None, False)
    assert row["state"] == "SKIPPED"


def test_profile_coexists_with_original_and_requires_a_new_bid_after_stop(market):
    grants(market, ai=["SPY"])
    book = market.worker.ledger
    market.enqueue("first")
    plan = qualified(PLAN, START, 675)
    plan["monitor_features"] = ["monitor", "paper"]
    market.journal.record_candidate("standard", "SPY", "0DTE", START,
                                    dict(plan=plan, decision_status="ENTER LONG", paper_only=True),
                                    alert_id="original", cooldown=timedelta(minutes=10))
    market.worker.poll()
    rows = market.rows()
    assert {t["track"] for t in rows.values() if t["state"] == "OPEN"} == {PROFILE_BOOKS[0], pe.BASELINE}
    market.now += timedelta(seconds=3)
    market.spot, market.bid = 673., 1.65
    market.worker.poll()
    row = market.rows()["first"]
    assert row["state"] == "OPEN" and row["exit_reason"] == "STOP" and not row["fills"]
    assert row["exit_at"] == pe.stamp(market.now)
    market.now += timedelta(seconds=2)
    market.overrides["received_at"] = START
    market.worker.poll()
    assert market.rows()["first"]["state"] == "OPEN"
    market.now += timedelta(seconds=2)
    market.overrides.clear()
    market.worker.poll()
    row = market.rows()["first"]
    assert row["state"] == "CLOSED" and row["reason"] == "STOP"
    fill, = row["fills"]
    assert row["exit_at"] < fill["quote_at"] <= fill["received_at"] == pe.stamp(market.now)
    with market.journal.connection() as db:
        db.execute("CREATE TABLE qd_gemini_job (id TEXT PRIMARY KEY)")
        book.set_meta(db, "gemini_activated", pe.stamp(START))
    book.advisor = SimpleNamespace(review=lambda *_: pytest.fail("unexpected AI review"))
    book.queue_reviews(allowed_symbols=["SPY"])


def test_unsized_webull_exit_can_use_exact_sized_schwab_bid(market):
    grants(market)
    market.enqueue("first")
    market.worker.poll()
    market.now += timedelta(seconds=4)
    market.spot, market.overrides = 673., {"bid_size": None}
    market.worker.poll()
    assert market.rows()["first"]["state"] == "OPEN"
    market.now += timedelta(seconds=2)
    def quote(name, *, symbol):
        assert name == "paper_option_quotes" and symbol == CONTRACT
        row = dict(contract=symbol, at=market.now, bid=1.60, ask=1.70, bid_size=2, ask_size=1)
        return Feed(Snapshot([row], {"source": "Schwab", "delay_minutes": 0}, market.now))
    market.worker.schwab = SimpleNamespace(get=quote)
    market.worker.poll()
    fill, = market.rows()["first"]["fills"]
    assert fill["source"] == "Schwab" and fill["bid"] == 1.60 and fill["bid_size"] == 2

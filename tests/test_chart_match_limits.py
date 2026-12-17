"""Standard, profile and Chart Match paper accounts share limits and preserve existing groupings."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

import paper_engine as engine
from research_journal import Journal
from tests.test_paper_dashboard import PLAN, START, qualified
from tests.test_profile_paper_ledger import intent
from tradytics_feed import Feed, Snapshot


@pytest.mark.parametrize("track", engine.EXECUTION_BOOKS)
def test_open_debit_includes_fees_across_symbols(track):
    risk = engine.SessionRisk()
    row = dict(state="OPEN", remaining=1, entry_ask=60., mark_bid=59.99,
               stressed_fill_bid=59., mark_at=engine.stamp(START), fills=[], plan={})
    assert risk.buying_power(track) == (10_000, 2)
    risk.include(dict(row, symbol="SPX", track=track), START)
    assert risk.buying_power(track) == pytest.approx((3999.35, 1))
    other = engine.CHART_MATCH if track != engine.CHART_MATCH else engine.BASELINE
    assert risk.buying_power(other) == (10_000, 2)
    risk.include(dict(row, symbol="QQQ", track=track, entry_ask=39.98,
                      mark_bid=39.97, stressed_fill_bid=39.), START)
    assert risk.buying_power(track) == pytest.approx((.70, 0))
    assert risk.buying_power(other) == (10_000, 2)


@pytest.mark.parametrize("track", (engine.BASELINE, *engine.INDEPENDENT_BOOKS, engine.SHADOW))
def test_loss_halt_at_five_thousand_isolated_persistent_and_resets(tmp_path, track):
    journal = Journal(tmp_path / "risk.db", dsn="")
    book = engine.PaperLedger(journal)
    book.start(START)
    worker = engine.PaperWorker(book, None, None, lambda: START)
    day, at = str(START.date()), engine.stamp(START)

    def close(symbol, pnl):
        row = dict(id=symbol, state="CLOSED", symbol=symbol, track=track, plan={},
                   fills=[dict(at=at, pnl=pnl)])
        with journal.connection() as db:
            book.execute(db, "INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                         symbol, at, day, at, "CLOSED", engine.dump(row))
        worker.poll()

    close("SPY", -2500)
    close("QQQ", -2499.99)
    with journal.connection() as db:
        assert not book.loss_halts(db, day)[track]
        remaining, _ = engine.ledger_risk(book, db, START).remaining(track, book.loss_halts(db, day))
        assert remaining == pytest.approx(.01)
    close("SPX", -.01)
    other = engine.CHART_MATCH if track != engine.CHART_MATCH else engine.BASELINE
    reopened = engine.PaperLedger(journal)
    with journal.connection() as db:
        flags = reopened.loss_halts(db, day)
        assert flags[track] and not flags[other]
        assert not reopened.loss_halts(db, (START + timedelta(days=3)).date())[track]
    assert engine.ranking_capacity(journal, START, track)[0] == 0.
    assert engine.ranking_capacity(journal, START, other)[0] == 5000.


@pytest.mark.parametrize("track", engine.EXECUTION_BOOKS)
@pytest.mark.parametrize("ask,debit,halted,opens", [
    (99.99, 10_000., False, True),
    (100., 10_000., False, False),
    (40., 3999.35, False, False),  # Another ticker used $6,000.65 after ranking.
    (2., 10_000., True, False),
])
def test_post_reservation_fill_checks_fee_and_halt_even_for_atm(monkeypatch, track, ask, debit, halted, opens):
    """One contract at $100 consumes the whole debit before entry fees."""
    monkeypatch.setenv("QD_CHART_MATCH_PAPER_ENTRIES", "true")
    monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "true")
    monkeypatch.setenv("QD_PAPER_TRADE_RISK", "200")
    now = START + timedelta(seconds=2)
    if track in engine.ATM_BOOKS:
        plan = intent(track)["plan"]
        if track in engine.ROTATION_BOOKS:
            plan["strategy_family"] = "Rotation"
    else:
        plan = qualified(PLAN, START, 675)
        chart = track == engine.CHART_MATCH
        if chart:
            plan.update(strategy_family="Chart Match", setup=track)
        plan["contract_recommendation"].update(capacity_track=track, strategy_only=not chart,
                                                mode="risk_adjusted" if chart else "paper_atm")
    selected = plan["contract_recommendation"]["selected"]
    selected.update(quantity=1, bid=ask - .01, ask=ask, multiplier=100, standard=True)
    trade = dict(plan=plan, track=track, symbol="SPY", origin=engine.stamp(START),
                 session=str(START.date()), state="PENDING", reason="Waiting", fills=[])
    ctx = SimpleNamespace(now=now, ticker="SPY", price_provider="Webull",
                          webull_prices={"quote": Feed(Snapshot({"symbol": "SPY"}, {"source": "Webull"}, now))},
                          chart_quote={"at": now, "price": 675.})
    quote = dict(at=now, received_at=now, bid=ask - .01, ask=ask, ask_size=1, bid_size=1)
    monkeypatch.setattr(engine, "snapshot_quotes", lambda *_: {selected["contract"]: quote})
    engine.attempt_entry(trade, ctx, None, halted, lambda: now, remaining_risk=5000., available_debit=debit)
    assert (trade["state"] == "OPEN") == opens, trade["reason"]
    if opens:
        assert trade["qty"] == 1 and trade["cost"] == 9999.65
        # A subsequent daily halt must request an exit, without inventing a bid.
        monkeypatch.setattr(engine, "read_price", lambda _: {"bars_usable": False})
        ctx.now += timedelta(seconds=1)
        engine.update_trade(trade, ctx, None, halted=True)
        assert trade["state"] == "OPEN" and not trade["fills"]
        assert trade["exit_reason"] == "DAILY LOSS STOP"
        ctx.now += timedelta(seconds=1)
        engine.update_trade(trade, ctx, dict(quote, at=ctx.now, received_at=ctx.now), halted=True)
        assert trade["state"] == "CLOSED" and trade["fills"][0]["bid"] == quote["bid"]

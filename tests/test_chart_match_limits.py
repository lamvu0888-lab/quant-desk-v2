"""Standard, profile and Chart Match paper accounts retain slot and quote checks without dollar caps."""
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
    assert risk.buying_power(track) == (None, 2)
    risk.include(dict(row, symbol="SPX", track=track), START)
    assert risk.buying_power(track) == (None, 1)
    other = engine.CHART_MATCH if track != engine.CHART_MATCH else engine.BASELINE
    assert risk.buying_power(other) == (None, 2)
    risk.include(dict(row, symbol="QQQ", track=track, entry_ask=39.98,
                      mark_bid=39.97, stressed_fill_bid=39.), START)
    assert risk.buying_power(track) == (None, 0)
    assert risk.buying_power(other) == (None, 2)


@pytest.mark.parametrize("track", (engine.BASELINE, *engine.INDEPENDENT_BOOKS, engine.SHADOW))
def test_losses_do_not_block_any_strategy_after_restart(tmp_path, track):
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
        assert remaining is None
    close("SPX", -50000.)
    other = engine.CHART_MATCH if track != engine.CHART_MATCH else engine.BASELINE
    reopened = engine.PaperLedger(journal)
    with journal.connection() as db:
        flags = reopened.loss_halts(db, day)
        assert not flags[track] and not flags[other]
        assert not reopened.loss_halts(db, (START + timedelta(days=3)).date())[track]
    assert engine.ranking_capacity(journal, START, track) == (None, '', (None, 2))
    assert engine.ranking_capacity(journal, START, other) == (None, '', (None, 2))


@pytest.mark.parametrize("track", engine.EXECUTION_BOOKS)
@pytest.mark.parametrize("ask,debit,halted", [
    (99.99, 10_000., False),
    (100., 10_000., False),
    (40., 3999.35, False),  # Another ticker used $6,000.65 after ranking.
    (2., 10_000., True),
])
def test_uncapped_fills_then_premium_stop_all_books(monkeypatch, track, ask, debit, halted):
    """Even a contract above the old $10,000 cap is executable with verified size."""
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
    assert trade["state"] == "OPEN", trade["reason"]
    assert trade["qty"] == 1 and trade["cost"] == pytest.approx(100*ask + engine.FEE)
    # Old halts never close a position. A verified premium stop closes all remaining lots.
    monkeypatch.setattr(engine, "read_price", lambda _: {"bars_usable": False})
    ctx.now += timedelta(seconds=1)
    engine.update_trade(trade, ctx, None, halted=True)
    assert trade["state"] == "OPEN" and not trade["fills"]
    assert not trade.get("exit_reason")
    quote.update(bid=engine.stop_bid(ask), ask=engine.stop_bid(ask)+.01)
    ctx.now += timedelta(seconds=1)
    engine.update_trade(trade, ctx, dict(quote, at=ctx.now, received_at=ctx.now), halted=True)
    assert trade["exit_reason"] == engine.PREMIUM_STOP
    ctx.now += timedelta(seconds=1)
    engine.update_trade(trade, ctx, dict(quote, at=ctx.now, received_at=ctx.now), halted=True)
    assert trade["state"] == "CLOSED" and trade["fills"][0]["bid"] == quote["bid"]


def test_many_same_session_exits_do_not_consume_slots_or_block_next_trade(tmp_path):
    book = engine.PaperLedger(Journal(tmp_path / "repeated.db", dsn=""))
    book.start(START)
    day = str(START.date())
    with book.journal.connection() as db:
        book.set_meta(db,"heartbeat",engine.stamp(START))
        for n in range(50):
            at = engine.stamp(START - timedelta(seconds=n+1))
            row = dict(id=str(n), track=engine.BASELINE, symbol="SPX", state="CLOSED",
                       fills=[dict(at=at, pnl=-750.)])
            book.execute(db,"INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                         str(n),at,day,at,"CLOSED",engine.dump(row))
        assert engine.ledger_risk(book,db,START).pnl[engine.BASELINE] == -37500.
    assert engine.ranking_capacity(book.journal,START,engine.BASELINE) == (None, "", (None, 2))

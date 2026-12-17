"""Offline daily loss checks for both combined Swing and LEAPS books."""
from datetime import timedelta

import pytest

from market_session import rth_bounds
from research_journal import Journal
import swing_leaps as swing
from tests.test_swing_leaps import DAY, ENTRY, OPEN, CODE, SWING_CODE, Feed, row


def make_worker(tmp_path, clock, bid=8.8):
    journal = Journal(path=tmp_path / "daily.sqlite3", dsn="")
    return swing.Worker(journal, Feed(), lambda key, default="": default,
                        option_quotes=lambda codes: {c:dict(at=clock[0],bid=bid,ask=9) for c in codes},
                        now_fn=lambda:clock[0])


def attempt(w, variant="Baseline", active=None):
    plan = swing.candidate(row(),"Swing",DAY)
    plan.update(contracts={"call":{"code":SWING_CODE,"expiry":"2027-01-15"}},contract_status="available")
    trigger = OPEN+timedelta(minutes=30)
    return w.fill(plan,variant,(trigger,101.2,102,100,101.3),trigger,ENTRY,ENTRY.date(),
                  active if active is not None else w.book.items("OPEN"),{})


def closed(w, pnl, at=ENTRY, ident="prior"):
    w.book.put(ident,dict(id=ident,state="CLOSED",mode="LEAPS",variant="Baseline",
                          option_code=CODE,option_exit=5,option_closed=at.isoformat(),option_pnl=pnl))


@pytest.mark.parametrize("loss", [-4978.70, -5000, -50000])
def test_new_entry_after_loss_and_worker_restart(tmp_path,loss):
    clock = [ENTRY]
    worker = make_worker(tmp_path,clock)
    closed(worker,loss)
    restarted = make_worker(tmp_path,clock)
    assert attempt(restarted)[0]=="filled"
    assert attempt(restarted,"News filtered")[0]=="filled"


def test_carried_option_loss_counts_from_prior_mark_and_exits_still_run(tmp_path):
    clock = [ENTRY]
    w = make_worker(tmp_path,clock)
    closed(w,-4880)
    # Prior 10 to today's 8.80 loses 120, regardless of the gain since purchase.
    prev = (OPEN-timedelta(hours=18)).isoformat()
    leg = dict(id="held",symbol="NVDA",state="OPEN",variant="Baseline",mode="LEAPS",
               opened=prev,stop=95,target=110,deadline="2026-12-10",instrument="option",
               option_code=CODE,option_entry=8,risk_mark=dict(at=prev,bid=10,pnl=198.7,basis=0))
    w.book.put("held",leg)
    w.poll()
    held = w.book.items("OPEN")[0]
    assert held["risk_mark"]["basis"]==198.7
    assert swing.SwingRisk(w.journal, ENTRY.date()).check([held],"Baseline",ENTRY) == (None, "")
    held.update(exit_signal_at=OPEN.isoformat(),exit_reason="Invalidated")
    w.book.put("held",held,"OPEN")
    clock[0] += timedelta(seconds=1)
    w.poll()
    assert not w.book.items("OPEN")
    assert attempt(w)[0]=="filled"


def test_missing_stale_or_mismatched_marks_pause_only_the_affected_book(tmp_path):
    w = make_worker(tmp_path,[ENTRY])
    stale = (ENTRY-timedelta(seconds=31)).isoformat()
    leg = dict(id="held",symbol="NVDA",state="OPEN",variant="Baseline",mode="LEAPS",opened=stale,
               option_code=CODE,option_entry=9,risk_mark=dict(at=stale,bid=8.8,pnl=-21.3,basis=0))
    w.book.put("held",leg)
    w.option_quotes = lambda codes: {CODE:dict(contract=SWING_CODE,bid=9,ask=9.1,at=ENTRY)}
    active = w.book.items("OPEN")
    risk = w._daily_risk(active,ENTRY.date(),*rth_bounds(ENTRY.date()))
    assert "Waiting for verified" in risk.check(active,"Baseline",ENTRY)[1]
    assert risk.check(active,"News filtered",ENTRY)==(None, "")


def test_debit_over_twenty_thousand_does_not_block_new_paper_trade(tmp_path):
    w = make_worker(tmp_path,[ENTRY])
    leg = dict(symbol="NVDA",state="OPEN",mode="LEAPS",variant="Baseline",option_code=CODE,
               option_entry=190.99,risk_mark=dict(at=ENTRY.isoformat(),pnl=-10,basis=0))
    active = [leg]
    assert attempt(w,active=active)[0]=="filled"
    assert swing.open_option_debit(active,"Baseline")==20000.30


@pytest.mark.parametrize("mode,code", [("Swing",SWING_CODE),("LEAPS",CODE)])
@pytest.mark.parametrize("variant", swing.VARIANTS)
def test_opening_premium_stop_even_without_completed_candle(tmp_path,mode,code,variant):
    now = OPEN + timedelta(minutes=1)
    clock = [now]
    worker = make_worker(tmp_path,clock)
    prev = (OPEN-timedelta(hours=18)).isoformat()
    leg = dict(id="carried",symbol="NVDA",state="OPEN",mode=mode,variant=variant,
               deadline="2026-12-11",opened=prev,stop=95,target=110,instrument="option",
               option_code=code,option_entry=10.)
    worker.book.put("carried",leg)
    for bid,at in [(6.,now-timedelta(seconds=31)), (7.01,now)]:
        worker.option_quotes = lambda codes:{code:dict(at=at,bid=bid,ask=bid+.01)}
        worker.poll()
        assert worker.book.items("OPEN")
    clock[0] += timedelta(seconds=1)
    worker.option_quotes = lambda codes:{code:dict(at=clock[0],bid=7.,ask=7.05)}
    worker.poll()
    closed_leg, = worker.book.items("CLOSED")
    assert closed_leg["exit_reason"] == swing.PREMIUM_STOP
    assert closed_leg["option_exit"] == 7. and closed_leg["option_pnl"] == -301.30

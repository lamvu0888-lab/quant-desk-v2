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


def test_exact_combined_halt_survives_restart_recovery_and_resets_next_et_session(tmp_path):
    clock = [ENTRY]
    worker = make_worker(tmp_path,clock)
    closed(worker,-5000)
    reason, fill = attempt(worker)
    assert fill is None and "$5,000" in reason
    closed(worker,300,ident="recovery")
    restarted = make_worker(tmp_path,clock)
    assert "daily loss halt" in attempt(restarted)[0]
    assert attempt(restarted,"News filtered")[0]=="filled"
    later = ENTRY+timedelta(days=1)
    assert swing.SwingRisk(restarted.journal,later.date()).check([],"Baseline",later)==(5000., "")


@pytest.mark.parametrize("loss, outcome", [(-4978.70,"Spread and fees"),(-4978.69,"filled")])
def test_entry_mark_and_both_fees_must_fit_daily_loss_capacity(tmp_path,loss,outcome):
    worker = make_worker(tmp_path,[ENTRY])
    closed(worker,loss)
    assert outcome in attempt(worker)[0]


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
    assert "daily loss halt" in attempt(w)[0]
    held.update(exit_signal_at=OPEN.isoformat(),exit_reason="Invalidated")
    w.book.put("held",held,"OPEN")
    clock[0] += timedelta(seconds=1)
    w.poll()
    assert not w.book.items("OPEN")
    daily = swing.SwingRisk(w.journal,ENTRY.date())
    assert daily.realized["Baseline"] == -5000
    assert daily.halted == {"Baseline"}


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
    assert risk.check(active,"News filtered",ENTRY)==(5000., "")
    assert not risk.halted


def test_debit_is_still_twenty_thousand_including_entry_fees(tmp_path):
    assert swing.MAX_OPEN_OPTION_DEBIT == 20_000
    w = make_worker(tmp_path,[ENTRY])
    leg = dict(symbol="NVDA",state="OPEN",mode="LEAPS",variant="Baseline",option_code=CODE,
               option_entry=190.99,risk_mark=dict(at=ENTRY.isoformat(),pnl=-10,basis=0))
    assert "$20,000" in attempt(w,active=[leg])[0]
    leg["option_entry"] = 190.98
    active = [leg]
    assert attempt(w,active=active)[0]=="filled"
    assert swing.open_option_debit(active,"Baseline")==19999.30

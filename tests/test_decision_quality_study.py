import unittest
from datetime import datetime, timezone, timedelta
from research.decision_quality_study import (
    entry_features, prior_move_features, cash_alignment, futures_trial, exit_trial, rank_timing,
    summarize, evaluate_trial, normalize_futures, normalize_option,
)

def ts(s):
    return f"2026-12-23T15:00:{s:02d}+00:00"

def option(**changes):
    r = dict(symbol="SPX", session="2026-12-23", book="Rotation", signal_id="x",
             signal_at=ts(0), filled_at=ts(2), exit_at=ts(50), pnl=-101.3,
             contract="TEST-C", venue="Webull", entry_ask=10, qty=1,
             fee_per_side=.65, multiplier=100, regime="Range",
             source="recorded_worker")
    r.update(changes)
    return r

def book(sec, bid, **changes):
    r = dict(observed=ts(sec), quote_at=ts(sec), received_at=ts(sec),
             bid=bid, ask=bid+.05, bid_size=5, ask_size=5,
             contract="TEST-C", venue="Webull")
    r.update(changes)
    return r

def future(**changes):
    r = dict(symbol="MNQ", session="2026-12-23", book="enhanced",
             strategy="Volume expansion breakout", signal_id="a",
             signal_at=ts(0), filled_at=ts(1), exit_at=ts(50),
             pnl=100, qty=1, regime="Expansion", side=1,
             source="recorded_worker", cash_context={"SPX":1, "QQQ":1},
             cash_session_open="2026-12-23T14:30:00Z", cash_session_close="2026-12-23T21:00:00Z")
    r.update(changes)
    return r

class StudyTests(unittest.TestCase):
    def test_extension_is_signed_and_risk_normalized(self):
        r=entry_features(dict(direction=1,entry=100,stop=98,tp1=104,price=101.5,quote_at=ts(0),score=100),ts(1))
        self.assertEqual(r["extension_r"], .75)
        self.assertAlmostEqual(r["room_r"],2.5/3.5)
        self.assertEqual(r["label"],"extended")
        r=entry_features(dict(direction=-1,entry=100,stop=102,tp1=96,price=98.5,quote_at=ts(0)),ts(1))
        self.assertEqual(r["extension_r"],.75)

    def test_future_or_missing_quote_does_not_become_fresh(self):
        for q in (ts(3), None, "2026-12-23T14:59:00Z"):
            r=entry_features(dict(direction=1,entry=100,stop=98,tp1=104,price=101,quote_at=q),ts(1))
            self.assertEqual(r["label"],"unverified")

    def test_invalid_plan_fails(self):
        r=entry_features(dict(direction=1,entry=100,stop=102,tp1=104,price=101,quote_at=ts(0)),ts(1))
        self.assertEqual(r["label"],"invalid")

    def test_prior_move_uses_only_completed_contiguous_observations(self):
        end=datetime.fromisoformat(ts(0))
        bars=[]
        for i in range(16):
            t=end-timedelta(minutes=15-i)
            close=100 if i<11 else 100+(i-10)
            bars.append(dict(bar_at=t.isoformat(),observed_at=(t+timedelta(seconds=1)).isoformat(),
                             close=close,high=close+.5,low=close-.5))
        r=prior_move_features(bars,ts(2),1)
        self.assertEqual(r["label"],"extended_impulse")
        self.assertEqual(r["move_to_prior_range"],5.)
        fake=dict(bars[-1],close=1000,observed_at=ts(3))
        self.assertEqual(prior_move_features(bars+[fake],ts(2),1)["move_to_prior_range"],5.)
        self.assertEqual(prior_move_features(bars[:6]+bars[7:],ts(2),1)["label"],"unverified")
        self.assertEqual(prior_move_features(bars,ts(2),-1)["label"],"not_extended_impulse")

    def test_cash_unknown_neutral_mixed_and_opposing_distinct(self):
        self.assertEqual(cash_alignment({},1),"missing")
        self.assertEqual(cash_alignment({"SPX":0},1),"neutral")
        self.assertEqual(cash_alignment({"SPX":1,"QQQ":-1},1),"mixed")
        self.assertEqual(cash_alignment({"SPX":-1},1),"opposed")
        self.assertEqual(cash_alignment({"SPX":1},1),"aligned")

    def test_rth_native_and_cash_session_trials_separate(self):
        self.assertEqual(futures_trial(future()),"retain")
        self.assertEqual(futures_trial(future(cash_context={"QQQ":-1})),"exclude")
        self.assertEqual(futures_trial(future(cash_context={})),"unverified")
        self.assertEqual(futures_trial(future(filled_at="2026-12-23T01:00:01Z",signal_at="2026-12-23T01:00:00Z",exit_at="2026-12-23T01:00:50Z",cash_context={})),"retain")
        self.assertEqual(futures_trial(future(symbol="MES")),"unverified")

    def test_calendar_and_decision_time(self):
        self.assertEqual(futures_trial(future(cash_session_close=None)),"unverified")
        self.assertEqual(futures_trial(future(cash_session_open="2026-12-22T14:30:00Z")),"unverified")
        self.assertEqual(futures_trial(future(cash_session_close="2026-12-23T18:00:00Z", signal_at="2026-12-23T18:05:00Z", filled_at="2026-12-23T18:05:01Z",cash_context={})),"retain")
        self.assertEqual(futures_trial(future(signal_at="2026-12-23T14:29:59Z",filled_at="2026-12-23T14:30:01Z",cash_context={})),"retain")

    def test_no_mixed_book_holdout(self):
        with self.assertRaises(ValueError):
            evaluate_trial([future(),future(book="baseline")])

    def test_range_reversal_test_is_regime_specific(self):
        self.assertEqual(futures_trial(future(strategy="Range reversal",regime="Range")),"retain")
        self.assertEqual(futures_trial(future(strategy="Range reversal",regime="Trend")),"exclude")

    def test_exit_triggers_on_observed_peak_and_only_next_quote(self):
        r=exit_trial(option(),[book(5,12.5),book(10,11),book(11,10.8)],policy="range_trail")
        self.assertEqual(r["status"],"observed_quote_estimate")
        self.assertEqual(r["trigger_at"],ts(10))
        self.assertEqual(r["exit_at"],ts(11))
        self.assertAlmostEqual(r["pnl"],78.7)

    def test_exit_never_uses_post_exit_quote(self):
        r=exit_trial(option(),[book(5,12.5),book(45,11),book(51,15)],policy="range_trail")
        self.assertEqual(r["status"],"unverified")
        self.assertIsNone(r["pnl"])

    def test_exit_stale_wrong_contract_wrong_venue_and_insufficient_size(self):
        for bad in (book(11,10.8,contract="WRONG"),book(11,10.8,venue="Other"),
                    book(11,10.8,bid_size=0),book(11,10.8,received_at=ts(12)),
                    book(11,10.8,quote_at="2026-12-23T14:59:30Z")):
            r=exit_trial(option(),[book(5,12.5),book(10,11),bad],policy="range_trail")
            self.assertEqual(r["status"],"unverified")

    def test_missing_receipt_is_illustrative_not_executable(self):
        qs=[book(5,12.5),book(10,11),book(11,10.8)]
        for q in qs:
            q.pop("received_at")
        r=exit_trial(option(),qs,policy="range_trail",allow_illustrative=True)
        self.assertEqual(r["status"],"illustrative_only")

    def test_trade_bound_tape_without_venue_is_only_illustrative(self):
        qs=[book(5,12.5),book(10,11),book(11,10.8)]
        for q in qs:
            q.pop("venue")
            q.pop("received_at")
            q["trade_id"]="x"
        self.assertEqual(exit_trial(option(),qs,allow_illustrative=True)["status"],"illustrative_only")
        qs[2]["trade_id"]="unrelated"
        self.assertEqual(exit_trial(option(),qs,allow_illustrative=True)["status"],"unverified")

    def test_non_range_stays_baseline_and_stop_not_widened(self):
        self.assertEqual(exit_trial(option(regime="Trend"),[book(5,12.5),book(10,11),book(11,10.8)],policy="range_trail")["status"],"baseline")
        self.assertEqual(exit_trial(option(),[book(5,6.9),book(10,12.5),book(11,11),book(12,10.8)],policy="range_trail")["status"],"baseline")

    def test_rank_expiry_never_claims_fill(self):
        r=rank_timing(dict(contract="TEST-C",venue="Webull",queued_at=ts(2),expires_at=ts(15),limit_ask=1.53,
                           qty=1,max_spread=.02,max_age_seconds=30),
                      book(16,1.52,ask=1.53), ts(16))
        self.assertEqual(r["status"],"expired_qualified_book")
        self.assertEqual(r["late_ms"],1000)
        self.assertFalse(r["executable_fill"])

    def test_rank_invalid_books_rejected(self):
        for q in (book(16,1.52,ask=1.54), book(16,1.52,ask=1.53,contract="WRONG"),
                  book(16,1.52,ask=1.53,ask_size=0),
                  book(16,1.50,ask=1.53,quote_at="2026-12-23T14:59:30Z")):
            r=rank_timing(dict(contract="TEST-C",venue="Webull",queued_at=ts(2),expires_at=ts(15),limit_ask=1.53,qty=1,max_spread=.02,max_age_seconds=30),q,ts(16))
            self.assertEqual(r["status"],"invalid_book")

    def test_same_book_duplicate_and_cross_book_overlap(self):
        a=future()
        b=future(book="other",signal_id="b",strategy="Liquidity sweep reversal")
        r=summarize([a,a,b])
        self.assertEqual(r["closed_records"],2)
        self.assertEqual(r["unique_opportunities"],1)
        self.assertEqual(r["net_pnl"],200)
        self.assertEqual(r["duplicates"],1)

    def test_replays_and_open_are_not_realized(self):
        self.assertEqual(summarize([future(source="replay"),future(exit_at=None)])["closed_records"],0)

    def test_holdout_never_includes_discovery_or_grants_promotion(self):
        rows=[future(),future(session="2026-12-24",filled_at="2026-12-24T15:00:01Z",signal_at="2026-12-24T15:00:00Z",exit_at="2026-12-24T15:00:50Z")]
        r=evaluate_trial(rows,cutoff="2026-12-23",selector=futures_trial)
        self.assertEqual(r["holdout"]["closed_records"],1)
        self.assertEqual(r["status"],"insufficient_prospective_evidence")
        self.assertFalse(r["promotion_authorized"])

    def test_option_actual_schema_adapter(self):
        r=normalize_option(dict(id="o",symbol="SPY",session="2026-12-23",track="Value area reversal",
            contract="X",entry_quote_source="Webull",opened=ts(2),closed=ts(50),origin=ts(0),entry_ask=2,qty=1,multiplier=100,
            plan={"regime":"Range","direction":1},fills=[{"pnl":18.7}]))
        self.assertEqual(r["pnl"],18.7)
        self.assertEqual(r["regime"],"Range")
        self.assertEqual(r["filled_at"],ts(2))

    def test_futures_archive_adapter_keeps_separate_books(self):
        a={"signal_id":"a","time":ts(0),"filled_at":ts(1),"exit_at":ts(50),
           "fill":100,"exit":102,"side":1,"qty":1,"pnl":1.5,"regime":"Expansion"}
        r=normalize_futures("MNQ","2026-12-23",{"trades":{"Sweep":[a]},"parity":{"trades":{"Sweep":[a]}}})
        self.assertEqual({x["book"] for x in r},{"baseline","enhanced"})
        self.assertEqual(len(r),2)

if __name__=="__main__":
    unittest.main()

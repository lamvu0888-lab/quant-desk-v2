import unittest
from datetime import datetime, timedelta, timezone
from research.futures_exit_shadow import report, tape, valid_trade, POLICIES

START=datetime(2026,12,30,14,tzinfo=timezone.utc)
OPEN=START-timedelta(hours=1)
CLOSE=START+timedelta(hours=2)
DAY="2026-12-30"
def ts(seconds=0):return (START+timedelta(seconds=seconds)).isoformat()
def trade(**kw):
    return dict(signal_id="s1",time=ts(-60),seen_at=ts(-1),filled_at=ts(),
                execution_quote_observed_at=ts(),paper_decided_at=ts(),exit_at=ts(1800),
                exit_decided_at=ts(1800),fill_source="Schwab",contract="/MESH27",
                side=1,qty=1,fill=7000.,exit=7002.,stop=6996.,target=7008.,
                risk=23.75,pnl=7.5,exit_reason="time") | kw

def q(sec,px,**kw):
    return dict(at=ts(sec),observed=ts(sec),bid=px,ask=px+.25,bid_size=1,ask_size=1,
                source="Schwab",contract="/MESH27") | kw

def ctx(sec,regime="Trend",direction=1,**kw):
    return dict(at=ts(sec),observed_at=ts(sec),bar_at=ts((sec//60)*60),
                source="verified_worker_context",contract="/MESH27",regime=regime,direction=direction) | kw

def payload(rows, **kw):
    return dict(mode="PAPER_ONLY",real_trading=False,session=DAY,trades={"A":rows},positions={},pending={}) | kw

def run(rows,books,contexts=(),bars=(),**kw):
    return report("MES",DAY,OPEN,CLOSE,payload(rows,**kw),books,bars,contexts,as_of=CLOSE)

def pick(r,p):return next(x for x in r["rows"] if x["policy"]==p)

class ShadowTests(unittest.TestCase):
    def test_range_requires_later_book(self):
        a=run([trade()],[q(10,7004),q(20,7002),q(30,7001.75)],[ctx(-2,"Range")])
        v=pick(a,"range_protect")
        self.assertEqual(v["status"],"sampled_estimate")
        self.assertEqual(v["estimated_net"],6.25)
        self.assertEqual(v["adverse_tick_net"],5.)
        self.assertEqual(v["coverage"],"gapped")
        self.assertEqual(v["trigger_at"],ts(20))
    def test_stale_wrong_contract_missing_size_wide_and_old_exchange_timestamp(self):
        a=run([trade()],[q(10,7004),q(20,7002),q(21,7001,contract="/MNQH27"),
                        q(22,7001,observed=ts(28)),q(29,7001,bid_size=0),q(30,7001,ask=7003),
                        q(20,7002,observed=ts(23))],[ctx(-2,"Range")])
        self.assertEqual(pick(a,"range_protect")["status"],"unresolved")
    def test_original_stop_precedes_alternative(self):
        a=run([trade()],[q(10,7004),q(20,7002),q(30,6995)],[ctx(-2,"Range")])
        self.assertEqual(pick(a,"range_protect")["status"],"incumbent_precedence")
    def test_no_pnl_from_incomplete_path(self):
        a=run([trade()],[q(10,7004)],[ctx(-2,"Range")])
        v=pick(a,"range_protect")
        self.assertEqual(v["status"],"no_observed_trigger")
        self.assertNotIn("estimated_net",v)
    def test_extension_confirmed_at_old_time_exit(self):
        a=run([trade()],[q(1810,7003),q(1900,7008)],[ctx(-2),ctx(1790)])
        v=pick(a,"trend_extension")
        self.assertEqual(v["status"],"sampled_estimate")
        self.assertEqual(v["estimated_net"],37.5)
    def test_extension_without_fresh_context_does_not_use_future(self):
        a=run([trade()],[q(1900,7008)],[ctx(-2),ctx(1801)])
        self.assertEqual(pick(a,"trend_extension")["status"],"missing_evidence")
    def test_stagnation_not_a_new_fill(self):
        a=run([trade()],[q(300,7001),q(900,7000),q(915,7000.25)])
        v=pick(a,"stagnation")
        self.assertEqual(v["status"],"sampled_estimate")
        self.assertEqual(v["estimated_net"],-1.25)
    def test_structure_trail_and_atr_use_receipts(self):
        b=[dict(bar_at=ts(t),observed_at=ts(t+1),source="Schwab",contract="/MESH27",
                high=7005,low=7003,open=7004,close=7004) for t in range(-420,181,60)]
        c=[ctx(-2),ctx(185),ctx(210)]
        a=run([trade()],[q(185,7006),q(210,7002.5),q(215,7002.25)],c,b)
        self.assertEqual(pick(a,"trend_structure")["status"],"sampled_estimate")
        self.assertEqual(pick(a,"volatility_structure")["status"],"sampled_estimate")
        b=[dict(x,observed_at=ts(220)) for x in b]
        a=run([trade()],[q(185,7006),q(210,7002.5),q(215,7002.25)],c,b)
        self.assertEqual(pick(a,"trend_structure")["status"],"missing_evidence")
    def test_regime_reversal_requires_independent_flow(self):
        c=[ctx(-2),ctx(300,"Range",-1,structure_break=True,flow_direction=-1,flow_at=ts(290))]
        a=run([trade()],[q(305,7001),q(310,7000)],c)
        self.assertEqual(pick(a,"regime_reversal")["status"],"missing_evidence")
        c[-1]["flow_quality"]="verified_footprint"
        a=run([trade()],[q(305,7001),q(310,7000)],c)
        self.assertEqual(pick(a,"regime_reversal")["status"],"sampled_estimate")
    def test_no_open_session(self):
        with self.assertRaises(ValueError):report("MES",DAY,OPEN,CLOSE,payload([]),[],as_of=START)
    def test_missing_fill_identity_or_wrong_cost_rejected(self):
        a=run([trade(pnl=99),trade(contract="/MNQH27"),trade(fill_source="replay"),trade(risk=500)],[])
        self.assertEqual(a["invalid"]["baseline:invalid_trade"],4)
        self.assertFalse(a["rows"])
    def test_duplicate_within_not_across_books_and_conflicts(self):
        rows=[trade(),trade()]
        enhanced=payload([trade()],research_only=True)
        a=run(rows,[],parity=enhanced)
        self.assertEqual(len(a["rows"]),2*len(POLICIES))
        self.assertEqual(a["invalid"]["baseline:duplicate_trade"],1)
        a=run([trade(),trade(exit=7003,pnl=12.5)],[])
        self.assertEqual(a["invalid"]["baseline:conflicting_trade"],1)
        self.assertFalse(a["rows"])
    def test_wrong_side_exit_math(self):
        t=trade(side=-1,stop=7004,target=6992,exit=6998)
        a=run([t],[q(300,6998.75),q(900,7000),q(915,6999.75)])
        self.assertEqual(pick(a,"stagnation")["status"],"sampled_estimate")
        self.assertEqual(pick(a,"stagnation")["estimated_net"],-2.5)
    def test_session_cutoff_and_post_close_book(self):
        self.assertEqual(tape([q(7200,7000)],"/MESH27",OPEN,CLOSE),[])
        a=run([trade(exit=6995,exit_at=ts(100),exit_decided_at=ts(100),exit_reason="stop",pnl=-27.5)],[],[ctx(-2)])
        self.assertEqual(pick(a,"trend_extension")["status"],"not_applicable")
    def test_exact_worker_regime_adapter(self):
        d=dict(at=ts(-1),bar=ts(-60),state="pending",contract="/MESH27",signal_id="s1",
                regime_selector=dict(version="regime-selector.1",native="prefer",at=ts(-1),
                                     context_bar=ts(-60),regime="Range",direction=0))
        a=run([trade()],[q(10,7004),q(20,7002),q(30,7001.75)],parity=payload([],research_only=True,contract="/MESH27",decisions=[d]))
        self.assertEqual(pick(a,"range_protect")["status"],"sampled_estimate")
    def test_conflicting_book_is_not_selected(self):
        self.assertFalse(tape([q(2,7000),q(2,7001)],"/MESH27",OPEN,CLOSE))

if __name__=="__main__":unittest.main()

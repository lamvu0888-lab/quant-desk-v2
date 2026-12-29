import copy
import unittest
from research.regime_fusion_shadow import evaluate, futures_snapshots, option_snapshot, report, RULES

BAR="2026-12-23T15:00:00+00:00"
AT="2026-12-23T15:00:01+00:00"
DAY="2026-12-23"

def snapshot(names=("EMA 8/10 continuation","VWAP reclaim/rejection"),symbol="MES",regime="Trend",side=1):
    contract="MESH27" if symbol=="MES" else "MNQH27" if symbol=="MNQ" else None
    ctx=dict(symbol=symbol,regime=regime,direction=side,bar=BAR,at=AT,verified=True)
    return dict(symbol=symbol,session=DAY,at=AT,bar=BAR,contract=contract,source_id="scan",complete=True,
                context=ctx,votes=[dict(symbol=symbol,session=DAY,setup=name,side=side,id=str(i),
                                        at=AT,bar=BAR,contract=contract,eligible=True)
                                    for i,name in enumerate(names)])

class FusionTest(unittest.TestCase):
    def test_trend(self):
        s=snapshot(); before=copy.deepcopy(s)
        r=evaluate(s)
        self.assertEqual(s,before)
        self.assertEqual(r["state"],"hypothesis")
        self.assertEqual(r["additional_candles_required"],0)
        self.assertEqual(r["input_wait_seconds"],0)
        self.assertEqual(r["executable_fill"],"unverified")
        self.assertIsNone(r["realized_pnl"])
        self.assertEqual(r["mode"],"SHADOW_ONLY")
    def test_correlated_ma(self):
        self.assertEqual(evaluate(snapshot(("EMA 9/21 pullback","EMA 8/10 continuation","Multi-timeframe continuation")))["state"],"wait")
    def test_shared_sweep(self):
        self.assertEqual(evaluate(snapshot(("Failed breakout reversal","Liquidity sweep reversal"),regime="Range"))["state"],"wait")
    def test_breakout(self):
        r=evaluate(snapshot(("Opening range breakout","Market structure breakout","Volume expansion breakout"),regime="Expansion"))
        self.assertEqual(r["state"],"hypothesis")
        self.assertEqual(r["evidence_axes"],["price_break","volume_expansion"])
    def test_range(self):
        self.assertEqual(evaluate(snapshot(("Range reversal","VWAP mean reversion"),regime="Range"))["state"],"hypothesis")
    def test_range_wrong_rules(self):
        self.assertEqual(evaluate(snapshot(regime="Range"))["state"],"no_trigger")
    def test_conflict(self):
        s=snapshot();s["votes"][1]["side"]=-1
        self.assertEqual(evaluate(s)["state"],"conflict")
    def test_direction_mismatch(self):
        s=snapshot();s["context"]["direction"]=-1
        self.assertEqual(evaluate(s)["state"],"wait")
    def test_stale_regime(self):
        s=snapshot();s["context"]["at"]="2026-12-23T14:58:00+00:00"
        self.assertEqual(evaluate(s)["state"],"unverified")
    def test_mismatched_regime_bar(self):
        s=snapshot();s["context"]["bar"]="2026-12-23T14:59:00+00:00"
        self.assertEqual(evaluate(s)["state"],"unverified")
    def test_missing_regime(self):
        s=snapshot();s["context"]={}
        self.assertEqual(evaluate(s)["state"],"unverified")
    def test_future_vote(self):
        s=snapshot();s["votes"][1]["at"]="2026-12-23T15:00:02+00:00"
        self.assertEqual(evaluate(s)["state"],"wait")
    def test_wrong_contract(self):
        s=snapshot();s["votes"][1]["contract"]="MESM27"
        self.assertEqual(evaluate(s)["state"],"wait")
    def test_other_symbol(self):
        s=snapshot();s["votes"][1]["symbol"]="MNQ"
        self.assertEqual(evaluate(s)["state"],"wait")
    def test_other_session(self):
        s=snapshot();s["votes"][1]["session"]="2026-12-22"
        self.assertEqual(evaluate(s)["state"],"wait")
    def test_ineligible(self):
        s=snapshot();s["votes"][1]["eligible"]=False
        self.assertEqual(evaluate(s)["state"],"wait")
    def test_no_input(self):
        self.assertEqual(evaluate(snapshot(()))["state"],"no_trigger")
    def test_missing_cash_distinct(self):
        s=snapshot();self.assertEqual(evaluate(s)["with_cash"],"hypothesis")
        for v in s["votes"]:v["cash_cohort"]="opposing"
        r=evaluate(s)
        self.assertEqual(r["native"],"hypothesis")
        self.assertEqual(r["with_cash"],"opposing")
    def test_dedupe(self):
        s=snapshot();t=copy.deepcopy(s);t["at"]="2026-12-23T15:00:02+00:00"
        r=list(report([t,s]));self.assertEqual([x["state"] for x in r],["hypothesis","duplicate"])
    def test_future_adapter(self):
        s=snapshot();rows=[]
        for v in s["votes"]:
            rows.append(dict(name=v["setup"],side=v["side"],signal_id=v["id"],at=AT,bar=BAR,contract=s["contract"],
                             state="pending",regime_selector=dict(regime="Trend",direction=1,context_bar=BAR,at=AT,native="prefer",cash_cohort="missing")))
        p=dict(session=DAY,parity=dict(research_only=True,decisions=rows))
        self.assertEqual(evaluate(next(futures_snapshots("MES",p)))["state"],"hypothesis")
        rows[1]["state"]="rejected"
        self.assertEqual(evaluate(next(futures_snapshots("MES",p)))["state"],"wait")
    def test_option_adapter(self):
        s=snapshot(("Range reversal","Value area reversal"),symbol="SPY",regime="Range")
        p=dict(phase="evaluated",scan_grants=["paper"],entry_bar_at=BAR,stages={},refs={},families={},queued_at={})
        for family,name in (("original","Range reversal"),("profile_value_entry","Value area reversal")):
            p["stages"][family]=dict(setup=name,direction=1,status="ENTER LONG",entry_bar=BAR)
            p["refs"][family]=family
            p["families"][family]="candidate queued"
            p["queued_at"][family]=AT
        self.assertEqual(evaluate(option_snapshot("SPY",DAY,"scan",AT,p))["state"],"unverified")
        self.assertEqual(evaluate(option_snapshot("SPY",DAY,"scan",AT,p,s["context"]))["state"],"hypothesis")
        p["families"]["profile_value_entry"]="option ranking rejected"
        self.assertEqual(evaluate(option_snapshot("SPY",DAY,"scan",AT,p,s["context"]))["state"],"wait")
    def test_bad_clock(self):
        s=snapshot();s["at"]="2026-12-23T15:00:01"
        self.assertEqual(evaluate(s)["state"],"unverified")
    def test_stale_batch(self):
        s=snapshot();s["at"]="2026-12-23T15:02:00+00:00"
        self.assertEqual(evaluate(s)["state"],"unverified")
    def test_two_tied_clusters(self):
        s=snapshot(("EMA 8/10 continuation","VWAP reclaim/rejection","Opening range breakout","Volume expansion breakout"))
        self.assertEqual(evaluate(s)["state"],"wait")

if __name__=="__main__":
    unittest.main()

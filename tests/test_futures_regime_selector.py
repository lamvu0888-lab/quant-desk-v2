"""Forward selector attribution: no active or existing shadow trade is changed."""
from copy import deepcopy
from datetime import timedelta
import unittest
from unittest.mock import patch

from futures_lab import parity
from futures_lab.engine import STRATEGIES
from futures_lab.worker import execute_pending, execute_exits
from test_futures_cash_context_audit import AT, OPEN, CLOSE, DAY, NAME, book, context, row, signal


def selection(name=NAME, regime="Trend", direction=1, cash=None, **changes):
    ctx=dict(context(cash),regime=regime,direction=direction)
    ctx.update(changes)
    p=parity.blank(DAY,"/MESH27",AT)
    parity.record_research_decision("MES",p,name,signal(),AT,"pending","fixture",ctx)
    return p["decisions"][-1].get("regime_selector", {})


class SelectorTests(unittest.TestCase):
    def test_trend_prefers_aligned_ema_not_range_reversal(self):
        self.assertEqual(selection()["native"],"prefer")
        self.assertEqual(selection(STRATEGIES[7])["native"],"deprioritize")
        self.assertEqual(selection(direction=-1)["native"],"deprioritize")

    def test_range_prefers_reversals_and_vwap(self):
        for name in (STRATEGIES[2],STRATEGIES[3],STRATEGIES[6],STRATEGIES[7],STRATEGIES[9],STRATEGIES[12],STRATEGIES[14]):
            self.assertEqual(selection(name,"Range",0)["native"],"prefer",name)
        self.assertEqual(selection(STRATEGIES[4],"Range",0)["native"],"deprioritize")

    def test_compression_prefers_expansion_detector(self):
        self.assertEqual(selection(STRATEGIES[11],"Compression",0)["native"],"prefer")
        self.assertEqual(selection(STRATEGIES[10],"Compression",0)["native"],"deprioritize")

    def test_expansion_requires_aligned_direction_for_momentum(self):
        self.assertEqual(selection(STRATEGIES[10],"Expansion",1)["native"],"prefer")
        self.assertEqual(selection(STRATEGIES[10],"Expansion",-1)["native"],"deprioritize")
        self.assertEqual(selection(STRATEGIES[7],"Expansion",1)["native"],"deprioritize")

    def test_opposing_cash_changes_only_overlay(self):
        a=selection(cash={"SPX":row(-1)})
        self.assertEqual((a["native"],a["with_cash"],a["cash_cohort"]),("prefer","deprioritize","opposing"))
        b=selection(cash={"SPX":row(1),"SPY":row(-1)})
        self.assertEqual((b["native"],b["with_cash"],b["cash_cohort"]),("prefer","prefer","mixed"))

    def test_missing_stale_and_closed_cash_do_not_veto_native(self):
        stale=dict(row(-1),bar=(AT-timedelta(seconds=95)).isoformat())
        for kw,expected in [({"cash":{"SPX":stale}},"unverified"),({},"unverified"),
                            ({"cash":{"SPX":row(-1)},"cash_session":{"open":(OPEN-timedelta(days=1)).isoformat(),"close":(CLOSE-timedelta(days=1)).isoformat()}},"outside regular session")]:
            a=selection(**kw)
            self.assertEqual((a["native"],a["with_cash"],a["cash_cohort"]),("prefer","prefer",expected))

    def test_stale_future_wrong_symbol_or_unknown_regime_are_unverified(self):
        for changes in ({"bar":(AT-timedelta(seconds=86)).isoformat()},
                        {"bar":(AT+timedelta(seconds=1)).isoformat()},
                        {"symbol":"MNQ"},{"state":"Collecting evidence"},{"regime":"Unknown"}):
            c=context()
            c.update(changes)
            p=parity.blank(DAY,"/MESH27",AT)
            parity.record_research_decision("MES",p,NAME,signal(),AT,"pending","fixture",c)
            a=p["decisions"][-1]["regime_selector"]
            self.assertEqual((a["native"],a["with_cash"]),("unverified","unverified"))

    def test_shadow_deprioritized_trade_still_fills_and_exits_unchanged(self):
        p=parity.blank(DAY,"/MESH27",AT)
        c=context({"SPX":row(-1)})
        with patch.object(parity,"context",return_value=c), \
             patch.object(parity,"research_signals",return_value=({NAME:signal()},22,True)):
            parity.advance("MES",p,[{"time":AT.isoformat()}],None,AT,OPEN,CLOSE,OPEN,{})
        a=p["decisions"][-1]["regime_selector"]
        ident=p["pending"][NAME]["signal_id"]
        self.assertEqual(a["with_cash"],"deprioritize")
        self.assertNotIn("regime_selector",p["pending"][NAME])
        t=AT+timedelta(seconds=1)
        execute_pending("MES",p,book(t,5999.75,6000,"/MESM27"),t,OPEN,CLOSE)
        self.assertNotIn(NAME,p["positions"])
        execute_pending("MES",p,book(t,5999.75,6000),t,OPEN,CLOSE)
        self.assertEqual(p["positions"][NAME]["signal_id"],ident)
        t+=timedelta(seconds=1)
        execute_exits("MES",p,book(t,6005,6005.25),t,OPEN,CLOSE)
        self.assertEqual(p["trades"][NAME][0]["pnl"],22.50)
        self.assertEqual(p["trades"][NAME][0]["signal_id"],ident)
        result=parity.regime_selector_report(p)
        self.assertEqual(result["native"]["prefer"]["net_pnl"],22.50)
        self.assertEqual(result["with_cash"]["deprioritize"]["net_pnl"],22.50)

    def test_report_separates_observed_candidate_states_and_open_positions(self):
        p=parity.blank(DAY,"/MESH27",AT)
        c=context()
        parity.record_research_decision("MES",p,NAME,signal(),AT,"pending","fixture",c)
        parity.record_research_decision("MES",p,STRATEGIES[1],signal(),AT,"rejected","risk gate",c)
        p["positions"][NAME]={"signal_id":"open"}
        result=parity.regime_selector_report(p)
        self.assertEqual(result["observed_candidates"],2)
        self.assertEqual(result["candidate_labels"]["native"]["prefer"],{"pending":1,"rejected":1})
        self.assertEqual(result["open"],1)
        self.assertEqual(result["native"]["prefer"]["closed"],0)
        self.assertIsNone(result["native"]["prefer"]["win_rate"])

    def test_report_excludes_nonpaper_state(self):
        p=parity.blank(DAY,"/MESH27",AT)
        p["research_only"]=False
        with self.assertRaises(ValueError):
            parity.regime_selector_report(p)

    def test_report_does_not_relabel_old_trades_or_count_rejected_as_filled(self):
        p=parity.blank(DAY,"/MESH27",AT)
        c=context({"SPX":row()})
        ident=parity.record_research_decision("MES",p,NAME,signal(),AT,"rejected","invalid setup",c)
        trade=dict(signal(),signal_id=ident,seen_at=AT.isoformat(),
                   filled_at=(AT+timedelta(seconds=1)).isoformat(),
                   exit_at=(AT+timedelta(seconds=2)).isoformat(),pnl=-7.50)
        p["trades"][NAME].append(trade)
        result=parity.regime_selector_report(p)
        self.assertEqual(result["native"]["unverified"]["net_pnl"],-7.50)
        self.assertEqual(result["native"]["prefer"]["closed"],0)

    def test_report_requires_unique_initial_decision_and_distinct_signal_times(self):
        p=parity.blank(DAY,"/MESH27",AT)
        c=context()
        for name in (NAME,STRATEGIES[1]):
            ident=parity.record_research_decision("MES",p,name,signal(),AT,"pending","fixture",c)
            t=dict(signal(),signal_id=ident,seen_at=AT.isoformat(),
                   filled_at=(AT+timedelta(seconds=1)).isoformat(),
                   exit_at=(AT+timedelta(seconds=2)).isoformat(),pnl=5.0)
            p["trades"][name].append(t)
        result=parity.regime_selector_report(p)
        self.assertEqual(result["native"]["prefer"]["closed"],2)
        self.assertEqual(result["native"]["prefer"]["distinct_signal_times"],1)
        p["decisions"].append(deepcopy(p["decisions"][0]))
        result=parity.regime_selector_report(p)
        self.assertEqual(result["native"]["unverified"]["closed"],1)


if __name__=="__main__":
    unittest.main()

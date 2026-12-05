"""Observed Level One delta safety checks, using synthetic futures updates only."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import unittest
from schwab_cvd import FuturesCVD

T=1795188600.0  # A fixed timestamp; reset-boundary test uses explicit UTC timestamps.


def row(stamp=T,volume=100,size=3,price=730.25,**extra):
    return {'key':'/ES','1':730,'2':730.25,'3':price,'8':volume,'9':size,
            '10':int(stamp*1000),'11':int(stamp*1000),'34':'/ESZ26',**extra}


class CVDTests(unittest.TestCase):
    def setUp(self):
        self.cvd=FuturesCVD()
        self.cvd.quote(row(),now=T)

    def emit(self,offset=1,**kwargs):
        self.cvd.quote(row(T+offset,**kwargs),now=T+offset)
        return self.cvd.view('SPX',now=T+offset)

    def test_baseline_is_not_executed_volume(self):
        view=self.cvd.view('SPX',now=T)
        self.assertFalse(view['available'])
        self.assertIsNone(view['value'])
        self.assertEqual(view['unclassified'],0)

    def test_buy_sell_and_net(self):
        view=self.emit(volume=103)
        self.assertEqual(view['value'],3)
        view=self.emit(2,volume=105,size=2,price=730)
        self.assertEqual((view['buy'],view['sell'],view['value']),(3,2,1))
        self.assertTrue(view['available'])
        self.assertFalse(view['exact'])
        self.assertEqual(view['mode'],'estimated')

    def test_volume_jump_counts_only_last_observed_trade(self):
        view=self.emit(volume=120,size=3)
        self.assertEqual(view['value'],3)
        self.assertEqual(view['unclassified'],17)
        self.assertEqual(view['classified_fraction'],3/20)

    def test_midpoint_locked_crossed_or_old_quote_is_unclassified(self):
        for baseline,price,offset in [({},730.125,1),({'2':730},730,1),({'2':729},730,1),({},730.25,3)]:
            cvd=FuturesCVD();cvd.quote(row(**baseline),now=T)
            cvd.quote(row(T+offset,103,price=price),now=T+offset)
            view=cvd.view('SPX',now=T+offset)
            self.assertIsNone(view['value'])
            self.assertEqual(view['unclassified'],3)

    def test_duplicate_and_same_millisecond_ambiguity(self):
        self.emit(volume=103)
        self.emit(volume=103)
        view=self.emit(volume=107,size=4)
        self.assertEqual(view['value'],3)
        self.assertEqual(view['unclassified'],4)

    def test_out_of_order_does_not_mutate_quote_or_contract(self):
        self.emit(volume=103)
        self.cvd.quote(row(T-1,500,price=1,**{'1':1,'2':2,'34':'/ESH27'}),now=T+1)
        view=self.emit(2,volume=106)
        self.assertEqual(view['value'],6)
        self.assertEqual(view['contract'],'/ESZ26')

    def test_quote_only_update_never_replays_last_trade(self):
        self.emit(volume=103)
        self.cvd.quote({'key':'/ES','1':730,'2':730.25,'10':int((T+1.5)*1000)},now=T+1.5)
        self.assertEqual(self.cvd.view('SPX',now=T+1.5)['value'],3)
        # Changed-only price/size are retained, but fresh trade time AND total volume are required.
        self.cvd.quote({'key':'/ES','11':int((T+2)*1000),'8':106},now=T+2)
        self.assertEqual(self.cvd.view('SPX',now=T+2)['value'],6)

    def test_last_size_larger_than_volume_change_not_counted(self):
        view=self.emit(volume=101,size=3)
        self.assertIsNone(view['value'])
        self.assertEqual(view['unclassified'],1)

    def test_gap_requires_new_baseline_and_does_not_fill_missing_volume(self):
        self.emit(volume=103)
        self.cvd.gap('fixture disconnect')
        self.assertIsNone(self.cvd.view('SPX',now=T+1)['value'])
        self.emit(2,volume=1000)
        view=self.emit(3,volume=1003)
        self.assertEqual(view['value'],3)
        self.assertEqual(view['unclassified'],0)
        self.assertEqual(view['started'],T+2)

    def test_contract_and_volume_rolls_reset_subtotal(self):
        self.emit(volume=103)
        view=self.emit(2,volume=200,**{'34':'/ESH27'})
        self.assertIsNone(view['value'])
        self.assertEqual(view['contract'],'/ESH27')
        self.emit(3,volume=203,**{'34':'/ESH27'})
        view=self.emit(4,volume=2,**{'34':'/ESH27'})
        self.assertIsNone(view['value'])
        self.assertEqual(view['unclassified'],0)

    def test_0930_et_reset(self):
        from datetime import datetime,timezone
        stamp=datetime(2026,11,20,14,29,58,tzinfo=timezone.utc).timestamp()
        cvd=FuturesCVD();cvd.quote(row(stamp),now=stamp)
        cvd.quote(row(stamp+1,103),now=stamp+1)
        self.assertEqual(cvd.view('SPX',now=stamp+1)['value'],3)
        cvd.quote(row(stamp+2,106),now=stamp+2)
        self.assertIsNone(cvd.view('SPX',now=stamp+2)['value'])
        cvd.quote(row(stamp+3,109),now=stamp+3)
        view=cvd.view('SPX',now=stamp+3)
        self.assertEqual(view['value'],3)
        self.assertEqual(view['session'],'2026-11-20')

    def test_stale_delayed_and_disabled_not_live(self):
        self.emit(volume=103)
        self.assertFalse(self.cvd.view('SPX',now=T+20)['available'])
        self.cvd.quote(row(T+2,106,delayed=True),now=T+2)
        self.assertIsNone(self.cvd.view('SPX',now=T+2)['value'])
        cvd=FuturesCVD(enabled=False);cvd.quote(row(),now=T)
        self.assertFalse(cvd.view('SPX',now=T)['available'])
        self.assertIn('disabled',cvd.view('SPX',now=T)['message'])

    def test_nan_future_wrong_symbol_and_empty_rows_do_not_add_delta(self):
        for bad in [{},row(T+1,103,price=float('nan')),row(T+100,106),{'key':'/NQ',**{k:v for k,v in row().items() if k!='key'}}]:
            self.cvd.quote(bad,now=T+1)
        self.assertFalse(self.cvd.view('SPX',now=T+1)['available'])

    def test_points_are_bounded_and_single_value_per_minute(self):
        self.emit(volume=103);self.emit(2,volume=106)
        self.assertEqual(len(self.cvd.view('SPX',now=T+2)['points']),1)
        self.assertEqual(self.cvd.view('SPX',now=T+2)['points'][0]['value'],6)
        self.assertEqual(self.cvd.points.maxlen,1440)


if __name__=='__main__': unittest.main()

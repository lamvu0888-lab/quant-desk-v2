import json
import tempfile
import time
import unittest
from pathlib import Path

from schwab_depth_bridge import SchwabStream, SubscriptionSet
from schwab_liquidity import LiquidityStore, normalize_book


def frame(stamp,bids=None,asks=None):
    return {'key':'SPY','1':int(stamp*1000),
            '2':[{'0':str(p),'1':q} for p,q in (bids or [])],
            '3':[{'0':str(p),'1':q} for p,q in (asks or [])]}


class LiquidityTests(unittest.TestCase):
    def setUp(self):
        self.t=int(time.time())-120
        self.store=LiquidityStore()

    def tearDown(self):
        self.store.db.close()

    def put(self,offset,bids=None,asks=None):
        self.store.book(normalize_book(frame(self.t+offset,bids,asks),'NYSE_BOOK'))

    def rows(self):
        return self.store.view('SPY',self.t-5,self.t+60)['segments']

    def test_full_book_removal_and_size_changes(self):
        self.put(0,[(730,100)],[(731,200)])
        self.put(2,[(730,400)],[(731,200)])
        self.put(4,[],[(731,200)])
        rows=self.rows()
        bids=sorted([r for r in rows if r['side']=='bids'],key=lambda r:r['start'])
        self.assertEqual([(r['quantity'],r['end'],r['reason']) for r in bids],
                         [(100,self.t+2,'size changed'),(400,self.t+4,'removed')])
        asks=[r for r in rows if r['side']=='asks']
        self.assertEqual(len(asks),1)
        self.assertIsNone(asks[0]['end'])

    def test_trade_touch_closes_band_and_replenishment_starts_new_one(self):
        self.put(0,[(730,100)],[(731,200)])
        # Quote-only changes cannot be mistaken for executed trades.
        self.store.quote({'key':'SPY','1':732,'2':733})
        self.assertEqual(len(self.store.active['SPY']),2)
        self.store.quote({'key':'SPY','3':731,'35':(self.t+1)*1000})
        touched=[r for r in self.rows() if r['reason']=='price reached']
        self.assertEqual(len(touched),1)
        self.assertEqual(touched[0]['side'],'asks')
        self.put(2,[(730,100)],[(731,350)])
        new=[r for r in self.rows() if r['side']=='asks' and r['end'] is None]
        self.assertEqual((new[0]['start'],new[0]['quantity']),(self.t+2,350))
        self.assertFalse(self.store.view('SPY',self.t,self.t+10)['cvd']['available'])

    def test_partial_quote_and_stream_gap(self):
        self.put(0,[],[(731,200)])
        self.store.quote({'key':'SPY','3':731})
        self.assertEqual(len(self.store.active['SPY']),1)
        self.store.quote({'key':'SPY','35':(self.t+1)*1000})
        self.assertEqual(len(self.store.active['SPY']),0)
        self.put(2,[(730,100)])
        self.store.gap('reconnecting')
        rows=self.rows()
        self.assertFalse(any(r['end'] is None for r in rows))
        self.assertEqual(self.store.status,'offline')
        self.put(2,[(730,100)])
        self.assertEqual(len(self.store.active['SPY']),0,'old book cannot bridge the gap')
        self.put(5,[(730,100)])
        self.assertEqual(next(iter(self.store.active['SPY'].values()))['start'],self.t+5)

    def test_restart_closes_saved_active_intervals(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'dom.sqlite3'
            original=LiquidityStore(path)
            original.book(normalize_book(frame(self.t,[(730,100)]),'NYSE_BOOK'))
            original.flush(force=True)
            original.db.close()
            restored=LiquidityStore(path)
            try:
                rows=restored.view('SPY',self.t-1,self.t+5)['segments']
                self.assertEqual(rows[0]['reason'],'recorder restart')
                self.assertEqual(rows[0]['end'],self.t)
            finally:
                restored.db.close()

    def test_stream_parser_keeps_venues_distinct(self):
        subs=SubscriptionSet(['SPY'])
        stream=SchwabStream(None,self.store,subs)
        stream.consume({'data':[{'service':'NYSE_BOOK','content':[frame(time.time(),[(730,100)])]}]})
        stream.consume({'data':[{'service':'NASDAQ_BOOK','content':[frame(time.time(),[(730,900)])]}]})
        self.assertEqual(self.store.books['SPY']['service'],'NYSE_BOOK')
        self.assertEqual(self.store.books['SPY']['bids'],[[730,100]])
        with self.assertRaises(ValueError):
            normalize_book({'key':'SPY','1':int(time.time()*1000),'2':[]},'NYSE_BOOK')
        with self.assertRaises(ValueError):
            normalize_book(frame(time.time()+50),'NYSE_BOOK')


if __name__=='__main__':
    unittest.main()

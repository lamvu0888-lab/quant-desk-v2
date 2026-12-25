import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import timedelta
import profit_quality as q


class Evidence(unittest.TestCase):
    base=q.stamp('2026-12-23T15:00:00+00:00')

    def record(self,n,ts,book='Baseline'):
        return q.row('2026-12-23','MES',book,'Range',self.base,self.base+timedelta(seconds=ts),
                     n,None,None,n+250,self.base,self.base.isoformat())

    def test_costs_drawdown(self):
        rows=[self.record(n,t) for n,t in [(-100,1),(500,2),(-200,2),(-250,3)]]
        s=q.summarize(rows)
        self.assertEqual((s['total'],s['dd'],s['ev']),(-50,250,-12.5))
        self.assertAlmostEqual(s['pf'],500/550)
        self.assertEqual(s['curve'],q.summarize(rows[::-1])['curve'])

    def test_unknown(self):
        self.assertIsNone(q.summarize([])['total'])
        self.assertIsNone(q.summarize([self.record(5,1)])['pf'])
        self.assertIsNone(q.summarize([self.record(0,1)])['avgwin'])
        with self.assertRaises(ValueError):q.stamp('2026-12-23')
        with self.assertRaises(ValueError):q.cents(1.234)

    def test_correlation(self):
        a=self.record(50,1)
        b=self.record(-150,2)
        b['strategy']='Second'
        self.assertEqual(q.overlap([b,a])['total'],50)
        self.assertEqual(q.overlap([a,self.record(1,2,'Enhanced')])['n'],2)
        del b['seen']
        self.assertIsNone(q.overlap([a,b]))

    def test_bins(self):
        self.assertEqual(self.record(0,1)['half'],'10:00')
        self.assertEqual(q.row('d','MES','b','x',self.base+timedelta(minutes=30),self.base,0,None,None)['half'],'10:30')

    def test_split(self):
        samples=[(str(i),self.base+timedelta(days=i),(i,)*6,i) for i in range(6)]
        pairs=q.analogs(samples)
        self.assertEqual([(a,c) for a,b,c,d,e in pairs],[('4','3'),('5','3')])
        samples[-1]=(*samples[-1][:3],999)
        self.assertEqual(q.analogs(samples)[-1][:4],pairs[-1][:4])

    def test_holes(self):
        bars=[dict(time=(self.base+timedelta(minutes=i)).isoformat(),close=100+i) for i in range(61)]
        self.assertEqual(len(q.patterns('d',bars)),1)
        self.assertFalse(q.patterns('d',bars[:44]+bars[45:]))
        self.assertFalse(q.patterns('d',bars+bars[:1]))

    def test_options(self):
        t=dict(symbol='SPX',state='CLOSED',session='2026-12-23',track='<script>',qty=2,
               opened=self.base.isoformat(),fills=[dict(pnl=n,qty=1,at=self.base.isoformat()) for n in (2,-3)])
        rows=list(q.options_rows([t]))
        self.assertEqual(rows[0]['net'],-100)
        self.assertNotIn('<script>',q.render(rows))
        t['qty']=3
        with self.assertRaises(ValueError):list(q.options_rows([t]))

    def test_sqlite(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'journal'
            with q.closing(sqlite3.connect(f)) as c:
                c.execute('create table qd_paper_trade(id,session,state,body)')
                c.execute('insert into qd_paper_trade values(1,2,?,?)',('SKIPPED',json.dumps(dict(state='SKIPPED',symbol='SPY',reason='Expired'))))
                c.commit()
            before=f.read_bytes()
            self.assertEqual(q.read(lambda:sqlite3.connect(f),'SPY'),([],{'Expired':1},[]))
            self.assertEqual(before,f.read_bytes())
            with self.assertRaises(sqlite3.Error):q.read(lambda:sqlite3.connect(':memory:'),'QQQ')

    def test_futures_validation(self):
        with self.assertRaises(ValueError):list(q.future_rows('MES','2026-12-23',dict(mode='REPLAY')))
        with self.assertRaises(ValueError):q.read(None,'ANY')

    def test_missing_heatmap(self):
        t=self.record(0,1)
        self.assertIn('Unrecorded',q.matrix([t],'strategy','regime','x'))
        self.assertIn('unavailable',q.render([]))

if __name__=='__main__':unittest.main()

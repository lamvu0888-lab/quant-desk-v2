import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from hedge_context import align, book_point, native_legs, quote_returns, read_book_returns, stamp

DAY='2026-12-28'
def iso(h,m,s=0):
    return f'{DAY}T{h:02d}:{m:02d}:{s:02d}+00:00'
def quote(m,bid=7000,**kw):
    return dict(source='Schwab',contract='/MESH27',at=iso(14,m,49),observed=iso(14,m,50),
                bid=bid,ask=bid+.25,bid_size=2,ask_size=1)|kw
def point(m,bid=7000,**kw):
    return book_point('MES',iso(14,m,50),quote(m,bid,**kw))
def event(m,price,model='2.8.6',scope='All DTE',gex=-100,source='Schwab'):
    e=[None]*26
    e[:5]=[stamp(iso(14,m,2)),scope,stamp(iso(14,30)),gex,stamp(iso(14,30,1))]
    e[6]='Trend';e[19]=price;e[20]=source;e[23]=model;e[24]=stamp(iso(14,m));e[25]={}
    return e

class ContextTest(unittest.TestCase):
    def test_quote_rejects_wrong_contract_stale_missing_size_and_crossed(self):
        self.assertIsNotNone(point(30))
        for patch in ({'contract':'/MNQH27'},{'contract':'MES'},{'bid_size':None},
                      {'at':iso(14,29,20)},{'observed':iso(14,30,51)},
                      {'ask':6999.75},{'ask':7001.25},{'source':'Other'}):
            self.assertIsNone(point(30,**patch),patch)
    def test_returns_no_gaps_rolls_or_conflicting_quotes(self):
        a,b,c=point(30),point(31,7001),point(32,7002,contract='/MESM27')
        self.assertGreater(quote_returns([a,b])[stamp(iso(14,32))]['change'],0)
        self.assertFalse(quote_returns([a,c]))
        self.assertFalse(quote_returns([b,c]))
        self.assertFalse(quote_returns([a,b,dict(b,mid=7010)]))
    def test_native_only_timely_and_qualified(self):
        at=iso(14,31);seen=stamp(iso(14,31,2))
        leg=dict(contract='/ESH27',time=at,last_trade=iso(14,31,1),coverage=.4,change_pct=.1,velocity=12,samples=8)
        signal=dict(at=at,futures_cvd=dict(at=at,shadow=True,source='Schwab sampled futures quotes',
            quality='Estimated · sampled last trades',legs={'ES':leg}))
        self.assertIn('ES',native_legs('SPX',signal,seen))
        for patch in ({'last_trade':iso(14,31,3)},{'coverage':0},{'contract':'/NQH27'},{'samples':1}):
            original=dict(leg);leg.update(patch)
            self.assertFalse(native_legs('SPX',signal,seen))
            leg.clear();leg.update(original)
    def test_alignment_is_model_scope_time_and_provider_safe(self):
        a,b=event(31,7000),event(32,7001)
        book=quote_returns([point(30),point(31,7001)])
        result,=align('SPX',[a,b],book)
        self.assertEqual(result['relationship'],'Co-move')
        for change in (event(32,7001,model='other'), event(32,7001,scope='different'),
                       event(32,7001,source='Webull'),event(34,7001)):
            self.assertFalse(align('SPX',[a,change],book))
        self.assertFalse(align('SPX',[a,b],{}))
        self.assertFalse(align('SPX',[a,b],{k:dict(v,observed=b[0]+1) for k,v in book.items()}))
    def test_read_only_sqlite_archive(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.sqlite'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE qd25_observation(id TEXT,symbol TEXT,kind TEXT,scope TEXT,origin TEXT,payload TEXT)')
                for m in (30,31,32):
                    db.execute('INSERT INTO qd25_observation VALUES(?,?,?,?,?,?)',(str(m),'MES','futures_book_v1',DAY,iso(14,m,50),json.dumps(quote(m,7000+m))))
            class Journal:
                dsn=''
                @contextmanager
                def connection(self):
                    db=sqlite3.connect(path)
                    try:yield db
                    finally:db.close()
                def sql(self,x):return x
            before=path.read_bytes()
            out=read_book_returns(Journal(),DAY,datetime.fromisoformat(iso(14,30)),datetime.fromisoformat(iso(14,32)), 'MES')
            self.assertEqual(list(out),[stamp(iso(14,32))])
            self.assertEqual(before,path.read_bytes())

    def test_disposable_postgres_archive(self):
        import os
        dsn=os.environ.get('QUANT_DESK_TEST_PG_DSN')
        if not dsn:
            self.skipTest('Disposable PostgreSQL not configured')
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        target=conninfo_to_dict(dsn)
        if target.get('host') not in ('127.0.0.1','localhost') or target.get('dbname')!='qd_test':
            self.skipTest('This test requires the isolated loopback qd_test database')
        with psycopg.connect(dsn) as db:
            db.execute('CREATE TEMP TABLE qd25_observation(id TEXT,symbol TEXT,kind TEXT,scope TEXT,origin TEXT,payload TEXT) ON COMMIT PRESERVE ROWS')
            for m in (30,31,32):
                db.execute('INSERT INTO qd25_observation VALUES(%s,%s,%s,%s,%s,%s)',(str(m),'MES','futures_book_v1',DAY,iso(14,m,50),json.dumps(quote(m,7000+m))))
            db.commit()
            class Journal:
                @property
                def dsn(self):return dsn
                @contextmanager
                def connection(self):yield db
                def sql(self,x):return x.replace('?', '%s')
            out=read_book_returns(Journal(),DAY,datetime.fromisoformat(iso(14,30)),datetime.fromisoformat(iso(14,32)), 'MES')
            self.assertEqual(list(out),[stamp(iso(14,32))])
            self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM qd25_observation').fetchone()[0],3)

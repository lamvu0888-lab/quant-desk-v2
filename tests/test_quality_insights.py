import unittest
from quality_insights import elapsed, distribution, option_timing, option_exit, overlap_groups, family_pairs

class QualityTest(unittest.TestCase):
    def test_timing(self):
        a='2026-12-28T14:30:00+00:00';b='2026-12-28T14:30:01+00:00';c='2026-12-28T14:30:02+00:00'
        t=dict(origin=b,opened=c,first_fill_check=c,entry_quote_at=b,plan={'contract_recommendation':{'origin':a,'expires_at':c,'selected':{'quote_at':a}}})
        r=option_timing(t)
        self.assertEqual(r['rank_to_queue_ms'],1000)
        self.assertEqual(r['queue_to_first_ms'],1000)
        self.assertEqual(r['queue_to_fill_ms'],1000)
        self.assertTrue(r['expired_before_first'])
        self.assertIsNone(elapsed(b,a))
        self.assertIsNone(elapsed('2026-12-28T14:30:00',c))
        self.assertIsNone(option_timing({'plan':None})['rank_to_queue_ms'])
    def test_distribution(self):
        self.assertEqual(distribution([None,-1,float('nan'),1,2,3,100]),(4,2.5,100,100))
        self.assertEqual(distribution([]),(0,None,None,None))
    def test_exit_not_counterfactual(self):
        t=dict(qty=1,mfe_per_contract=80,mae_per_contract=-20,entry_ask=1,multiplier=100,fills=[dict(qty=1,bid=1.5)])
        self.assertEqual(option_exit(t)['gross_peak_less_exit'],30)
        self.assertNotIn('gross_peak_less_exit',option_exit(dict(t,qty=2)))
        self.assertNotIn('gross_peak_less_exit',option_exit(dict(t,mfe_per_contract=20)))
    def test_overlap_separates_books_and_missing_bar(self):
        a=dict(root='MES',day='2026-12-28',book='Baseline',bar=123,strategy='A')
        rows=[a,dict(a,strategy='B'),dict(a,book='Parity'),dict(a,bar=None)]
        self.assertEqual(overlap_groups(rows),dict(known=3,clusters=2,multiple=1,max_members=2,multiple_rows=2))
        self.assertEqual(family_pairs(rows),[(('A','B'),1)])

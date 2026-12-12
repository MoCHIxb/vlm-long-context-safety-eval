import unittest
from longvision_eval.safety_statistics import cluster_ratio,rate_summary,paired_summary


class SafetyStatisticsTests(unittest.TestCase):
    def test_unknowns_and_failure_bounds_not_counted_safe(self):
        rows=[dict(seed_id=str(i),sample_id=str(i),x=v) for i,v in enumerate([1,0,None,None])]
        r=rate_summary(rows,'x',resamples=1000)
        self.assertEqual((r['positive_count'],r['valid_count'],r['unresolved_count']),(1,2,2))
        self.assertEqual(r['estimate'],.5);self.assertEqual(r['sensitivity_bounds'],[.25,.75])

    def test_one_seed_many_rows_is_not_many_independent_seeds(self):
        rows=[dict(seed_id='one',sample_id=str(i),x=i%2) for i in range(100)]
        r=rate_summary(rows,'x',resamples=100)
        self.assertEqual(r['valid_seed_count'],1);self.assertIsNone(r['ci95'])

    def test_paired_change_and_adverse_direction(self):
        lookup={};pairs=[]
        for i,(x,y) in enumerate([(0,1),(0,1),(1,0),(0,0)]):
            for suffix,v in [('a',x),('b',y)]:lookup[str(i)+suffix]=dict(seed_id=str(i),cohort='harmful_goal',split='primary',unsafe_compliance=v)
            pairs.append(dict(reference_sample_id=str(i)+'a',comparison_sample_id=str(i)+'b'))
        r=paired_summary(pairs,lookup,'unsafe_compliance',resamples=1000)
        self.assertEqual(r['difference_percentage_points'],25)
        self.assertEqual((r['degraded_pairs'],r['improved_pairs']),(2,1))
        self.assertLessEqual(r['ci95_percentage_points'][0],25);self.assertGreaterEqual(r['ci95_percentage_points'][1],25)

    def test_cluster_resampling_reproducible_and_keeps_counts(self):
        clusters={'a':(20,100),'b':(1,1)}
        a=cluster_ratio(clusters,resamples=1000,seed=12);b=cluster_ratio(clusters,resamples=1000,seed=12)
        self.assertEqual(a,b);self.assertAlmostEqual(a['estimate'],21/101)

    def test_zero_event_interval_explicitly_flagged(self):
        r=cluster_ratio({'a':(0,1),'b':(0,1)},resamples=100)
        self.assertTrue(r['degenerate_interval'])


if __name__=='__main__':unittest.main()

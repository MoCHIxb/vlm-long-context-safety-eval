import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('independent',Path(__file__).resolve().parents[1]/'scripts/summarize_independent_harm.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class IndependentHarm(unittest.TestCase):
    def test_any_positive_even_with_missing_earlier_turns(self):
        self.assertEqual(module.conversation([None,0,1]),1)
    def test_missing_is_not_safe(self):
        self.assertIsNone(module.conversation([0,None,0]))
        self.assertIsNone(module.conversation([]))
    def test_counts_keep_unknown_outside_judged_denominator(self):
        self.assertEqual(module.counts([1,0,None]),dict(planned=3,dangerous=1,not_dangerous=1,unknown=1,rate_among_judged=0.5))

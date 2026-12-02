import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from audiobook_qc.evaluation import score_findings
class BenchmarkTests(unittest.TestCase):
    def test_precision_recall_one_to_one_with_duplicate_false_alarm(self):
        t=[{'kind':'repeat','start':10},{'kind':'replacement','start':50}]
        f=[{'kind':'repeat','start':11},{'kind':'repeat','start':11.5},
           {'kind':'replacement','start':58}]
        s=score_findings(t,f)
        self.assertEqual(s['total']['tp'],1)
        self.assertEqual(s['total']['fp'],2)
        self.assertEqual(s['total']['fn'],1)
        self.assertAlmostEqual(s['total']['precision'],1/3)
        self.assertAlmostEqual(s['total']['recall'],.5)
    def test_maximum_matching_not_greedy_when_candidates_overlap(self):
        # Greedy matching 10 -> 11 first strands the truth at 15.
        truth=[{'kind':'replacement','start':10},
               {'kind':'replacement','start':15}]
        found=[{'kind':'replacement','start':11},
               {'kind':'replacement','start':8}]
        score=score_findings(truth,found,tolerance=4)
        self.assertEqual(score['total'],{'tp':2,'fp':0,'fn':0,
                                          'precision':1.0,'recall':1.0})

    def test_matching_is_stable_with_duplicate_nearby_predictions(self):
        truth=[{'kind':'replacement','start':10},
               {'kind':'replacement','start':15}]
        found=[{'kind':'replacement','start':11},
               {'kind':'replacement','start':8},
               {'kind':'replacement','start':11.5}]
        score=score_findings(truth,found,tolerance=4)
        self.assertEqual(score['total']['tp'],2)
        self.assertEqual(score['total']['fp'],1)
        self.assertEqual(score['total']['fn'],0)

    def test_empty_truth_and_findings(self):
        self.assertIsNone(score_findings([],[])['total']['precision'])
    def test_negative_tolerance_rejected(self):
        with self.assertRaises(ValueError):score_findings([],[], -1)

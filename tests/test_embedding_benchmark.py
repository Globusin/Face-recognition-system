import unittest
from scripts.benchmark_embeddings import rates, estimate_eer


class EmbeddingBenchmarkTests(unittest.TestCase):
    def test_strict_distance_threshold(self):
        samples = [(True,.1),(True,.3),(False,.3),(False,.9)]
        self.assertEqual(rates(samples,.3)['fnmr'],.5)
        self.assertEqual(rates(samples,.3)['fmr'],0)

    def test_empty_class_is_undefined(self):
        self.assertIsNone(rates([(True,.1)],.3)['fmr'])
        self.assertIsNone(estimate_eer([(True,.1)]))

    def test_separable_pairs(self):
        self.assertEqual(estimate_eer([(True,.1),(False,.9)])['eer_approx'],0)

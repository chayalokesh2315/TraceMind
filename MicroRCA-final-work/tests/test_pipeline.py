import unittest
import numpy as np
from microrca.simulator import make_dataset, make_topology
from microrca.rank import Ranker
from microrca.evaluate import metrics_from_ranks


class Pipeline(unittest.TestCase):
    def test_topology_shape(self):
        A = make_topology(12, 0)
        self.assertEqual(A.shape, (12, 12))
        self.assertTrue((A.sum(0) > 0).sum() >= 6)

    def test_ranking_is_permutation_with_missing_signals(self):
        data = make_dataset(10, 2, 10, seed=5)
        m = Ranker(dropout=0.3).fit(data)
        for drop in [(), ("metrics",), ("logs", "traces")]:
            self.assertEqual(sorted(m.rank(data[0], drop)), list(range(10)))

    def test_metric_bounds(self):
        out = metrics_from_ranks([1, 2, 5])
        self.assertTrue(0 <= out["top1"] <= out["top3"] <= 1 and 0 < out["mrr"] <= 1)

    def test_explanation_mentions_suspect(self):
        data = make_dataset(10, 1, 20, seed=6)
        m = Ranker(dropout=0.3).fit(data)
        self.assertIn("Top suspect", m.explain(data[0], ("traces",)))


if __name__ == "__main__":
    unittest.main()

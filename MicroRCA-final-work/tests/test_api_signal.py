import unittest

import numpy as np

from microrca.evaluate import corr_entry, earliest_onset
from microrca.features import incident_scores
from microrca.loaders import load_dir
from microrca.rank import HeuristicRanker
from microrca.simulator import make_dataset
from testbed.collect import build_incident
from testbed.topology import NAMES


class ApiSignal(unittest.TestCase):
    def test_simulated_error_votes_land_on_the_origin_not_its_callers(self):
        d = [i for i in make_dataset(12, 4, 20, seed=11, intensity=1.0) if i["fault"] == "error" and i["A"][:, i["root"]].any()]
        self.assertTrue(d)
        for inc in d:
            votes = inc["api"][inc["t0"]:, :, 0].mean(0)
            self.assertEqual(int(np.argmax(votes)), inc["root"])
            self.assertEqual(int((votes > 0).sum()), 1)

    def test_simulated_memory_fault_shows_degraded_small_responses(self):
        d = [i for i in make_dataset(12, 4, 20, seed=12) if i["fault"] == "memory" and i["A"][:, i["root"]].any()]
        for inc in d:
            r, t0 = inc["root"], inc["t0"]
            self.assertGreater(inc["api"][t0 + 5:, r, 2].mean(), 0.3)
            self.assertLess(inc["api"][t0 + 5:, r, 1].mean(), inc["api"][:t0, r, 1].mean())

    def test_collector_turns_error_bodies_into_votes_and_sizes(self):
        b = 0.5
        tele = {n: {"name": n, "bucket": b, "buckets": {}} for n in NAMES}
        for k in range(20):
            tele["frontend"]["buckets"][str(k)] = {"n": 3, "lat": 30.0, "err": 3, "elog": 3, "wlog": 0, "cpu": 5.0,
                                                   "client": {"catalog": [3, 12.0, 3, 600, 1]}, "origins": {"catalogdb": 3}}
        inc = build_incident(tele, 0.0, 10.0, 5.0, "catalogdb", "error")
        j = NAMES.index("catalogdb")
        self.assertEqual(inc["api"].shape, (20, len(NAMES), 3))
        self.assertEqual(inc["api"][:, j, 0].sum(), 60)
        c = NAMES.index("catalog")
        self.assertAlmostEqual(inc["api"][5, c, 1], 200.0)      # 600 bytes over 3 calls
        self.assertAlmostEqual(inc["api"][5, c, 2], 1 / 3)      # 1 degraded of 3

    def test_old_incidents_without_api_are_marked_missing(self):
        inc = load_dir("data/incidents")[0]
        self.assertIn("api", inc["missing"])
        self.assertIsNone(incident_scores(inc)["api"])

    def test_quiet_api_signal_is_not_amplified(self):
        inc = [i for i in make_dataset(12, 2, 20, seed=13) if i["fault"] == "cpu"][0]
        self.assertLess(incident_scores(inc)["api"].max(), 0.7)  # a cpu fault leaves the API signal quiet

    def test_explanation_cites_api_evidence(self):
        r = HeuristicRanker()
        hits = 0
        for inc in make_dataset(12, 4, 20, seed=14):
            if inc["fault"] == "error" and inc["A"][:, inc["root"]].any():
                s, _ = r.score(inc)
                if int(np.argmax(s)) == inc["root"]:
                    self.assertIn("API evidence", r.explain(inc))
                    hits += 1
        self.assertGreater(hits, 0)

    def test_extra_baselines_return_permutations(self):
        inc = make_dataset(10, 1, 3, seed=15)[0]
        rng = np.random.default_rng(0)
        for fn in (earliest_onset, corr_entry):
            self.assertEqual(sorted(fn(inc, (), rng)), list(range(10)))
            self.assertEqual(sorted(fn(inc, ("metrics",), rng)), list(range(10)))


if __name__ == "__main__":
    unittest.main()

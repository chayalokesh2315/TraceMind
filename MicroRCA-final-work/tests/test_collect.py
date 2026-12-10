import unittest
from testbed.collect import build_incident
from testbed.topology import NAMES


class Collect(unittest.TestCase):
    def test_build_incident_shapes_and_edges(self):
        b = 0.5
        tele = {n: {"name": n, "bucket": b, "buckets": {}} for n in NAMES}
        for k in range(20):
            tele["frontend"]["buckets"][str(k)] = {"n": 3, "lat": 30.0, "err": 0, "elog": 0, "wlog": 0, "cpu": 5.0,
                                                   "client": {"catalog": [3, 12.0, 0]}}
            tele["catalog"]["buckets"][str(k)] = {"n": 3, "lat": 9.0, "err": 0, "elog": 0, "wlog": 0, "cpu": 4.0, "client": {}}
        inc = build_incident(tele, 0.0, 10.0, 5.0, "catalog", "cpu")
        self.assertEqual(inc["metrics"].shape, (20, len(NAMES), 3))
        self.assertEqual(inc["t0"], 10)
        self.assertEqual(inc["A"][NAMES.index("frontend"), NAMES.index("catalog")], 1)
        self.assertEqual(inc["A"].sum(), 1)


if __name__ == "__main__":
    unittest.main()

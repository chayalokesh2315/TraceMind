import unittest
import pandas as pd
from microrca.loaders import from_long_tables


class Loaders(unittest.TestCase):
    def test_long_tables_to_arrays(self):
        rows = [(t, s, "latency", 10.0 + (t >= 5) * 20 * (s == "b")) for t in range(10) for s in ("a", "b")]
        m = pd.DataFrame(rows, columns=["time", "service", "channel", "value"])
        inc = from_long_tables({"metrics": m}, edges=[("a", "b")], t_fault=5, root="b", fault="cpu")
        self.assertEqual(inc["metrics"].shape, (10, 2, 3))
        self.assertEqual(inc["logs"].shape, (10, 2, 2))
        self.assertEqual(inc["t0"], 5)
        self.assertEqual(inc["names"][inc["root"]], "b")
        self.assertEqual(inc["A"][0, 1], 1)
        self.assertGreater(inc["metrics"][7, 1, 1], inc["metrics"][2, 1, 1])


if __name__ == "__main__":
    unittest.main()

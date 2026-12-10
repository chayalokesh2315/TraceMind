import unittest
from microrca.loaders import load_dir
from microrca.monitor import Monitor


class Src:
    kind = "fake"
    settle_s = 0

    def __init__(self, seq):
        self.seq, self.i = seq, 0

    def fetch(self, recent_s=None):
        inc = self.seq[min(self.i, len(self.seq) - 1)]
        self.i += 1
        return inc


class MonitorLogic(unittest.TestCase):
    def test_spike_ignored_sustained_alerts_and_cooldown(self):
        calm = dict(load_dir("data/incidents")[0])
        calm["t0"] = len(calm["metrics"]) - 1          # fault window of one step: no deviation signal
        calm["metrics"] = calm["metrics"] * 0 + 1.0
        calm["logs"], calm["traces"] = calm["logs"] * 0 + 1.0, calm["traces"] * 0 + 1.0
        bad = load_dir("data/incidents")[0]
        hits = []
        m = Monitor(Src([bad, calm, bad, bad, bad]), lambda inc, lvl: hits.append(lvl), confirm=2, cooldown=3600)
        for _ in range(5):
            m.check_once()
        self.assertEqual(len(hits), 1)                  # spike (1st) ignored; sustained 3rd+4th alert once; cooldown blocks 5th


if __name__ == "__main__":
    unittest.main()

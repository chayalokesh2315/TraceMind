import os, shutil, subprocess, tempfile, time, unittest

import numpy as np

from dashboard.server import diagnose, load_repo, make_state, report_md
from microrca.calibration import cv_calibrated, summarize
from microrca.eval_multi import multi_metrics, suspects_f1
from microrca.gitinfo import recent_commits
from microrca.rank import HeuristicRanker
from microrca.simulator import make_dataset


def make_git_repo():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "payment"))
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=Dev One"]
    subprocess.run(git + ["init", "-q", d], check=True)

    def commit(path, text, msg, when):
        with open(os.path.join(d, path), "w", encoding="utf-8") as fh:
            fh.write(text)
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        subprocess.run(git + ["-C", d, "add", "."], check=True, env=env)
        subprocess.run(git + ["-C", d, "commit", "-qm", msg], check=True, env=env)
    commit("payment/main.py", "x = 1\n", "old change", "2026-01-01T10:00:00Z")
    commit("payment/main.py", "x = 2\nwhile True:\n    pass\n", "add retry loop", "2026-03-10T09:00:00Z")
    commit("other.py", "y = 1\n", "unrelated", "2026-03-10T09:30:00Z")
    return d


@unittest.skipUnless(shutil.which("git"), "git not installed")
class GitInfo(unittest.TestCase):
    def test_commits_for_path_flag_recent_and_ignore_other_paths(self):
        d = make_git_repo()
        when = time.mktime((2026, 3, 10, 18, 0, 0, 0, 0, 0)) - time.timezone  # 18:00 UTC the same day
        cs = recent_commits(d, "payment", when=when)
        self.assertEqual([c["subject"] for c in cs], ["add retry loop", "old change"])
        self.assertTrue(cs[0]["recent"] and not cs[1]["recent"])
        self.assertAlmostEqual(cs[0]["age_h"], 9.0, delta=0.5)
        self.assertEqual(recent_commits(d, "other.py", when=when)[0]["subject"], "unrelated")

    def test_non_git_and_hostile_paths_are_safe(self):
        self.assertEqual(recent_commits(tempfile.mkdtemp(), "payment"), [])
        d = make_git_repo()
        self.assertEqual(recent_commits(d, "--all"), [])          # treated as a path after '--', not an option
        self.assertEqual(recent_commits(d, "a\x00b"), [])

    def test_report_includes_recent_changes(self):
        d = make_git_repo()
        with open(os.path.join(d, "servicemap.json"), "w", encoding="utf-8") as fh:
            fh.write('{"checkout": "payment", "payment": "payment", "frontend": "payment"}')
        state = make_state("data/incidents", allow_local=True)
        load_repo(state, d)
        out = diagnose(state, "live-000")
        self.assertTrue(any(c["commits"] for c in out["code"]))
        self.assertIn("Recent changes to this code", report_md(state, "live-000"))


class RolesAndMulti(unittest.TestCase):
    def test_roles_timeline_and_affected(self):
        state = make_state("data/incidents")
        out = diagnose(state, "live-000")
        self.assertIn(out["top"], out["roots"])
        self.assertFalse(set(out["roots"]) & set(out["affected"]))
        self.assertEqual(len(out["roles"]), len(out["names"]))
        self.assertTrue(out["timeline"] == sorted(out["timeline"], key=lambda e: e["steps"]))
        self.assertIn("Affected services", report_md(state, "live-000"))

    def test_multi_fault_simulation(self):
        d = make_dataset(12, 2, 6, seed=3, n_faults=2, adjacent=True)
        for inc in d:
            self.assertEqual(len(set(inc["roots"])), 2)
            a, b = inc["roots"]
            self.assertTrue(inc["A"][a, b] or inc["A"][b, a])    # adjacent: one calls the other
        r = HeuristicRanker()
        s, _ = r.score(d[0])
        self.assertEqual(r.suspects(s)[0], int(np.argmax(s)))

    def test_multi_metrics(self):
        order = np.array([3, 1, 2, 0])
        m = multi_metrics(order, [1, 0])
        self.assertEqual((m["top1_any"], m["recall_at_k"], m["all_in_top3"]), (0.0, 0.5, 0.0))
        self.assertAlmostEqual(m["mrr_any"], 0.5)
        self.assertEqual(suspects_f1([1], [1, 0]), 2 * 1 * 0.5 / 1.5)


class Calibration(unittest.TestCase):
    def test_calibration_summary(self):
        rng = np.random.default_rng(0)
        m = rng.uniform(0, 3, 300)
        ok = (rng.uniform(0, 1, 300) < m / 3).astype(int)           # larger margin -> more often right
        lab = np.where(m > 2, "high", np.where(m > 1, "medium", "low"))
        row = summarize("t", m, ok, lab)
        self.assertGreater(row["auroc"], 0.65)
        self.assertLess(row["brier_calibrated"], row["brier_constant"])
        self.assertEqual(cv_calibrated(m, ok).shape, m.shape)
        self.assertIsNone(summarize("perfect", m, np.ones(300, dtype=int), lab)["auroc"])


if __name__ == "__main__":
    unittest.main()

import unittest
from dashboard.server import diagnose, list_incidents, load_repo, make_state, report_md


class Dashboard(unittest.TestCase):
    def test_diagnose_sim_incident(self):
        state = make_state("data/does-not-exist")
        inc_id = list_incidents(state)[0]["id"]
        out = diagnose(state, inc_id, drop=("traces",))
        self.assertEqual(len(out["ranking"]), 5)
        self.assertNotIn("traces", out["available"])
        self.assertEqual(len(out["fused"]), len(out["names"]))
        self.assertEqual(out["dependency_analysis"]["graph"]["direction"], "caller_to_dependency")
        self.assertEqual(len(out["dependency_analysis"]["graph"]["nodes"]), len(out["names"]))

    def test_repo_linked_diagnosis_and_report(self):
        state = make_state("data/incidents", allow_local=True)
        load_repo(state, ".")
        live = [i["id"] for i in list_incidents(state) if i["id"].startswith("live")]
        out = diagnose(state, live[0])
        self.assertEqual(len(out["code"]), 3)
        self.assertIn("Code to inspect", report_md(state, live[0]))

    def test_remote_only_state_rejects_local_paths(self):
        state = make_state("data/incidents", allow_local=False)
        with self.assertRaises(ValueError):
            load_repo(state, ".")


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest

from microrca.repository_graph import build_repository_graph, analyze_graph_incident


class RepositoryGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        with open(os.path.join(self.root, "docker-compose.yml"), "w", encoding="utf-8") as fh:
            fh.write("""services:
  gateway:
    image: gateway
    depends_on:
      - orders
  orders:
    image: orders
    depends_on:
      - payment
  payment:
    image: payment
""")

    def tearDown(self):
        self.tmp.cleanup()

    def test_builds_caller_to_dependency_edges(self):
        graph = build_repository_graph(self.root)
        pairs = {(e["source"], e["target"]) for e in graph["edges"]}
        self.assertIn(("gateway", "orders"), pairs)
        self.assertIn(("orders", "payment"), pairs)
        payment = next(n for n in graph["nodes"] if n["id"] == "payment")
        self.assertIn("orders", payment["dependents"])

    def test_graph_analysis_ranks_named_failed_dependency_and_impact(self):
        graph = build_repository_graph(self.root)
        result = analyze_graph_incident(graph, "Payment is down; orders are timing out and gateway checkout fails")
        self.assertEqual(result["status"], "hypothesis_only")
        self.assertEqual(result["candidates"][0]["service"], "payment")
        self.assertIn("orders", result["affected_services"])
        self.assertIn("gateway", result["affected_services"])
        self.assertTrue(result["required_runtime_evidence"])


    def test_reads_literal_python_topology_without_executing_it(self):
        os.makedirs(os.path.join(self.root, "testbed"), exist_ok=True)
        with open(os.path.join(self.root, "testbed", "topology.py"), "w", encoding="utf-8") as fh:
            fh.write("TOPOLOGIES = {'shop': {'web': ['orders'], 'orders': ['payment'], 'payment': []}}\nraise RuntimeError('must not execute')\n")
        graph = build_repository_graph(self.root)
        pairs = {(e["source"], e["target"]) for e in graph["edges"]}
        self.assertIn(("web", "orders"), pairs)
        self.assertIn(("orders", "payment"), pairs)

    def test_no_named_service_does_not_invent_a_candidate(self):
        graph = build_repository_graph(self.root)
        result = analyze_graph_incident(graph, "Checkout is slow")
        self.assertEqual(result["status"], "service_not_identified")
        self.assertEqual(result["candidates"], [])


if __name__ == "__main__":
    unittest.main()

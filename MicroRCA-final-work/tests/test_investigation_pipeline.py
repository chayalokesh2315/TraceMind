import unittest
from unittest.mock import patch

import numpy as np

from microrca.investigation_pipeline import InvestigationPipeline, _query_scope, summarize_telemetry


class FakeSource:
    def __init__(self):
        self.services = ["frontend", "checkout-service", "payment-service", "ledger"]
        self.edges = [["frontend", "checkout-service"], ["checkout-service", "payment-service"]]
        self.called = None

    def fetch(self, services=None, edges=None):
        self.called = (services, edges)
        names = list(services or self.services)
        n, t = len(names), 8
        return {
            "names": names,
            "metrics": np.ones((t, n, 3), dtype=float),
            "logs": np.zeros((t, n, 2), dtype=float),
            "traces": np.zeros((t, n, 2), dtype=float),
            "t0": 5,
            "missing": ["traces"],
            "telemetry_status": {
                "metrics": {"configured": True, "ok": True, "samples": 12},
                "logs": {"configured": True, "ok": True, "samples": 0},
                "traces": {"configured": True, "ok": False, "samples": 0},
            },
            "telemetry_window": {"start": 1, "end": 2, "step_seconds": 15},
            "metric_presence": {name: {"cpu": 4, "latency": 4, "error_rate": 4} for name in names},
            "log_query_presence": {name: 2 for name in names},
            "trace_sample_counts": {name: 0 for name in names},
            "configured_edges": [["checkout-service", "payment-service"]],
            "observed_edges": [], "log_evidence": [], "trace_evidence": [],
        }


class InvestigationPipelineTests(unittest.TestCase):
    def setUp(self):
        self.graph = {"nodes": [{"id": n, "name": n} for n in ("frontend", "checkout-service", "payment-service", "ledger")],
                      "edges": [{"source": "frontend", "target": "checkout-service"},
                                {"source": "checkout-service", "target": "payment-service"},
                                {"source": "payment-service", "target": "ledger"}]}

    def test_query_scope_includes_named_service_and_neighbour_dependencies(self):
        scope = _query_scope("Payment service is failing", self.graph,
                             ["frontend", "checkout-service", "payment-service", "ledger"])
        self.assertIn("payment-service", scope)
        self.assertIn("checkout-service", scope)
        self.assertIn("ledger", scope)
        self.assertNotIn("frontend", scope)

    def test_no_named_service_keeps_full_configured_scope(self):
        scope = _query_scope("Why are requests timing out?", self.graph,
                             ["frontend", "checkout-service", "payment-service"])
        self.assertEqual(scope, ["frontend", "checkout-service", "payment-service"])

    def test_summary_distinguishes_missing_trace_data_from_empty_logs(self):
        source = FakeSource()
        incident = source.fetch(services=["payment-service"])
        summary = summarize_telemetry(incident)
        self.assertEqual(summary["available_signals"], ["metrics", "logs"])
        self.assertEqual(summary["missing_signals"], ["traces"])
        self.assertEqual(summary["services"][0]["logs"]["error_count"], 0)
        self.assertIn("evidence_policy", summary)

    def test_pipeline_passes_runtime_evidence_into_repository_investigator(self):
        source = FakeSource()
        valid = {"incident_summary": "payment is slow", "symptom_interpretation": "timeouts",
                 "likely_failing_service": "payment-service",
                 "root_cause_assessment": {"status": "possible", "explanation": "runtime evidence limited"},
                 "failure_mechanism": "unknown", "request_or_dependency_path": [], "evidence": [],
                 "services_at_risk": [], "diagnostic_checks": [], "recommended_actions": [],
                 "missing_runtime_evidence": ["traces"], "confidence": "low"}
        with patch("microrca.investigation_pipeline.investigate_repository_failure", return_value=valid) as investigator:
            pipeline = InvestigationPipeline("/repo", "Payment service is slow", {}, self.graph,
                                              {"llm_provider": "ollama"}, source)
            result = pipeline.run()
        self.assertEqual(result["likely_failing_service"], "payment-service")
        self.assertEqual(result["runtime_telemetry"]["available_signals"], ["metrics", "logs"])
        kwargs = investigator.call_args.kwargs
        self.assertEqual(kwargs["runtime_evidence"]["missing_signals"], ["traces"])
        self.assertIn("payment-service", source.called[0])


if __name__ == "__main__":
    unittest.main()

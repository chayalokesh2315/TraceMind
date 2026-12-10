import unittest
import numpy as np

from microrca.dependency_graph import build_dependency_graph, downstream_impact
from microrca.causal_analysis import analyze_dependencies
from microrca.llm.context_builder import build_incident_context, serialize_context
from microrca.llm.response_validator import parse_and_validate
from microrca.recovery.recovery_planner import create_plan
from microrca.recovery.action_executor import approve_action, execute_action
from microrca.recovery.verification import verify_recovery
from microrca.llm.llm_client import generate_text, LLMError
from unittest.mock import patch


class DependencyGraphTests(unittest.TestCase):
    def test_caller_to_dependency_direction_and_impact(self):
        # frontend calls checkout; checkout calls payment
        a = np.array([[0, 1, 0], [0, 0, 1], [0, 0, 0]])
        graph = build_dependency_graph(["frontend", "checkout", "payment"], a)
        self.assertEqual(graph["direction"], "caller_to_dependency")
        self.assertEqual(downstream_impact(graph, ["payment"]), ["checkout", "frontend"])

    def test_analysis_contains_graph_and_impact(self):
        a = np.array([[0, 1], [0, 0]])
        result = analyze_dependencies(["caller", "db"], a, ["db"], ["affected", "root"], [])
        self.assertEqual(result["affected_services"], ["caller"])


class LLMContextTests(unittest.TestCase):
    def test_context_contains_graph_and_compact_telemetry(self):
        incident = {"names": ["api"], "t0": 2, "metrics": np.array([[[1.]], [[1.]], [[3.]], [[4.]]])}
        diagnosis = {"top": "api", "ranking": [], "confidence": "high", "roots": ["api"], "affected": [],
                     "roles": ["root"], "timeline": [], "available": ["metrics"],
                     "dependency_analysis": {"graph": {"nodes": [], "edges": []}}}
        ctx = build_incident_context("i-1", incident, diagnosis)
        self.assertIn("api", ctx["telemetry_summary"])
        self.assertIn("dependency_graph", ctx)
        import json
        self.assertIsInstance(json.loads(serialize_context(ctx)), dict)

    def test_context_budget_keeps_valid_json(self):
        import json
        ctx = {"incident_id": "x", "diagnosis": {"detail": "a" * 5000},
               "dependency_graph": {"nodes": []}, "repository_evidence": [], "telemetry_summary": {}, "constraints": []}
        self.assertIsInstance(json.loads(serialize_context(ctx, max_chars=100)), dict)

    def test_structured_response_validation(self):
        import json
        value = {"problem_summary": "Issue", "root_cause_assessment": {}, "evidence": [], "hypotheses": [],
                 "propagation": {}, "recovery_plan": [{"title": "Check", "service": "payment"}],
                 "prevention": [], "verification": [], "confidence": "medium"}
        parsed = parse_and_validate(json.dumps(value), ["payment"])
        self.assertTrue(parsed["approval_required"])
        self.assertEqual(parsed["recovery_plan"][0]["status"], "proposed")

    def test_provider_client_uses_configured_openai_endpoint(self):
        fake = {"choices": [{"message": {"content": "{\"ok\": true}"}}]}
        with patch("microrca.llm.llm_client._post", return_value=fake) as post:
            result = generate_text("return JSON", {"llm_provider": "openai", "llm_api_key": "test", "llm_model": "model"})
        self.assertEqual(result, "{\"ok\": true}")
        self.assertIn("/chat/completions", post.call_args.args[0])

    def test_ollama_does_not_require_api_key(self):
        fake = {"message": {"content": "{\"ok\": true}"}}
        with patch("microrca.llm.llm_client._post", return_value=fake) as post:
            result = generate_text("return JSON", {"llm_provider": "ollama", "llm_base_url": "http://localhost:11434"})
        self.assertEqual(result, "{\"ok\": true}")
        self.assertIn("/api/chat", post.call_args.args[0])

    def test_unrecognized_service_is_flagged(self):
        import json
        value = {"problem_summary": "Issue", "root_cause_assessment": {}, "evidence": [], "hypotheses": [],
                 "propagation": {}, "recovery_plan": [{"title": "Check", "service": "not-in-incident"}],
                 "prevention": [], "verification": [], "confidence": "low"}
        parsed = parse_and_validate(json.dumps(value), ["payment"])
        self.assertIsNone(parsed["recovery_plan"][0]["service"])


class RecoverySafetyTests(unittest.TestCase):
    def test_approval_is_recorded_but_execution_is_disabled(self):
        plan = create_plan({"incident_id": "i", "recovery_plan": [{"title": "Inspect", "action": "Inspect logs"}]})
        plan = approve_action(plan, "action-1", True)
        self.assertEqual(plan["actions"][0]["status"], "approved_for_manual_execution")
        with self.assertRaises(RuntimeError):
            execute_action(plan, "action-1")

    def test_verification_requires_comparable_metrics(self):
        result = verify_recovery({"latency": 100, "error_rate": 10}, {"latency": 50, "error_rate": 1})
        self.assertEqual(result["status"], "recovered")


if __name__ == "__main__":
    unittest.main()

import json
import os
import tempfile
import unittest
import threading
import urllib.request
from unittest.mock import patch

from microrca.llm.repository_investigator import build_repository_context, investigate_repository_failure
from microrca.repo_scan import scan_repo
from dashboard.server import make_state, load_repo, investigate_repo_failure, repo_summary, make_server


VALID = {
    "incident_summary": "Payment requests are likely failing while calling the ledger dependency.",
    "symptom_interpretation": "Checkout is waiting for a payment operation that is not completing.",
    "likely_failing_service": "payment-service",
    "root_cause_assessment": {"status": "possible", "explanation": "The payment client has no request deadline; runtime evidence is still needed."},
    "failure_mechanism": "A blocked outbound request could occupy workers and cause queue buildup.",
    "request_or_dependency_path": ["checkout-service", "payment-service", "ledger-service"],
    "evidence": [{"file": "services/payment/app.py", "lines": "20-24", "observation": "Outbound call has no timeout.", "relevance": "Could stall payment workers."}],
    "services_at_risk": ["checkout-service"],
    "diagnostic_checks": ["Inspect payment request latency and timeout logs."],
    "recommended_actions": [{"priority": "immediate", "action": "Inspect payment worker saturation.", "reason": "Determine whether requests are blocking.", "verification": "Compare active workers and request latency."}],
    "missing_runtime_evidence": ["Payment service logs and distributed traces."],
    "confidence": "medium",
}


class RepositoryInvestigatorTests(unittest.TestCase):
    def make_repo(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "services", "payment-service"))
        os.makedirs(os.path.join(root, "services", "checkout-service"))
        with open(os.path.join(root, "docker-compose.yml"), "w", encoding="utf-8") as f:
            f.write("services:\n  payment-service:\n    depends_on: [ledger]\n  checkout-service:\n    depends_on: [payment-service]\n")
        with open(os.path.join(root, "services", "payment-service", "app.py"), "w", encoding="utf-8") as f:
            f.write("import requests\ndef charge(url):\n    return requests.post(url, json={})\n")
        with open(os.path.join(root, "services", "checkout-service", "app.py"), "w", encoding="utf-8") as f:
            f.write("def checkout():\n    call_payment()\n")
        with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as f:
            f.write("This repository has a payment service")
        return root

    def test_context_targets_named_service_and_includes_compose(self):
        root = self.make_repo()
        scan = scan_repo(root)
        context = build_repository_context(root, "Why is payment service down and checkout timing out?", scan)
        self.assertIn("payment-service", context["service_names_matching_the_user_question"])
        self.assertTrue(any(x["path"] == "docker-compose.yml" for x in context["deployment_and_source_evidence"]))
        self.assertTrue(any("payment-service/app.py" in x["path"] for x in context["deployment_and_source_evidence"]))
        self.assertIn("Formatting/style/TODO", context["explicit_scope"])

    def test_investigator_uses_existing_llm_client_with_operational_prompt(self):
        root = self.make_repo()
        with patch("microrca.llm.repository_investigator.generate_text", return_value=json.dumps(VALID)) as call:
            result = investigate_repository_failure(root, "Payment service is down; checkout requests time out", scan_repo(root),
                                                     {"llm_provider": "ollama", "llm_model": "llama3.1"})
        self.assertEqual(result["likely_failing_service"], "payment-service")
        self.assertFalse(result["live_service_state_verified"])
        prompt, config, system = call.call_args.args
        self.assertIn("Payment service is down", prompt)
        self.assertIn("docker-compose.yml", prompt)
        self.assertIn("not general code review", system.lower())
        self.assertEqual(config["llm_provider"], "ollama")

    def test_dashboard_failure_investigation_endpoint_logic(self):
        root = self.make_repo()
        state = make_state("data/does-not-exist", allow_local=True,
                           cfg={"llm_provider": "ollama", "llm_api_key": None, "llm_model": "llama3.1"})
        load_repo(state, root)
        with patch("dashboard.server.InvestigationPipeline.run", return_value=VALID):
            result = investigate_repo_failure(state, "Payment service is down")
        self.assertEqual(result["repository"], root)
        self.assertEqual(len(state["repo"]["investigations"]), 1)

    def test_repository_investigation_http_endpoint(self):
        root = self.make_repo()
        state = make_state("data/does-not-exist", allow_local=True,
                           cfg={"llm_provider": "ollama", "llm_api_key": None, "llm_model": "llama3.1"})
        load_repo(state, root)
        server = make_server(state, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/api/repo/investigate",
                data=json.dumps({"question": "Payment service is down; checkout requests time out"}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with patch("dashboard.server.investigate_repo_failure", return_value={"incident_summary": "reviewed"}):
                with urllib.request.urlopen(request, timeout=5) as response:
                    result = json.loads(response.read().decode())
            self.assertEqual(result["investigation"]["incident_summary"], "reviewed")
        finally:
            server.shutdown()
            server.server_close()

    def test_repository_summary_prioritizes_operational_findings(self):
        root = self.make_repo()
        with open(os.path.join(root, "style.py"), "w", encoding="utf-8") as f:
            f.write("value == None\n")
        state = make_state("data/does-not-exist", allow_local=True, cfg={"llm_provider": "ollama"})
        load_repo(state, root)
        summary = repo_summary(state)
        self.assertTrue(all(set(f.get("tags", [])).intersection({"network", "error", "cpu", "memory", "resource"}) for f in state["repo"]["scan"]["findings"] if f in summary.get("top", [])))
        self.assertIn("other_findings_count", summary)


if __name__ == "__main__":
    unittest.main()

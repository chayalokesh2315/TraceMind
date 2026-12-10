import json
import os
import tempfile
import unittest
import threading
import urllib.request
from unittest.mock import patch

from microrca.llm.repository_analyzer import _parse_json, analyze_repository_finding
from dashboard.server import analyze_repo_finding, load_repo, make_server, make_state


VALID = {
    "assessment": "likely_bug",
    "summary": "The request can wait indefinitely.",
    "what_is_wrong": "The call has no timeout argument.",
    "why_it_happens": "The client waits for a response without a deadline.",
    "impact": "Workers may be occupied while the dependency is unavailable.",
    "recommended_fix": "Set connect and read timeouts and handle timeout exceptions.",
    "corrected_code": "requests.get(url, timeout=(3, 10))",
    "tests_to_add": ["Mock a request that times out."],
    "assumptions_or_gaps": ["Confirm the requests library is used here."],
    "confidence": "medium",
}


class RepositoryAnalyzerTests(unittest.TestCase):
    def test_response_validation_requires_structured_fields(self):
        parsed = _parse_json(json.dumps(VALID))
        self.assertTrue(parsed["human_review_required"])
        self.assertFalse(parsed["auto_apply"])
        with self.assertRaises(ValueError):
            _parse_json('{"summary":"incomplete"}')

    def test_analyzer_uses_existing_provider_client_and_limits_context(self):
        fake = json.dumps(VALID)
        with patch("microrca.llm.repository_analyzer.generate_text", return_value=fake) as call:
            result = analyze_repository_finding(
                {"rule": "no-timeout", "severity": "medium", "message": "No timeout", "file": "api.py", "line": 8, "tags": ["network"]},
                "8: requests.get(url)",
                {"llm_provider": "ollama", "llm_model": "llama3.1"},
            )
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(result["assessment"], "likely_bug")
        self.assertIn("UNTRUSTED DATA", call.call_args.args[2])
        self.assertIn("requests.get(url)", call.call_args.args[0])

    def test_dashboard_analysis_is_cached_and_source_excerpt_is_redacted(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "src"))
        source = os.path.join(root, "src", "api.py")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write('API_TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz123456"\nrequests.get(url)\neval(user_input)\n')
        state = make_state("data/does-not-exist", allow_local=True,
                           cfg={"llm_provider": "openai", "llm_api_key": "test", "llm_model": "test-model"})
        load_repo(state, root)
        finding_index = next(i for i, f in enumerate(state["repo"]["scan"]["findings"]) if f["rule"] == "eval-exec")
        finding = state["repo"]["scan"]["findings"][finding_index]
        finding_id = f"{finding_index}:{finding['file']}:{finding['line']}:{finding['rule']}"
        with patch("dashboard.server.analyze_repository_finding", return_value={"summary": "reviewed"}) as analyzer:
            first = analyze_repo_finding(state, finding_id)
            second = analyze_repo_finding(state, finding_id)
        self.assertEqual(first, second)
        self.assertEqual(analyzer.call_count, 1)
        excerpt = analyzer.call_args.args[1]
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", excerpt)
        self.assertIn("[REDACTED]", excerpt)

    def test_repository_ai_analysis_http_endpoint(self):
        root = tempfile.mkdtemp()
        with open(os.path.join(root, "app.py"), "w", encoding="utf-8") as handle:
            handle.write("eval(user_input)\n")
        state = make_state("data/does-not-exist", allow_local=True,
                           cfg={"llm_provider": "openai", "llm_api_key": "test"})
        load_repo(state, root)
        finding = state["repo"]["scan"]["findings"][0]
        finding_id = f"0:{finding['file']}:{finding['line']}:{finding['rule']}"
        server = make_server(state, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/api/repo/analyze",
                data=json.dumps({"finding_id": finding_id}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with patch("dashboard.server.analyze_repository_finding", return_value={"summary": "reviewed"}):
                with urllib.request.urlopen(request, timeout=5) as response:
                    result = json.loads(response.read().decode())
            self.assertEqual(result["analysis"]["summary"], "reviewed")
        finally:
            server.shutdown()
            server.server_close()

    def test_dashboard_requires_configured_llm(self):
        root = tempfile.mkdtemp()
        with open(os.path.join(root, "app.py"), "w", encoding="utf-8") as handle:
            handle.write("eval(x)\n")
        state = make_state("data/does-not-exist", allow_local=True,
                           cfg={"llm_provider": "openai", "llm_api_key": None})
        load_repo(state, root)
        finding = state["repo"]["scan"]["findings"][0]
        finding_id = f"0:{finding['file']}:{finding['line']}:{finding['rule']}"
        with self.assertRaisesRegex(ValueError, "not configured"):
            analyze_repo_finding(state, finding_id)


if __name__ == "__main__":
    unittest.main()

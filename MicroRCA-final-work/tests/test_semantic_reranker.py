import unittest
from unittest.mock import patch
import numpy as np
from microrca.simulator import make_dataset
from microrca.rank import HeuristicRanker
from microrca.semantic_reranker import rerank_candidates, llm_semantic_rerank


class SemanticRerankerTests(unittest.TestCase):
    def test_reranker_returns_components_and_preserves_service_identity(self):
        inc = make_dataset(8, 1, 44, seed=23)[0]
        inc["names"] = [f"service-{i}" for i in range(len(inc["A"]))]
        names = inc["names"]
        model = HeuristicRanker()
        scores, _ = model.score(inc)
        order = np.argsort(-scores)
        base = [{"service": names[i], "score": float(scores[i])} for i in order]
        result = rerank_candidates(inc, base, scores)
        self.assertEqual(set(x["service"] for x in result["ranking"]), set(names))
        self.assertEqual(result["method"], "hybrid_evidence")
        self.assertIn("semantic_fit", result["ranking"][0]["components"])
        self.assertIn("temporal_precedence", result["ranking"][0]["components"])
        self.assertIn("causal_fit", result["ranking"][0]["components"])

    def test_missing_signals_do_not_break_reranker(self):
        inc = make_dataset(7, 1, 45, seed=24)[0]
        inc["missing"] = ["logs", "traces", "api"]
        inc["names"] = [f"service-{i}" for i in range(len(inc["A"]))]
        names = inc["names"]
        model = HeuristicRanker()
        scores, _ = model.score(inc)
        order = np.argsort(-scores)
        result = rerank_candidates(inc, [{"service": names[i], "score": float(scores[i])} for i in order], scores)
        self.assertTrue(result["ranking"])
        self.assertTrue(all(np.isfinite(x["score"]) for x in result["ranking"]))

    def test_query_is_carried_into_semantic_reranker(self):
        inc = make_dataset(6, 1, 46, seed=25)[0]
        inc["query"] = "checkout requests are timing out when calling payment"
        inc["names"] = [f"service-{i}" for i in range(len(inc["A"]))]
        names = inc["names"]
        scores, _ = HeuristicRanker().score(inc)
        order = np.argsort(-scores)
        result = rerank_candidates(inc, [{"service": names[i], "score": float(scores[i])} for i in order], scores)
        self.assertIn("checkout", result["query"])
        self.assertIn("payment", result["query"])


    def test_llm_semantic_scores_are_blended_and_unknown_services_rejected(self):
        inc = make_dataset(5, 1, 47, seed=26)[0]
        inc["names"] = [f"service-{i}" for i in range(len(inc["A"]))]
        names = inc["names"]
        scores, _ = HeuristicRanker().score(inc)
        order = np.argsort(-scores)
        initial = rerank_candidates(inc, [{"service": names[i], "score": float(scores[i])} for i in order], scores)
        payload = {"ranking": [{"service": initial["ranking"][0]["service"], "semantic_score": 0.99,
                                "reason": "Its supplied evidence best matches the incident."},
                               {"service": "not-a-real-service", "semantic_score": 1.0, "reason": "invalid"}]}
        with patch("microrca.llm.llm_client.generate_text", return_value=__import__("json").dumps(payload)):
            result = llm_semantic_rerank(inc, initial, {"llm_provider": "ollama"})
        self.assertEqual(result["method"], "hybrid_evidence+llm_semantic")
        self.assertEqual(result["ranking"][0]["semantic_score"], 0.99)
        self.assertNotIn("not-a-real-service", [x["service"] for x in result["ranking"]])


if __name__ == "__main__":
    unittest.main()

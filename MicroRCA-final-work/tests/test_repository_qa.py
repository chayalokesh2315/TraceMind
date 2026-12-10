import json
import os
import tempfile
import unittest
from unittest.mock import patch

from microrca.llm.repository_qa import answer_repository_question
from microrca.repo_scan import scan_repo
from dashboard.server import make_state, load_repo, ask_repo_question


class RepositoryQuestionTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "services", "orders"))
        with open(os.path.join(self.root, "docker-compose.yml"), "w", encoding="utf-8") as f:
            f.write("services:\n  orders:\n    depends_on: [payment, postgres]\n  payment:\n    image: payment\n  postgres:\n    image: postgres\n")
        with open(os.path.join(self.root, "services", "orders", "app.py"), "w", encoding="utf-8") as f:
            f.write("def place_order(db, payment):\n    payment.charge()\n    db.save_order()\n")
        self.scan = scan_repo(self.root)
        self.config = {"llm_provider": "ollama", "llm_model": "llama3.1"}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_question_is_sent_to_llm_and_evidence_is_limited_to_context_files(self):
        raw = json.dumps({
            "answer": "The orders service calls payment and persists the order through its database dependency.",
            "key_points": ["Payment is called before saving the order."],
            "evidence": [
                {"file": "services/orders/app.py", "lines": "1-3", "observation": "Calls payment.charge then db.save_order."},
                {"file": "made-up.py", "lines": "1", "observation": "not real"}
            ],
            "limitations": ["Runtime traces are not available."],
            "follow_up_questions": ["Where is the payment client configured?"]
        })
        with patch("microrca.llm.repository_qa.generate_text", return_value=raw) as call:
            result = answer_repository_question(self.root, "How does orders call payment and database?", self.scan, self.config)
        self.assertIn("How does orders call payment", call.call_args.args[0])
        self.assertEqual(len(result["evidence"]), 1)
        self.assertEqual(result["evidence"][0]["file"], "services/orders/app.py")

    def test_two_questions_on_same_repo_get_two_fresh_query_specific_answers(self):
        first = {"question": "What does orders depend on?", "answer": "Orders depends on payment.", "files_reviewed": [], "key_points": [], "evidence": [], "limitations": [], "follow_up_questions": []}
        second = {"question": "How is an order saved?", "answer": "The order handler calls save_order after charging payment.", "files_reviewed": [], "key_points": [], "evidence": [], "limitations": [], "follow_up_questions": []}
        state = make_state("data/does-not-exist", allow_local=True, cfg=self.config)
        load_repo(state, self.root)
        with patch("dashboard.server.answer_repository_question", side_effect=[first, second]) as ask:
            a = ask_repo_question(state, "What does orders depend on?")
            b = ask_repo_question(state, "How is an order saved?")
        self.assertEqual(a["answer"], "Orders depends on payment.")
        self.assertEqual(b["answer"], "The order handler calls save_order after charging payment.")
        self.assertEqual(ask.call_count, 2)
        self.assertEqual([x["question"] for x in state["repo"]["questions"]], ["What does orders depend on?", "How is an order saved?"])

    def test_rejects_empty_or_overlong_question(self):
        with self.assertRaises(ValueError):
            answer_repository_question(self.root, "  ", self.scan, self.config)
        with self.assertRaises(ValueError):
            answer_repository_question(self.root, "x" * 1201, self.scan, self.config)


if __name__ == "__main__":
    unittest.main()

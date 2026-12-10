import os, shutil, subprocess, threading, unittest

from dashboard.server import make_server, make_state
from microrca.auth import Auth

HERE = os.path.join(os.path.dirname(__file__), "ui")


def node_with_jsdom():
    node = shutil.which("node")
    if not node:
        return None
    ok = subprocess.run([node, "-e", "require('jsdom')"], capture_output=True, cwd=HERE,
                        env=dict(os.environ, NODE_PATH=os.environ.get("NODE_PATH", ""))).returncode == 0
    return node if ok else None


class StaticSafety(unittest.TestCase):
    """The page is served under a strict Content-Security-Policy: no inline scripts, handlers or styles."""

    def test_repository_findings_are_rendered_as_dom_nodes(self):
        views = os.path.join(os.path.dirname(__file__), "..", "dashboard", "static", "views.js")
        with open(views, encoding="utf-8") as fh:
            src = fh.read()
        # Passing an Array directly to Element.replaceChildren stringifies its elements
        # as "[object HTMLDivElement]". Findings must be children of a wrapper element.
        self.assertIn('h("div", { class: "repo-findings" }, data.top.map', src)
        self.assertIn('/api/repo/analyze', src)
        self.assertIn('Analyze actual code with AI', src)
        self.assertIn('out.replaceChildren(summary', src)

    def test_no_inline_script_style_or_innerhtml(self):
        static = os.path.join(os.path.dirname(__file__), "..", "dashboard", "static")
        for name in os.listdir(static):
            with open(os.path.join(static, name), encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("innerHTML", src, name)
            self.assertNotIn("eval(", src, name)
            if name.endswith(".html"):
                import re
                self.assertFalse(re.search(r"<script(?![^>]*\bsrc=)", src), name + ": inline script")
                self.assertNotIn("<style", src, name)
                self.assertFalse(re.search(r"\son[a-z]+=", src), name + ": inline handler")
            if name.endswith(".js"):
                self.assertNotIn('"style"', src, name)


@unittest.skipUnless(node_with_jsdom(), "node + jsdom not available (cd tests/ui && npm install)")
class BrowserSmoke(unittest.TestCase):
    def test_pages_in_jsdom(self):
        open_state = make_state("data/incidents", cfg={})
        auth_state = make_state("data/incidents", auth=Auth("secret"), cfg={})
        servers = [make_server(s, "127.0.0.1", 0) for s in (open_state, auth_state)]
        for s in servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()
        urls = [f"http://127.0.0.1:{s.server_address[1]}" for s in servers]
        try:
            r = subprocess.run([node_with_jsdom(), "smoke.js", *urls], cwd=HERE, capture_output=True, text=True, timeout=180)
        finally:
            for s in servers:
                s.shutdown()
                s.server_close()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("UI OK", r.stdout)


if __name__ == "__main__":
    unittest.main()

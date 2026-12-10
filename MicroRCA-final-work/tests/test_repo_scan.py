import json, os, pathlib, re, shutil, subprocess, tempfile, unittest
from unittest import mock
from microrca.repo_scan import GITHUB_RE, explain_finding, fetch_repo, findings_for, map_services, scan_repo

BAD = '''
import requests, subprocess, yaml
cache = []
def handler(x, items=[]):
    try:
        r = requests.get("http://svc/api")
    except:
        pass
    cache.append(x)
    subprocess.run("ls " + x, shell=True)
    yaml.load(x)
    cur.execute(f"select * from t where id={x}")
    while True:
        pass
password = "hunter2hunter2"
'''


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def make_repo():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "checkoutservice"))
    os.makedirs(os.path.join(d, "node_modules", "x"))
    write(os.path.join(d, "checkoutservice", "main.py"), BAD)
    write(os.path.join(d, "node_modules", "x", "skip.py"), BAD)
    write(os.path.join(d, "app.js"), "try { f() } catch (e) {}\neval(x)\n")
    write(os.path.join(d, "bad_syntax.py"), "def f(:\n")
    return d


class RepoScan(unittest.TestCase):
    def test_rules_fire_and_vendor_dirs_are_skipped(self):
        res = scan_repo(make_repo())
        rules = {f["rule"] for f in res["findings"]}
        for r in ["mutable-default", "bare-except", "no-timeout", "unbounded-growth", "shell-true", "yaml-unsafe-load",
                  "sql-injection", "busy-wait", "hardcoded-secret", "empty-catch", "eval-exec", "syntax-error"]:
            self.assertIn(r, rules)
        self.assertFalse(any("node_modules" in f["file"] for f in res["findings"]))

    def test_findings_include_actionable_explanation(self):
        res = scan_repo(make_repo())
        finding = next(f for f in res["findings"] if f["rule"] == "no-timeout")
        explained = explain_finding(finding)
        self.assertIn("explanation", explained)
        for key in ("title", "what", "why", "fix", "example", "confidence_note"):
            self.assertTrue(explained["explanation"][key], key)
        fallback = explain_finding({"rule": "unknown-rule", "message": "Unknown pattern"})
        self.assertIn("Review the surrounding function", fallback["explanation"]["why"])

    def test_service_mapping_and_fault_relevance(self):
        d = make_repo()
        res = scan_repo(d)
        m = map_services(d, ["checkout", "payment"])
        self.assertEqual(m["checkout"], "checkoutservice")
        self.assertIsNone(m["payment"])
        top = findings_for(res["findings"], m["checkout"], "network", k=3)
        self.assertEqual(top[0]["rule"] in {"no-timeout", "shell-true", "sql-injection", "hardcoded-secret"}, True)
        self.assertTrue(any(f["rule"] == "no-timeout" and f["relevant"] for f in top))

    def test_servicemap_override(self):
        d = make_repo()
        write(os.path.join(d, "servicemap.json"), json.dumps({"payment": "app.js"}))
        self.assertEqual(map_services(d, ["payment"])["payment"], "app.js")

    def test_url_validation(self):
        self.assertTrue(GITHUB_RE.match("https://github.com/owner/repo"))
        self.assertTrue(GITHUB_RE.match("https://github.com/owner/repo.git"))
        for bad in ["http://github.com/o/r", "https://evil.com/o/r", "https://github.com/o/r; rm -rf /", "git@github.com:o/r.git"]:
            with self.assertRaises(ValueError):
                fetch_repo(bad)

    def test_precision_fixed_key_and_inline_suppression(self):
        d = tempfile.mkdtemp()
        write(os.path.join(d, "a.py"), 
            "state = {}\ncache = []\ndef f(x):\n    state['k'] = x\n    cache.append(x)  # microrca: ignore\n"
            "    g = open('f')  # microrca: ignore\n")
        rules = {f["rule"] for f in scan_repo(d)["findings"]}
        self.assertNotIn("unbounded-growth", rules)
        self.assertNotIn("open-without-with", rules)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_clone_path_with_local_git_repo(self):
        work, base = tempfile.mkdtemp(), tempfile.mkdtemp()
        git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(git + ["init", "-q", work], check=True)
        write(os.path.join(work, "app.py"), "eval(x)\n")
        subprocess.run(git + ["-C", work, "add", "."], check=True)
        subprocess.run(git + ["-C", work, "commit", "-qm", "x"], check=True)
        bare = os.path.join(base, "owner", "repo.git")
        os.makedirs(os.path.dirname(bare))
        subprocess.run(["git", "clone", "-q", "--bare", work, bare], check=True)
        with mock.patch("microrca.repo_scan.GITHUB_RE", re.compile(r"^file://.+")):  # exercises the real git clone path
            dest = fetch_repo(pathlib.Path(bare).as_uri(), dest_root=os.path.join(base, "ws"))
            self.assertTrue(os.path.exists(os.path.join(dest, "app.py")))
            self.assertIn("eval-exec", {f["rule"] for f in scan_repo(dest)["findings"]})
            # Re-scanning the same URL reuses and refreshes the existing clone.
            repeated = fetch_repo(pathlib.Path(bare).as_uri(), dest_root=os.path.join(base, "ws"))
            self.assertEqual(os.path.abspath(dest), os.path.abspath(repeated))
            with self.assertRaises(RuntimeError):
                fetch_repo(pathlib.Path(base, "owner", "missing.git").as_uri(), dest_root=os.path.join(base, "ws"))

    def test_local_path_blocked_unless_allowed(self):
        with self.assertRaises(ValueError):
            fetch_repo(tempfile.mkdtemp())
        self.assertTrue(os.path.isdir(fetch_repo(tempfile.mkdtemp(), allow_local=True)))


if __name__ == "__main__":
    unittest.main()

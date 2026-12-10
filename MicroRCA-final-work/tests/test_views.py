import json, os, tempfile, threading, unittest, urllib.error, urllib.request

import numpy as np

from dashboard import views
from dashboard.server import make_server, make_state
from microrca.auth import Auth
from microrca.simulator import make_dataset
from microrca.symptoms import errors_observed, headline, symptoms
from testbed.collect import build_incident
from testbed.topology import NAMES


def get(base, path, headers=None):
    req = urllib.request.Request(base + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


class SymptomText(unittest.TestCase):
    def test_headline_matches_the_fault_type(self):
        by = {}
        for inc in make_dataset(12, 6, 20, seed=21, intensity=1.2):
            if len(inc["roots"]) == 1 and inc["A"][:, inc["root"]].any():
                by.setdefault(inc["fault"], inc)
        self.assertIn("returning errors", headline("svc", symptoms(by["error"], by["error"]["root"])))
        self.assertIn("fallback", headline("svc", symptoms(by["memory"], by["memory"]["root"])))
        self.assertTrue(any(w in headline("svc", symptoms(by["cpu"], by["cpu"]["root"])) for w in ("CPU", "slowly")))

    def test_symptoms_report_before_and_after(self):
        inc = [i for i in make_dataset(12, 4, 10, seed=22) if i["fault"] == "cpu"][0]
        s = symptoms(inc, inc["root"])
        self.assertTrue(s)
        self.assertGreater(s[0]["after"], s[0]["before"])
        self.assertIn("higher", " ".join(x["change"] for x in s))

    def test_errors_observed_prefers_recorded_samples_then_falls_back_to_votes(self):
        inc = [i for i in make_dataset(12, 4, 20, seed=23) if i["fault"] == "error" and i["A"][:, i["root"]].any()][0]
        names = [f"s{i}" for i in range(12)]
        fallback = errors_observed(inc, names)
        self.assertEqual(fallback[0]["origin"], names[inc["root"]])
        inc["errors"] = [{"origin": "a", "error": "boom", "path": ["a", "b"], "count": 7}]
        self.assertEqual(errors_observed(inc, names)[0]["count"], 7)

    def test_collector_aggregates_error_paths_by_origin_and_message(self):
        tele = {n: {"name": n, "bucket": 0.5, "buckets": {}} for n in NAMES}
        for k in range(10):  # catalogdb fails; catalog and frontend each record the same failed requests one hop apart
            tele["catalog"]["buckets"][str(k)] = {"n": 2, "lat": 4.0, "err": 2, "elog": 2, "wlog": 0, "cpu": 1.0, "client": {},
                                                  "origins": {"catalogdb": 2}, "errs": {"catalogdb>catalog|injected failure": 2}}
            tele["frontend"]["buckets"][str(k)] = {"n": 2, "lat": 9.0, "err": 2, "elog": 2, "wlog": 0, "cpu": 1.0, "client": {},
                                                   "origins": {"catalogdb": 2}, "errs": {"catalogdb>catalog>frontend|injected failure": 2}}
        inc = build_incident(tele, 0.0, 5.0, 2.5, "catalogdb", "error")
        e = inc["errors"][0]
        self.assertEqual((e["origin"], e["error"], e["count"]), ("catalogdb", "injected failure", 20))
        self.assertEqual(e["path"], ["catalogdb", "catalog", "frontend"])


class Advice(unittest.TestCase):
    def test_recommendations_follow_the_symptoms_and_are_labelled_as_suggestions(self):
        from microrca.advice import recommendations
        by = {}
        for inc in make_dataset(12, 6, 20, seed=31, intensity=1.2):
            if len(inc["roots"]) == 1 and inc["A"][:, inc["root"]].any():
                by.setdefault(inc["fault"], inc)
        err = recommendations("svc", symptoms(by["error"], by["error"]["root"]), ["a"])
        self.assertTrue(any("error log" in r["step"] for r in err))
        self.assertTrue(any("Do not restart" in r["step"] for r in err))
        mem = recommendations("svc", symptoms(by["memory"], by["memory"]["root"]), [])
        self.assertTrue(any("memory" in r["step"].lower() for r in mem))
        self.assertTrue(all(r["step"] and r["why"] for r in err + mem))

    def test_headline_is_short_and_impact_is_separate(self):
        inc = [i for i in make_dataset(12, 6, 20, seed=32, intensity=1.2) if i["fault"] == "error" and i["A"][:, i["root"]].any()][0]
        h = headline("svc", symptoms(inc, inc["root"]))
        self.assertLess(len(h), 120)
        self.assertNotIn("affected", h)
        from microrca.symptoms import impact
        self.assertEqual(impact([]), "")
        self.assertIn("2 services that depend on it are affected", impact(["a", "b"]))


class StateAndEndpoints(unittest.TestCase):
    def test_status_and_feedback_validation_and_persistence(self):
        db = os.path.join(tempfile.mkdtemp(), "h.db")
        s1 = make_state("data/incidents", cfg={}, history=db)
        views.set_status(s1, "live-000", "acknowledged", "looking")
        views.set_feedback(s1, "live-000", "incorrect", s1["incidents"]["live-000"]["names"][0])
        for bad in (lambda: views.set_status(s1, "live-000", "bogus"), lambda: views.set_feedback(s1, "live-000", "maybe"),
                    lambda: views.set_feedback(s1, "live-000", "incorrect", "not-a-service"), lambda: views.set_status(s1, "nope", "open")):
            with self.assertRaises((ValueError, KeyError)):
                bad()
        s1["store"].close()
        s2 = make_state("data/incidents", cfg={}, history=db)
        self.assertEqual(views.meta(s2, "live-000")["status"], "acknowledged")
        self.assertEqual(views.meta(s2, "live-000")["feedback"]["verdict"], "incorrect")
        self.assertEqual(views.overview(s2)["accuracy"]["rated"], 1)
        s2["store"].close()

    def test_attention_shows_monitor_failure_and_dedupes_repeats(self):
        class Dead:
            kind = "testbed"
            baseline_s, recent_s, settle_s, lookback_s, poll_s = 40, 6, 8, 30, 3

            def fetch(self, recent_s=None):
                raise ConnectionRefusedError("connection refused on port 18080")
        st = make_state("data/incidents", cfg={}, source=Dead())
        from dashboard.server import start_monitor, stop_monitor
        start_monitor(st, interval=0.05)
        import time
        for _ in range(60):
            if st["log"]:
                break
            time.sleep(0.05)
        time.sleep(0.3)
        stop_monitor(st)
        items = views.attention(st)
        self.assertTrue(any(i["level"] == "error" and "connection refused" in i["detail"] for i in items))
        self.assertEqual(len([e for e in st["log"] if "connection refused" in e["message"]]), 1)  # repeats are merged, not repeated

    def test_settings_checks_cover_every_integration(self):
        st = make_state("data/incidents", cfg={"github_token": "t", "github_repo": "o/r", "anthropic_key": "k", "webhook_token": "w"})
        keys = {c["key"]: c for c in views.settings_checks(st)}
        self.assertEqual(set(keys), {"source", "monitor", "login", "history", "webhook", "alerts", "issues", "ai", "repo"})
        self.assertEqual(keys["issues"]["state"], "ok")
        self.assertEqual(keys["alerts"]["state"], "off")
        self.assertTrue(keys["alerts"]["fix"])

    def test_http_static_safety_and_public_endpoints(self):
        st = make_state("data/incidents", auth=Auth("secret"), cfg={})
        srv = make_server(st, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            code, body, h = get(base, "/static/app.css")
            self.assertEqual(code, 200)
            self.assertIn("default-src 'self'", h["Content-Security-Policy"])
            self.assertEqual(h["X-Frame-Options"], "DENY")
            self.assertEqual(get(base, "/static/../server.py")[0], 404)
            self.assertEqual(get(base, "/static/..%2fserver.py")[0], 404)
            self.assertEqual(get(base, "/static/nope.js")[0], 404)
            self.assertEqual(json.loads(get(base, "/api/health")[1]), {"ok": True})
            self.assertEqual(json.loads(get(base, "/api/auth-status")[1]), {"auth": True, "signed_in": False, "registration_available": True})
            self.assertEqual(get(base, "/api/overview")[0], 401)
            self.assertEqual(get(base, "/api/series?id=live-000&service=x")[0], 401)
            self.assertEqual(get(base, "/")[0] in (200, 302), True)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_registration_and_signin_http_flow(self):
        with tempfile.TemporaryDirectory() as d:
            auth = Auth("bootstrap", account_db=os.path.join(d, "users.db"))
            st = make_state("data/incidents", auth=auth, cfg={})
            srv = make_server(st, "127.0.0.1", 0)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            def post(path, body):
                req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read()), r.headers
                except urllib.error.HTTPError as e: return e.code, json.loads(e.read()), e.headers
            try:
                status = json.loads(get(base, "/api/auth-status")[1])
                self.assertTrue(status["registration_available"])
                code, body, headers = post("/api/register", {"display_name":"Owner User", "email":"owner@example.com", "password":"a-very-strong-password"})
                self.assertEqual(code, 201, body)
                cookie = headers.get("Set-Cookie").split(";", 1)[0]
                self.assertEqual(get(base, "/api/overview", {"Cookie": cookie})[0], 200)
                self.assertFalse(json.loads(get(base, "/api/auth-status")[1])["registration_available"])
                code, body, _ = post("/api/register", {"display_name":"Other User", "email":"other@example.com", "password":"another-strong-password"})
                self.assertEqual(code, 409)
                code, body, headers = post("/api/login", {"email":"owner@example.com", "password":"a-very-strong-password"})
                self.assertEqual(code, 200, body)
                self.assertIn("session=", headers.get("Set-Cookie"))
                self.assertEqual(post("/api/login", {"email":"owner@example.com", "password":"wrong-password"})[0], 401)
            finally:
                srv.shutdown(); srv.server_close()

    def test_series_and_recorded_list_are_cheap_and_correct(self):
        st = make_state("data/incidents", cfg={})
        inc = st["incidents"]["live-000"]
        top = inc["names"][inc["root"]]
        out = views.series(st, "live-000", top)
        self.assertTrue(any(c["unusual"] for c in out["channels"]))
        self.assertTrue(all(len(c["values"]) <= 130 for c in out["channels"]))
        with self.assertRaises(KeyError):
            views.series(st, "live-000", "nope")
        rec = views.incident_list(st, "recorded")
        self.assertTrue(all(r["top"] is None for r in rec))  # no scoring for the recorded list


if __name__ == "__main__":
    unittest.main()

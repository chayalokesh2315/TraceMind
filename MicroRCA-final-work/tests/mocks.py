"""Tiny local HTTP servers standing in for GitHub, Slack, Anthropic and Prometheus."""
import json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np


class Recorder:
    def __init__(self, reply=None, get=None):
        self.calls, self.reply, self.get = [], reply or {}, get
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _go(self, body=None):
                if self.command == "GET" and outer.get:
                    data = outer.get(self.path)
                else:
                    outer.calls.append({"path": self.path, "headers": dict(self.headers), "body": body})
                    data = outer.reply
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                self._go(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}"))

            def do_GET(self):
                self._go()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def prometheus_reply(services, fault_service, baseline_s, recent_s, step):
    """query_range handler: all services flat + noise, except the faulty one's CPU and latency jump in the recent window."""
    rng = np.random.default_rng(0)

    def handler(path):
        q = parse_qs(urlparse(path).query)
        query, start = q["query"][0], float(q["start"][0])
        svc = next(s for s in services if f'"{s}.*"' in query or f'"{s}"' in query)
        n = int((baseline_s + recent_s) // step)
        base = {"container_cpu": 2.0, "histogram_quantile": 0.2, "http_requests_total": 0.01}
        key = next(k for k in base if k in query)
        vals = []
        for k in range(n):
            v = base[key] * (1 + 0.03 * rng.standard_normal())
            if svc == fault_service and k >= int(baseline_s // step) and key != "http_requests_total":  # CPU-type fault
                v *= 5
            vals.append([start + k * step, str(v)])
        return {"status": "success", "data": {"resultType": "matrix", "result": [{"metric": {}, "values": vals}]}}
    return handler

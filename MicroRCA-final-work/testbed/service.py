"""One microservice process (stdlib only). Config via env: SERVICE_NAME, PORT, DOWNSTREAMS (name=port,...), BUCKET.

Endpoints: GET /work (does work + calls downstreams), GET /telemetry, POST /fault, POST /reset.
Faults (injected at runtime): cpu, network, error, memory.

API bodies (what the API analysis reads): a success body is {"service", "ok": true, "items", "data": <padding>} and a
memory-pressure fallback is smaller and marked "degraded": true. An error body is {"service", "ok": false, "error",
"origin", "chain"}: "origin" is the service where the failure started and "chain" the services it passed through, like
error wrapping in real code. Only metadata is recorded (status, response size, degraded flag, error origin); bodies are not stored.
"""
import json, os, random, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAME = os.environ["SERVICE_NAME"]
PORT = int(os.environ["PORT"])
DOWN = [d.split("=") for d in os.environ.get("DOWNSTREAMS", "").split(",") if d]
BUCKET = float(os.environ.get("BUCKET", "0.5"))
BASE_MS = float(os.environ.get("BASE_WORK_MS", "1.5"))
LOG_DIR = os.environ.get("LOG_DIR", "logs")
lock = threading.Lock()
buckets, leak = {}, []
fault = {"type": None, "intensity": 0.0}
os.makedirs(LOG_DIR, exist_ok=True)
logfile = open(os.path.join(LOG_DIR, f"{NAME}.log"), "a", buffering=1)


KEEP = int(900 / BUCKET)  # keep 15 minutes of history so a long-running service does not grow without bound


def bucket():
    i = int(time.time() / BUCKET)
    if i not in buckets:
        for old in [k for k in buckets if k < i - KEEP]:
            del buckets[old]
    return buckets.setdefault(i, {"n": 0, "lat": 0.0, "err": 0, "elog": 0, "wlog": 0, "cpu": 0.0, "client": {}, "origins": {}, "errs": {}})


def log(level, msg):
    logfile.write(json.dumps({"t": time.time(), "svc": NAME, "level": level, "msg": msg}) + "\n")


def burn(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        pass


def _parse(raw):
    try:
        info = json.loads(raw)
        return info if isinstance(info, dict) else None
    except ValueError:
        return None


def call(name, port):
    """Call a downstream service. Returns (ok, parsed body or None)."""
    t = time.perf_counter()
    ok, info, nbytes = True, None, 0
    try:
        raw = urllib.request.urlopen(f"http://127.0.0.1:{port}/work", timeout=5).read()
        nbytes, info = len(raw), _parse(raw)
    except urllib.error.HTTPError as e:
        ok = False
        raw = e.read()
        nbytes, info = len(raw), _parse(raw)
    except Exception:  # connection refused, timeout, ...
        ok = False
    ms = (time.perf_counter() - t) * 1000
    with lock:
        b = bucket()
        c = b["client"].setdefault(name, [0, 0.0, 0, 0, 0])  # calls, latency sum, errors, response bytes, degraded responses
        c[0] += 1
        c[1] += ms
        c[2] += 0 if ok else 1
        c[3] += nbytes
        c[4] += int(bool(info and info.get("degraded")))
        if not ok:  # who does the error body say the failure started in, and what did it say?
            origin = str((info or {}).get("origin") or name)
            b["origins"][origin] = b["origins"].get(origin, 0) + 1
            chain = list((info or {}).get("chain") or [name]) + [NAME]
            key = ">".join(chain) + "|" + str((info or {}).get("error") or "unreachable").split(": ")[-1]
            b["errs"][key] = b["errs"].get(key, 0) + 1
    return ok, info


PAYLOAD = 200 + (sum(map(ord, NAME)) % 7) * 60  # a stable, service-specific response size


def work():
    t0 = time.perf_counter()
    f = dict(fault)
    if f["type"] == "cpu":
        burn(f["intensity"])
    if f["type"] == "memory":
        leak.append(bytearray(int(f["intensity"]) * 1024))
        burn(f["intensity"] / 100.0)
    burn(BASE_MS * random.uniform(0.7, 1.3))
    err, origin, chain, msg = False, None, [], ""
    if f["type"] == "error" and random.random() < f["intensity"]:
        err, origin, chain, msg = True, NAME, [NAME], "injected failure"
        log("ERROR", "injected failure")
    for name, port in DOWN:
        ok, info = call(name, int(port))
        if not ok:
            log("ERROR", f"downstream {name} failed")
            if not err:  # keep the first failure as the one we report
                origin = str((info or {}).get("origin") or name)
                chain = list((info or {}).get("chain") or [name]) + [NAME]
                msg = f"downstream {name} failed: {(info or {}).get('error') or 'unreachable'}"
            err = True
    ms = (time.perf_counter() - t0) * 1000
    degraded = f["type"] == "memory" and len(leak) > 5
    warn = degraded or ms > 40
    if warn:
        log("WARN", "slow request or heap pressure")
    with lock:
        b = bucket()
        b["n"] += 1
        b["lat"] += ms
        b["err"] += int(err)
        b["elog"] += int(err)
        b["wlog"] += int(warn)
    if f["type"] == "network":
        time.sleep(f["intensity"] / 1000.0)  # delay after server timing: only callers see it
    if err:
        return 500, {"service": NAME, "ok": False, "error": msg, "origin": origin, "chain": chain}
    size = int(PAYLOAD * random.uniform(0.8, 1.2) * (0.25 if degraded else 1.0))  # memory pressure -> smaller fallback body
    body = {"service": NAME, "ok": True, "items": random.randint(5, 15), "data": "x" * size}
    if degraded:
        body["degraded"] = True
    return 200, body


def sampler():
    last = time.process_time()
    while True:
        time.sleep(BUCKET)
        now = time.process_time()
        with lock:
            bucket()["cpu"] += (now - last) * 1000
        last = now


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b"{}"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/work"):
            code, body = work()
            self._send(code, json.dumps(body).encode())
        elif self.path.startswith("/telemetry"):
            since = int(self.path.split("since=")[1]) if "since=" in self.path else None  # only buckets with index >= since
            with lock:
                part = {k: v for k, v in buckets.items() if since is None or k >= since}
                self._send(200, json.dumps({"name": NAME, "bucket": BUCKET, "buckets": part}).encode())
        else:
            self._send(200)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/fault":
            fault.update(type=body.get("type"), intensity=float(body.get("intensity", 0)))
            if not body.get("type"):
                leak.clear()
        elif self.path == "/reset":
            with lock:
                buckets.clear()
            fault.update(type=None, intensity=0.0)
            leak.clear()
        self._send(200)


if __name__ == "__main__":
    threading.Thread(target=sampler, daemon=True).start()
    ThreadingHTTPServer.request_queue_size = 256
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()

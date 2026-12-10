import json, os, subprocess, sys, threading, time, urllib.request
from .topology import ENTRY, TOPOLOGY, NAMES, PORTS


def _http(port, path, data=None, timeout=5):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if data is None else json.dumps(data).encode(),
                                 method="GET" if data is None else "POST")
    return urllib.request.urlopen(req, timeout=timeout).read()


class Cluster:
    def __init__(self, bucket=0.5, log_dir="logs"):
        self.bucket, self.log_dir, self.procs = bucket, log_dir, []

    def start(self):
        for n in NAMES:
            env = dict(os.environ, SERVICE_NAME=n, PORT=str(PORTS[n]), BUCKET=str(self.bucket), LOG_DIR=self.log_dir,
                       DOWNSTREAMS=",".join(f"{d}={PORTS[d]}" for d in TOPOLOGY[n]))
            self.procs.append(subprocess.Popen([sys.executable, "-m", "testbed.service"], env=env))
        deadline = time.time() + 20
        for n in NAMES:
            while True:
                try:
                    _http(PORTS[n], "/health")
                    break
                except Exception:
                    if time.time() > deadline:
                        raise RuntimeError(f"service {n} did not start")
                    time.sleep(0.2)

    def stop(self):
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            p.wait(timeout=5)

    def reset(self):
        for n in NAMES:
            _http(PORTS[n], "/reset", {})

    def inject(self, service, ftype, intensity):
        _http(PORTS[service], "/fault", {"type": ftype, "intensity": intensity})

    def clear(self, service):
        _http(PORTS[service], "/fault", {"type": None})

    def telemetry(self):
        return {n: json.loads(_http(PORTS[n], "/telemetry")) for n in NAMES}


class LoadGen(threading.Thread):
    """Open-loop load against the frontend."""

    def __init__(self, rps=8.0):
        super().__init__(daemon=True)
        self.interval, self.stop_flag = 1.0 / rps, threading.Event()

    def _one(self):
        try:
            _http(PORTS[ENTRY], "/work", timeout=10)
        except Exception:
            pass

    def run(self):
        while not self.stop_flag.is_set():
            threading.Thread(target=self._one, daemon=True).start()
            time.sleep(self.interval)

    def stop(self):
        self.stop_flag.set()
        self.join(timeout=2)

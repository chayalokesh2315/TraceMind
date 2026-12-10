"""Live telemetry sources that produce incident windows: the local testbed, or a Prometheus server (metrics only)."""
import json, time
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np

DEFAULT_QUERIES = {  # examples; adapt label and metric names to your system via the config file
    "cpu": 'sum(rate(container_cpu_usage_seconds_total{pod=~"{service}.*"}[1m]))',
    "latency": 'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{service="{service}"}[1m])) by (le))',
    "error_rate": 'sum(rate(http_requests_total{service="{service}",status=~"5.."}[1m])) / sum(rate(http_requests_total{service="{service}"}[1m]))',
}


def _ffill(col):
    ok = ~np.isnan(col)
    last = float(col[ok].mean()) if ok.any() else 0.0
    for t in range(len(col)):
        if np.isnan(col[t]):
            col[t] = last
        else:
            last = col[t]
    return col


def best_window(source, scale=(0.5, 1, 2, 4)):
    """Fetch several look-back windows and keep the one with the strongest anomaly. An external alert usually fires
    some time after onset; the window whose baseline ends right before the fault shows the largest deviation."""
    from .features import anomaly_level
    base = getattr(source, "lookback_s", None) or source.recent_s
    best = None
    for k in scale:
        inc = source.fetch(recent_s=max(1, int(base * k)))
        lvl = anomaly_level(inc)
        if best is None or lvl > best[1]:
            best = (inc, lvl)
    return best


class TestbedSource:
    kind = "testbed"
    # A long baseline matters: with a short one the sliding baseline absorbs a running fault within seconds and the
    # anomaly level falls back to normal. lookback: window an external alert is assumed to cover.
    baseline_s, recent_s, settle_s, lookback_s, poll_s = 40, 6, 8, 30, 3

    def fetch(self, recent_s=None):
        recent_s = recent_s or self.recent_s
        from testbed.cluster import _http
        from testbed.collect import build_incident
        from testbed.topology import NAMES, PORTS
        now = time.time()
        since = int((now - recent_s - self.baseline_s) / 0.5) - 2  # bucket length is 0.5 s; fetch only the window
        tele = {n: json.loads(_http(PORTS[n], f"/telemetry?since={since}")) for n in NAMES}
        inc = build_incident(tele, now - recent_s - self.baseline_s, now, now - recent_s, NAMES[0], "unknown")
        inc["root"] = -1
        return inc


class PrometheusSource:
    """Reads CPU, latency and error-rate series per service. No logs or traces, so those signals are marked missing
    and the ranker uses its missing-signal handling. The call graph must be given in the config (`edges`)."""
    kind = "prometheus"

    def __init__(self, url, services, edges, queries=None, step=15, baseline_s=600, recent_s=120, settle_s=60):
        self.url, self.services, self.edges, self.step = url.rstrip("/"), list(services), list(edges), step
        self.queries = {**DEFAULT_QUERIES, **(queries or {})}
        self.baseline_s, self.recent_s, self.settle_s = baseline_s, recent_s, settle_s
        self.lookback_s, self.poll_s = recent_s, 30

    @classmethod
    def from_config(cls, path):
        with open(path, encoding="utf-8") as fh:
            c = json.load(fh)
        return cls(c["url"], c["services"], c["edges"], c.get("queries"), c.get("step", 15),
                   c.get("baseline_s", 600), c.get("recent_s", 120), c.get("settle_s", 60))

    def _series(self, query, start, end):
        qs = urlencode({"query": query, "start": start, "end": end, "step": self.step})
        data = json.load(urlopen(f"{self.url}/api/v1/query_range?{qs}", timeout=20))
        if data.get("status") != "success":
            raise RuntimeError(f"Prometheus error: {data.get('error', 'unknown')}")
        result = data["data"]["result"]
        return result[0]["values"] if result else []

    def fetch(self, recent_s=None):
        recent_s = recent_s or self.recent_s
        end = time.time()
        start = end - self.baseline_s - recent_s
        T, n = int((self.baseline_s + recent_s) // self.step), len(self.services)
        metrics = np.full((T, n, 3), np.nan)
        for i, svc in enumerate(self.services):
            for c, chan in enumerate(("cpu", "latency", "error_rate")):
                for ts, v in self._series(self.queries[chan].replace("{service}", svc), start, end):
                    k = int((float(ts) - start) // self.step)
                    if 0 <= k < T and v not in ("NaN", "+Inf", "-Inf"):
                        metrics[k, i, c] = float(v)
        for i in range(n):
            for c in range(3):
                metrics[:, i, c] = _ffill(metrics[:, i, c])
        idx = {s: i for i, s in enumerate(self.services)}
        A = np.zeros((n, n))
        for a, b in self.edges:
            A[idx[a], idx[b]] = 1
        return {"metrics": metrics, "logs": np.zeros((T, n, 2)), "traces": np.zeros((T, n, 2)), "api": np.zeros((T, n, 3)), "A": A,
                "t0": int(self.baseline_s // self.step), "root": -1, "fault": "unknown", "names": self.services,
                "missing": ["logs", "traces", "api"]}

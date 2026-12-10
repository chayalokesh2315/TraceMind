"""Unified live telemetry adapter for Prometheus metrics, Loki logs and Tempo traces.

The adapter returns the incident tensor consumed by MicroRCA's existing ranker. Missing
backends are reported as missing modalities; they are never silently replaced with zeros.
"""
from __future__ import annotations

import json
import re
import time
import threading
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np


DEFAULT_METRIC_QUERIES = {
    "cpu": 'sum(rate(process_cpu_time_seconds_total{{service_label}="{service}"}[1m])) * 1000',
    "latency": 'histogram_quantile(0.95, sum(rate(http_server_request_duration_seconds_bucket{{service_label}="{service}"}[1m])) by (le)) * 1000',
    "error_rate": 'sum(rate(http_server_request_duration_seconds_count{{service_label}="{service}",http_response_status_code=~"5.."}[1m])) / clamp_min(sum(rate(http_server_request_duration_seconds_count{{service_label}="{service}"}[1m])), 1e-9)',
}


def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _span_attrs(span: dict) -> dict:
    out = {}
    for item in span.get("attributes", []) or []:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        value = item.get("value", {})
        if isinstance(value, dict):
            value = next(iter(value.values()), None)
        out[item["key"]] = value
    return out


def _resource_attrs(resource: dict) -> dict:
    out = {}
    for item in resource.get("attributes", []) or []:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        value = item.get("value", {})
        out[item["key"]] = next(iter(value.values()), None) if isinstance(value, dict) else value
    return out


class UnifiedTelemetrySource:
    """Fetch a single aligned incident window from Prometheus, Loki and Tempo."""
    kind = "unified-telemetry"

    def __init__(self, prometheus_url, loki_url, tempo_url, services, edges=None,
                 queries=None, service_label="service_name", step=15,
                 baseline_s=600, recent_s=120, settle_s=30, timeout=12,
                 max_traces=100):
        self.prometheus_url = (prometheus_url or "").rstrip("/")
        self.loki_url = (loki_url or "").rstrip("/")
        self.tempo_url = (tempo_url or "").rstrip("/")
        self.services = list(dict.fromkeys(str(x) for x in services if str(x)))
        if not self.services:
            raise ValueError("telemetry config must include at least one service")
        self.edges = list(edges or [])
        self.queries = {**DEFAULT_METRIC_QUERIES, **(queries or {})}
        self.service_label = service_label
        self.step = max(1, int(step))
        self.baseline_s, self.recent_s, self.settle_s = int(baseline_s), int(recent_s), int(settle_s)
        self.lookback_s, self.poll_s = self.recent_s, max(10, self.step)
        self.timeout, self.max_traces = float(timeout), min(500, max(1, int(max_traces)))
        self._fetch_lock = threading.RLock()
        self.last_status = {k: {"configured": bool(v), "ok": False, "samples": 0, "error": None}
                            for k, v in (("metrics", self.prometheus_url), ("logs", self.loki_url), ("traces", self.tempo_url))}

    @classmethod
    def from_config(cls, path="telemetry.json"):
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        return cls(cfg.get("prometheus_url", "http://localhost:9090"),
                   cfg.get("loki_url", "http://localhost:3100"),
                   cfg.get("tempo_url", "http://localhost:3200"),
                   cfg.get("services", []), cfg.get("edges", []), cfg.get("queries"),
                   cfg.get("service_label", "service_name"), cfg.get("step", 15),
                   cfg.get("baseline_s", 600), cfg.get("recent_s", 120),
                   cfg.get("settle_s", 30), cfg.get("timeout", 12), cfg.get("max_traces", 100))

    def _json_get(self, base, path, params=None):
        if not base:
            raise RuntimeError("endpoint is not configured")
        url = f"{base}{path}"
        if params:
            url += "?" + urlencode(params)
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "MicroRCA/telemetry"})
        with urlopen(req, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError(f"unexpected response from {base}{path}")
        return payload

    def _prom_values(self, query, start, end):
        payload = self._json_get(self.prometheus_url, "/api/v1/query_range",
                                 {"query": query, "start": start, "end": end, "step": self.step})
        if payload.get("status") != "success":
            raise RuntimeError("Prometheus: " + str(payload.get("error", "query failed")))
        result = payload.get("data", {}).get("result", [])
        # Multiple matching series are summed at each timestamp (e.g. multiple replicas).
        merged = {}
        for series in result:
            for ts, value in series.get("values", []):
                try:
                    val = float(value)
                    if np.isfinite(val):
                        merged[float(ts)] = merged.get(float(ts), 0.0) + val
                except (TypeError, ValueError):
                    continue
        return merged

    def _loki_values(self, service, expression, start_ns, end_ns):
        selector = "{" + self.service_label + '="' + _label(service) + '"}'
        query = expression if expression else selector
        payload = self._json_get(self.loki_url, "/loki/api/v1/query_range",
                                 {"query": query, "start": str(start_ns), "end": str(end_ns),
                                  "step": f"{self.step}s", "limit": 5000, "direction": "forward"})
        if payload.get("status") not in (None, "success"):
            raise RuntimeError("Loki: " + str(payload.get("error", "query failed")))
        counts = {}
        evidence = self._last_log_evidence.setdefault(service, [])
        for stream in payload.get("data", {}).get("result", []):
            for ts, _line in stream.get("values", []):
                if _line and len(evidence) < 12:
                    safe = str(_line)[:700]
                    safe = re.sub(r"(?i)(password|passwd|token|api[_-]?key|secret|authorization)(\s*[:=]\s*)[^\s,;]+", r"\1\2[REDACTED]", safe)
                    safe = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", safe)
                    safe = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "[REDACTED_EMAIL]", safe)
                    evidence.append({"service": service, "timestamp_ns": str(ts), "message": safe})
                try:
                    sec = int(ts) / 1_000_000_000
                    counts[sec] = counts.get(sec, 0) + 1
                except (TypeError, ValueError):
                    continue
        # Loki query_range may return metric-vector samples instead of streams.
        for item in payload.get("data", {}).get("result", []):
            for ts, value in item.get("values", []):
                try:
                    counts[float(ts)] = counts.get(float(ts), 0) + float(value)
                except (TypeError, ValueError):
                    pass
        return counts

    def _tempo_trace_ids(self, start, end):
        payload = self._json_get(self.tempo_url, "/api/search",
                                 {"start": int(start), "end": int(end), "limit": self.max_traces})
        traces = payload.get("traces", []) or payload.get("data", {}).get("traces", []) or []
        return list(dict.fromkeys(x.get("traceID") or x.get("traceId") for x in traces
                                  if isinstance(x, dict) and (x.get("traceID") or x.get("traceId"))))

    def _tempo_spans(self, trace_id):
        payload = self._json_get(self.tempo_url, "/api/traces/" + str(trace_id))
        batches = payload.get("batches") or payload.get("resourceSpans") or []
        spans = []
        for batch in batches:
            resource = batch.get("resource", {})
            resource_attrs = _resource_attrs(resource)
            scope_groups = batch.get("scopeSpans") or batch.get("instrumentationLibrarySpans") or []
            for group in scope_groups:
                for span in group.get("spans", []) or []:
                    attrs = {**resource_attrs, **_span_attrs(span)}
                    service = attrs.get("service.name") or attrs.get("service_name") or batch.get("serviceName")
                    if not service:
                        continue
                    try:
                        start_ns = int(span.get("startTimeUnixNano", 0))
                        end_ns = int(span.get("endTimeUnixNano", 0))
                        duration_ms = max(0.0, (end_ns - start_ns) / 1_000_000)
                    except (TypeError, ValueError):
                        continue
                    status = span.get("status", {}) or {}
                    code = status.get("code", 0) if isinstance(status, dict) else 0
                    error = code in (2, "2", "ERROR") or str(code).upper() == "ERROR"
                    spans.append({"service": str(service), "start": start_ns / 1e9,
                                  "duration_ms": duration_ms, "error": error,
                                  "span_id": span.get("spanId"), "parent_span_id": span.get("parentSpanId")})
        return spans

    def fetch(self, recent_s=None, services=None, edges=None):
        """Serialize fetches so a background monitor and query investigation cannot corrupt shared evidence buffers."""
        with self._fetch_lock:
            return self._fetch_unlocked(recent_s=recent_s, services=services, edges=edges)

    def _fetch_unlocked(self, recent_s=None, services=None, edges=None):
        """Fetch all configured modalities in one aligned window. Optional services/edges scope a query."""
        recent_s = int(recent_s or self.recent_s)
        services = list(dict.fromkeys(str(x) for x in (services if services is not None else self.services) if str(x)))
        edges = list(self.edges if edges is None else edges)
        end = time.time()
        start = end - self.baseline_s - recent_s
        T = max(2, int((self.baseline_s + recent_s) // self.step))
        n = len(services)
        idx = {name: i for i, name in enumerate(services)}
        metrics = np.full((T, n, 3), np.nan, dtype=float)
        logs = np.zeros((T, n, 2), dtype=float)
        traces = np.zeros((T, n, 2), dtype=float)
        trace_latency_sum = np.zeros((T, n), dtype=float)
        trace_count = np.zeros((T, n), dtype=float)
        self._last_log_evidence = {}
        trace_evidence = []
        trace_error = np.zeros((T, n), dtype=float)
        observed_edges = set()
        A = np.zeros((n, n), dtype=float)
        for caller, dependency in edges:
            if caller in idx and dependency in idx:
                A[idx[caller], idx[dependency]] = 1.0

        def bucket(ts):
            return int((float(ts) - start) // self.step)

        # Metrics: query each service/channel independently so a partial metric set remains useful.
        metric_samples = 0
        metric_errors = []
        metric_presence = {service: {name: 0 for name in ("cpu", "latency", "error_rate")} for service in services}
        for i, service in enumerate(services):
            for channel, name in enumerate(("cpu", "latency", "error_rate")):
                try:
                    series = self._prom_values(self.queries[name].replace("{service}", _label(service)).replace("{service_label}", self.service_label), start, end)
                    for ts, value in series.items():
                        k = bucket(ts)
                        if 0 <= k < T:
                            metrics[k, i, channel] = value
                            metric_samples += 1
                            metric_presence[service][("cpu", "latency", "error_rate")[channel]] += 1
                except Exception as exc:
                    metric_errors.append(f"{service}/{name}: {exc}")
        if metric_samples:
            for i in range(n):
                for c in range(3):
                    col = metrics[:, i, c]
                    good = np.isfinite(col)
                    if good.any():
                        last = float(np.nanmean(col[good]))
                        for t in range(T):
                            if np.isfinite(col[t]):
                                last = float(col[t])
                            else:
                                col[t] = last
                    else:
                        col[:] = 0.0
            self.last_status["metrics"] = {"configured": True, "ok": True, "samples": metric_samples,
                                             "error": "; ".join(metric_errors[:3]) or None}
        else:
            metrics[:] = 0.0
            self.last_status["metrics"] = {"configured": bool(self.prometheus_url), "ok": False, "samples": 0,
                                             "error": "; ".join(metric_errors[:3]) or "No matching metric series returned"}

        # Logs: successful empty queries mean zero matching errors/warnings; failed queries mean missing logs.
        log_queries_ok, log_samples, log_errors = 0, 0, []
        log_query_presence = {service: 0 for service in services}
        for i, service in enumerate(services):
            selector = "{" + self.service_label + '="' + _label(service) + '"}'
            for c, expression in enumerate((selector + ' |~ "(?i)(error|exception|failed|timeout)"',
                                             selector + ' |~ "(?i)(warn|deprecated|retry)"')):
                try:
                    values = self._loki_values(service, expression, int(start * 1e9), int(end * 1e9))
                    log_queries_ok += 1
                    log_query_presence[service] += 1
                    for ts, count in values.items():
                        k = bucket(ts)
                        if 0 <= k < T:
                            logs[k, i, c] += count
                            log_samples += int(count) if count >= 1 else 1
                except Exception as exc:
                    log_errors.append(f"{service}/{'error' if c == 0 else 'warning'}: {exc}")
        if log_queries_ok:
            self.last_status["logs"] = {"configured": True, "ok": True, "samples": log_samples,
                                          "error": "; ".join(log_errors[:3]) or None}
        else:
            self.last_status["logs"] = {"configured": bool(self.loki_url), "ok": False, "samples": 0,
                                          "error": "; ".join(log_errors[:3]) or "No Loki queries succeeded"}

        # Traces: fetch a bounded set of traces and reconstruct service calls from parent/child spans.
        trace_ok, trace_samples, trace_errors = False, 0, []
        try:
            trace_ids = self._tempo_trace_ids(start, end)
            trace_ok = True
            for trace_id in trace_ids:
                try:
                    spans = self._tempo_spans(trace_id)
                    by_span = {s["span_id"]: s for s in spans if s.get("span_id")}
                    for span in spans:
                        if span["service"] not in idx:
                            continue
                        i = idx[span["service"]]
                        k = bucket(span["start"])
                        if 0 <= k < T:
                            trace_latency_sum[k, i] += span["duration_ms"]
                            trace_count[k, i] += 1
                            trace_error[k, i] += 1 if span["error"] else 0
                            trace_samples += 1
                            if len(trace_evidence) < 500:
                                trace_evidence.append({"service": span["service"], "start": span["start"],
                                    "duration_ms": round(span["duration_ms"], 3), "error": bool(span["error"]),
                                    "span_id": span.get("span_id"), "parent_span_id": span.get("parent_span_id")})
                        parent = by_span.get(span.get("parent_span_id"))
                        if parent and parent["service"] in idx and parent["service"] != span["service"]:
                            A[idx[parent["service"]], i] = 1.0
                            observed_edges.add((parent["service"], span["service"]))
                except Exception as exc:
                    trace_errors.append(f"trace {trace_id[:12]}: {exc}")
            seen = trace_count > 0
            traces[:, :, 0][seen] = (trace_latency_sum[seen] / trace_count[seen])
            traces[:, :, 1][seen] = (trace_error[seen] / trace_count[seen])
            self.last_status["traces"] = {"configured": True, "ok": True, "samples": trace_samples,
                                            "traces_found": len(trace_ids),
                                            "error": "; ".join(trace_errors[:3]) or None}
        except Exception as exc:
            trace_errors.append(str(exc))
            self.last_status["traces"] = {"configured": bool(self.tempo_url), "ok": False, "samples": 0,
                                            "error": "; ".join(trace_errors[:3])}

        # A modality is available only when its backend query succeeded and it supplied usable observations.
        missing = []
        if not metric_samples:
            missing.append("metrics")
        if not log_queries_ok:
            missing.append("logs")
        if not trace_ok or not trace_samples:
            missing.append("traces")
        inc = {"metrics": metrics, "logs": logs, "traces": traces,
               "api": np.zeros((T, n, 3), dtype=float), "A": A,
               "t0": max(1, min(T - 1, int(self.baseline_s // self.step))),
               "root": -1, "fault": "unknown", "names": services,
               "log_evidence": [item for service in services for item in self._last_log_evidence.get(service, [])],
               "trace_evidence": trace_evidence,
               "metric_presence": metric_presence,
               "log_query_presence": log_query_presence,
               "trace_sample_counts": {service: int(trace_count[:, i].sum()) for i, service in enumerate(services)},
               "configured_edges": [[a, b] for a, b in edges if a in idx and b in idx],
               "observed_edges": [[a, b] for a, b in sorted(observed_edges)],
               "missing": missing, "bucket_s": float(self.step),
               "telemetry_status": json.loads(json.dumps(self.last_status)),
               "telemetry_window": {"start": start, "end": end, "step_seconds": self.step}}
        inc["missing"].append("api")  # no API-origin response-body collector is configured yet
        return inc

    def status(self):
        return {"kind": self.kind, "services": len(self.services), "endpoints": {
            "prometheus": self.prometheus_url, "loki": self.loki_url, "tempo": self.tempo_url},
            "signals": json.loads(json.dumps(self.last_status)), "missing_signals": [k for k, v in self.last_status.items() if not v.get("ok")]}

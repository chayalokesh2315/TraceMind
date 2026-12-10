"""Query-first investigation pipeline joining repository evidence and live telemetry.

The pipeline is deliberately evidence preserving: missing telemetry is reported as
missing, not converted into a healthy/zero observation. Repository code is read-only
and is never executed.
"""
from __future__ import annotations

import os
import re
from typing import Any

import numpy as np

from .llm.repository_investigator import investigate_repository_failure
from .unified_telemetry import UnifiedTelemetrySource


METRIC_NAMES = ("cpu", "latency_ms", "error_rate")


def _normal(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _query_scope(query: str, graph: dict, configured_services: list[str]) -> list[str]:
    """Select explicitly named services plus one-hop callers/dependencies.

    If the query does not identify a service, retain the configured service set so
    the pipeline does not accidentally hide a possible upstream cause.
    """
    nodes = [str(n.get("name") or n.get("id")) for n in graph.get("nodes", [])
             if isinstance(n, dict) and (n.get("name") or n.get("id"))]
    known = list(dict.fromkeys([*configured_services, *nodes]))
    q = _normal(query)
    q_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
    matched = []
    for name in known:
        parts = [part for part in re.split(r"[-_./ ]+", name.lower()) if len(part) >= 3 and part not in {"service", "microservice", "backend"}]
        if (_normal(name) and _normal(name) in q) or any(part in q_tokens for part in parts):
            matched.append(name)
    if not matched:
        return list(dict.fromkeys(configured_services or nodes))
    edges = graph.get("edges", [])
    normalized_edges = []
    for edge in edges:
        if isinstance(edge, dict):
            source, target = edge.get("source"), edge.get("target")
        elif isinstance(edge, (list, tuple)) and len(edge) >= 2:
            source, target = edge[0], edge[1]
        else:
            continue
        if source and target:
            normalized_edges.append((str(source), str(target)))
    # Walk both callers and dependencies for one hop. This keeps retrieval
    # query-focused without losing a nearby upstream cause or downstream symptom.
    related = set(matched)
    frontier = set(matched)
    for _depth in range(1):
        next_frontier = set()
        for source, target in normalized_edges:
            if source in frontier and target not in related:
                next_frontier.add(target)
            if target in frontier and source not in related:
                next_frontier.add(source)
        related.update(next_frontier)
        frontier = next_frontier
        if not frontier:
            break
    # Preserve the configured telemetry names when a repository graph uses aliases.
    selected = [name for name in configured_services if name in related]
    return selected or [name for name in known if name in related]


def _mean(values) -> float | None:
    arr = np.asarray(values, dtype=float).reshape(-1)
    arr = arr[np.isfinite(arr)]
    return round(float(np.mean(arr)), 4) if arr.size else None


def summarize_telemetry(incident: dict) -> dict:
    """Convert aligned telemetry arrays into a compact, queryable evidence packet."""
    names = list(incident.get("names", []))
    metrics = np.asarray(incident.get("metrics", []), dtype=float)
    logs = np.asarray(incident.get("logs", []), dtype=float)
    traces = np.asarray(incident.get("traces", []), dtype=float)
    t0 = int(incident.get("t0", 0))
    metric_presence = incident.get("metric_presence", {})
    log_query_presence = incident.get("log_query_presence", {})
    trace_sample_counts = incident.get("trace_sample_counts", {})
    services = []
    for i, name in enumerate(names):
        row: dict[str, Any] = {"service": name, "metrics": {}, "logs": {}, "traces": {}}
        if metrics.ndim == 3 and i < metrics.shape[1]:
            for channel, metric_name in enumerate(METRIC_NAMES[:metrics.shape[2]]):
                values = metrics[:, i, channel]
                baseline = values[:t0] if t0 > 0 else values[:0]
                recent = values[t0:] if t0 < len(values) else values[-1:]
                sample_count = int(metric_presence.get(name, {}).get(("cpu", "latency", "error_rate")[channel], 0))
                row["metrics"][metric_name] = {
                    "baseline_mean": _mean(baseline) if sample_count else None,
                    "recent_mean": _mean(recent) if sample_count else None,
                    "sample_count": sample_count}
        if logs.ndim == 3 and i < logs.shape[1]:
            log_queries = int(log_query_presence.get(name, 0))
            row["logs"] = {"query_count": log_queries,
                           "error_count": round(float(np.nansum(logs[t0:, i, 0])), 3) if log_queries and logs.shape[2] > 0 else None,
                           "warning_count": round(float(np.nansum(logs[t0:, i, 1])), 3) if log_queries and logs.shape[2] > 1 else None}
        if traces.ndim == 3 and i < traces.shape[1]:
            trace_samples = int(trace_sample_counts.get(name, 0))
            row["traces"] = {"span_count": trace_samples,
                             "mean_span_latency_ms": _mean(traces[t0:, i, 0]) if trace_samples and traces.shape[2] > 0 else None,
                             "span_error_ratio": _mean(traces[t0:, i, 1]) if trace_samples and traces.shape[2] > 1 else None}
        services.append(row)
    status = incident.get("telemetry_status", {})
    modalities = ("metrics", "logs", "traces")
    missing = [name for name in incident.get("missing", []) if name in modalities]
    available = [name for name in modalities if name not in missing]
    return {
        "pipeline": "unified_metrics_logs_traces",
        "window": incident.get("telemetry_window", {}),
        "available_signals": available,
        "missing_signals": missing,
        "backend_status": status,
        "services": services,
        "configured_dependency_edges": incident.get("configured_edges", []),
        "observed_runtime_edges": incident.get("observed_edges", []),
        "log_samples": incident.get("log_evidence", [])[:60],
        "trace_samples": incident.get("trace_evidence", [])[:100],
        "metric_sample_counts": metric_presence,
        "log_query_counts": log_query_presence,
        "trace_sample_counts": trace_sample_counts,
        "evidence_policy": "A successful empty query means no matching events in the queried window. A failed or unconfigured backend is missing evidence, not a zero or healthy signal."
    }


class InvestigationPipeline:
    """One query-scoped pipeline for repository + metrics + logs + traces."""

    def __init__(self, repo_root: str, query: str, scan_result: dict, dependency_graph: dict,
                 config: dict, telemetry_source: UnifiedTelemetrySource | None = None):
        self.repo_root = repo_root
        self.query = str(query or "").strip()
        self.scan_result = scan_result or {}
        self.graph = dependency_graph or {"nodes": [], "edges": []}
        self.config = config or {}
        self.telemetry_source = telemetry_source

    def _collect_runtime(self) -> dict:
        if self.telemetry_source is None:
            return {"pipeline": "unified_metrics_logs_traces", "available_signals": [],
                    "missing_signals": ["metrics", "logs", "traces"], "services": [],
                    "log_samples": [], "trace_samples": [],
                    "note": "No unified telemetry source is configured. This investigation can only use repository evidence."}
        source = self.telemetry_source
        scope = _query_scope(self.query, self.graph, source.services)
        if scope:
            graph_edges = []
            for edge in self.graph.get("edges", []):
                if isinstance(edge, dict):
                    graph_edges.append([edge.get("source"), edge.get("target")])
                elif isinstance(edge, (list, tuple)) and len(edge) >= 2:
                    graph_edges.append([edge[0], edge[1]])
            # fetch() accepts a scoped service set; this is one collection pass across all modalities.
            incident = source.fetch(services=scope, edges=graph_edges or source.edges)
        else:
            incident = source.fetch()
        summary = summarize_telemetry(incident)
        summary["query_service_scope"] = scope
        return summary

    def run(self) -> dict:
        runtime = self._collect_runtime()
        result = investigate_repository_failure(
            self.repo_root, self.query, self.scan_result, self.config,
            dependency_graph=self.graph, runtime_evidence=runtime)
        result["runtime_telemetry"] = {
            "available_signals": runtime.get("available_signals", []),
            "missing_signals": runtime.get("missing_signals", []),
            "service_count": len(runtime.get("services", [])),
            "query_service_scope": runtime.get("query_service_scope", []),
            "backend_status": runtime.get("backend_status", {}),
        }
        return result


def telemetry_source_for_state(state, config_path="telemetry.json"):
    """Prefer the running unified source; otherwise load a local telemetry config if present."""
    current = state.get("source")
    if isinstance(current, UnifiedTelemetrySource):
        return current
    path = os.path.abspath(config_path)
    if os.path.isfile(path):
        try:
            return UnifiedTelemetrySource.from_config(path)
        except Exception:
            return None
    return None

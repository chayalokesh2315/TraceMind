"""Repository-derived service topology and evidence-aware graph RCA.

Only parses repository metadata/configuration. It never executes repository code.
"""
from __future__ import annotations

import ast
import json
import os
import re
from collections import deque

SKIP_DIRS = {".git", "node_modules", "vendor", "venv", ".venv", "__pycache__", "dist", "build", "target"}
COMPOSE_NAMES = {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"}
TEXT_EXTS = {".yml", ".yaml", ".json", ".toml", ".env", ".properties", ".conf", ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rb", ".php"}


def _safe_files(root, limit=5000):
    count = 0
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            count += 1
            if count > limit:
                return
            yield base, name


def _load_yaml(path):
    try:
        import yaml
        with open(path, encoding="utf-8", errors="replace") as fh:
            return yaml.safe_load(fh) or {}
    except Exception:
        return {}


def build_repository_graph(repo_root):
    """Build a directed caller -> dependency graph from Compose/Kubernetes/config evidence."""
    nodes, edges, evidence = {}, {}, []

    def node(name, source, kind="service"):
        key = str(name).strip()
        if not key or len(key) > 120:
            return None
        nodes.setdefault(key, {"id": key, "name": key, "kind": kind, "sources": []})
        if source and source not in nodes[key]["sources"]:
            nodes[key]["sources"].append(source)
        return key

    def edge(caller, dependency, relation, source, confidence="high"):
        if not caller or not dependency or caller == dependency:
            return
        node(caller, source)
        node(dependency, source)
        k = (caller, dependency, relation)
        if k not in edges:
            edges[k] = {"source": caller, "target": dependency, "relationship": relation,
                        "evidence": [], "confidence": confidence}
        if source not in edges[k]["evidence"]:
            edges[k]["evidence"].append(source)

    files = list(_safe_files(repo_root))
    compose_services = set()

    # Optional explicit service inventory. servicemap.json maps service names to source paths.
    service_map_path = os.path.join(repo_root, "servicemap.json")
    if os.path.isfile(service_map_path):
        try:
            with open(service_map_path, encoding="utf-8") as fh:
                service_map = json.load(fh)
            if isinstance(service_map, dict):
                for service_name, source_path in service_map.items():
                    node(service_name, str(source_path or "servicemap.json"), "service")
        except (OSError, ValueError):
            pass

    # Safely read literal topology dictionaries (e.g. MicroRCA's testbed/topology.py).
    # ast.literal_eval avoids importing or executing repository code.
    topology_file = os.path.join(repo_root, "testbed", "topology.py")
    if os.path.isfile(topology_file):
        try:
            with open(topology_file, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename="testbed/topology.py")
            topologies = None
            for statement in tree.body:
                if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "TOPOLOGIES" for t in statement.targets):
                    topologies = ast.literal_eval(statement.value)
                    break
            if isinstance(topologies, dict) and topologies:
                selected = os.environ.get("TESTBED_TOPOLOGY", "shop")
                topology = topologies.get(selected) or topologies.get("shop") or next(iter(topologies.values()))
                if isinstance(topology, dict):
                    for caller, dependencies in topology.items():
                        node(caller, "testbed/topology.py", "service")
                        for dependency in dependencies if isinstance(dependencies, (list, tuple, set)) else []:
                            edge(caller, dependency, "calls", "testbed/topology.py", "high")
        except (OSError, SyntaxError, ValueError):
            pass
    for base, filename in files:
        if filename.lower() not in COMPOSE_NAMES:
            continue
        path = os.path.join(base, filename)
        rel = os.path.relpath(path, repo_root).replace(os.sep, "/")
        data = _load_yaml(path)
        services = data.get("services", {}) if isinstance(data, dict) else {}
        if not isinstance(services, dict):
            continue
        for svc, cfg in services.items():
            compose_services.add(str(svc))
            node(svc, rel)
        for svc, cfg in services.items():
            if not isinstance(cfg, dict):
                continue
            deps = cfg.get("depends_on", []) or []
            if isinstance(deps, dict): deps = list(deps)
            if isinstance(deps, str): deps = [deps]
            for dep in deps if isinstance(deps, list) else []:
                edge(svc, dep, "depends_on", rel)
            # Compose service DNS names in environment, command and links are useful hints.
            values = []
            env = cfg.get("environment", {}) or {}
            if isinstance(env, dict): values.extend(str(v) for v in env.values())
            elif isinstance(env, list): values.extend(str(v) for v in env)
            values.extend(str(x) for x in (cfg.get("links", []) or []))
            values.extend(str(cfg.get("command", "")))
            for value in values:
                for dep in compose_services:
                    if dep != svc and re.search(rf"(?<![\w-]){re.escape(dep)}(?::\d+)?(?![\w-])", value, re.I):
                        edge(svc, dep, "connects_to", rel, "medium")

    # Kubernetes service objects and deployment selectors: deployment -> service by matching labels.
    k8s_services = {}
    manifests = []
    for base, filename in files:
        if filename.lower().endswith((".yaml", ".yml")) and filename.lower() not in COMPOSE_NAMES:
            path = os.path.join(base, filename)
            docs = []
            try:
                import yaml
                with open(path, encoding="utf-8", errors="replace") as fh:
                    docs = [d for d in yaml.safe_load_all(fh) if isinstance(d, dict)]
            except Exception:
                docs = []
            rel = os.path.relpath(path, repo_root).replace(os.sep, "/")
            for doc in docs:
                kind, meta = doc.get("kind"), doc.get("metadata", {}) or {}
                name = meta.get("name")
                if kind == "Service" and name:
                    k8s_services[name] = (meta.get("labels", {}) or {}, rel)
                    node(name, rel, "service")
                elif kind in {"Deployment", "StatefulSet", "DaemonSet"} and name:
                    manifests.append((name, meta.get("labels", {}) or {}, doc, rel))
            for deployment, labels, doc, source in manifests:
                selector = ((doc.get("spec", {}) or {}).get("selector", {}) or {}).get("matchLabels", {}) or {}
                for service, (svc_labels, svc_source) in k8s_services.items():
                    if selector and all(svc_labels.get(k) == v for k, v in selector.items()):
                        node(deployment, source, "workload")
                        edge(deployment, service, "exposed_by", svc_source, "medium")

    # Discover service-like folders and infer explicit service DNS/URL references.
    service_names = set(nodes)
    if not service_names:
        for base, filename in files:
            if filename in {"Dockerfile", "package.json", "pom.xml", "pyproject.toml", "go.mod"}:
                rel = os.path.relpath(base, repo_root).replace(os.sep, "/")
                name = os.path.basename(base) if rel != "." else os.path.basename(repo_root.rstrip(os.sep))
                if name and name != ".": node(name, rel or ".", "component")
        service_names = set(nodes)

    # Parse textual references only against known service names to avoid inventing nodes.
    for base, filename in files:
        ext = os.path.splitext(filename)[1].lower()
        if ext not in TEXT_EXTS or filename.lower() in COMPOSE_NAMES:
            continue
        path = os.path.join(base, filename)
        try:
            if os.path.getsize(path) > 500_000: continue
            with open(path, encoding="utf-8", errors="ignore") as fh:
                content = fh.read()
        except OSError:
            continue
        rel = os.path.relpath(path, repo_root).replace(os.sep, "/")
        for svc in service_names:
            if svc in {os.path.basename(repo_root), "default"}: continue
            # URLs and host references are stronger than a plain word occurrence.
            patterns = [rf"https?://{re.escape(svc)}(?::\d+)?(?:[/\s:'\"`]|$)",
                        rf"(?:host|hostname|service|url|uri|endpoint)\s*[:=]\s*['\"`]?{re.escape(svc)}(?:[:/\s'\"`]|$)"]
            if any(re.search(p, content, re.I) for p in patterns):
                # Determine caller from the closest service directory when possible.
                parts = rel.split("/")
                caller = next((p for p in parts[:-1] if p in service_names and p != svc), None)
                if caller:
                    edge(caller, svc, "references", rel, "medium")

    out_nodes = []
    for item in nodes.values():
        item["dependencies"] = sorted({e["target"] for e in edges.values() if e["source"] == item["id"]})
        item["dependents"] = sorted({e["source"] for e in edges.values() if e["target"] == item["id"]})
        out_nodes.append(item)
    out_edges = list(edges.values())
    return {"nodes": sorted(out_nodes, key=lambda x: x["id"].lower()), "edges": out_edges,
            "direction": "caller_to_dependency", "sources": sorted({s for n in out_nodes for s in n["sources"]}),
            "discovery": "static_repository_analysis", "limitations": [
                "Static dependencies describe configured or referenced relationships, not proof of live traffic.",
                "Runtime traces and health metrics are required to confirm an outage and its timing."]}


def analyze_graph_incident(graph, question):
    """Rank named failure candidates using topology and explicit incident language."""
    text = str(question or "").lower()
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    if not nodes:
        return {"status": "insufficient_topology", "message": "No service relationships were discovered. Add a Compose/Kubernetes manifest or servicemap.json.", "candidates": [], "affected_services": [], "evidence": []}
    mentioned = [name for name in nodes if re.search(rf"(?<![\w-]){re.escape(name.lower())}(?![\w-])", text)]
    if not mentioned:
        # Allow normalized names e.g. payment-service / Payment Service.
        mentioned = [name for name in nodes if name.lower().replace("-", " ").replace("_", " ") in text]
    if not mentioned:
        return {"status": "service_not_identified", "message": "The incident description does not name a service in the discovered graph. Name the affected service to correlate it with dependencies.", "candidates": [], "affected_services": [], "evidence": []}

    failed_words = ("down", "fail", "failed", "failure", "unavailable", "crash", "crashed", "error", "refused", "unhealthy", "timeout", "timed out")
    symptom_words = ("slow", "latency", "timeout", "timed out", "stuck", "pending", "503", "504", "unreachable")
    explicitly_failed = [n for n in mentioned if any(w in text for w in failed_words)]
    # If several services are named, upstream dependencies of impacted callers are plausible origins.
    candidates = {}
    for name in mentioned:
        node = nodes[name]
        direct_dependents = list(node.get("dependents", []))
        upstream = list(node.get("dependencies", []))
        score = 0.25 + (0.35 if name in explicitly_failed else 0.0)
        reasons = ["Service name appears in the incident description."]
        if name in explicitly_failed: reasons.append("Incident wording explicitly reports a failure or availability symptom for this service.")
        if direct_dependents:
            score += 0.10
            reasons.append("Other services depend on this service in the discovered topology.")
        if any(w in text for w in symptom_words): score += 0.05
        candidates[name] = {"service": name, "score": min(score, .85), "reasons": reasons,
                            "upstream_dependencies": upstream, "downstream_dependents": direct_dependents}
    # A named downstream symptom can point to a named upstream dependency, but only as a hypothesis.
    for impacted in mentioned:
        for dep in nodes[impacted].get("dependencies", []):
            if dep in mentioned:
                c = candidates[dep]
                c["score"] = min(.9, c["score"] + .15)
                c["reasons"].append(f"{impacted} depends on {dep}; the dependency is also named in the incident.")
    # Prefer an upstream dependency that can explain multiple named downstream symptoms.
    for candidate in candidates.values():
        seen, queue = set(), deque([candidate["service"]])
        while queue:
            current = queue.popleft()
            for caller in nodes[current].get("dependents", []):
                if caller not in seen:
                    seen.add(caller)
                    queue.append(caller)
        corroborated = seen.intersection(mentioned)
        if corroborated:
            candidate["score"] = min(.95, candidate["score"] + .08 * len(corroborated))
            candidate["reasons"].append("Its downstream impact path includes other services named in the incident: " + ", ".join(sorted(corroborated)) + ".")
    ranked = sorted(candidates.values(), key=lambda c: (-c["score"], c["service"]))
    roots = [c["service"] for c in ranked[:1]]
    affected, queue = set(), deque(roots)
    while queue:
        cur = queue.popleft()
        for caller in nodes[cur].get("dependents", []):
            if caller not in affected and caller not in roots:
                affected.add(caller); queue.append(caller)
    return {"status": "hypothesis_only", "message": "Topology-based candidates only. No live telemetry was available to confirm the root cause.",
            "candidates": ranked, "affected_services": sorted(affected),
            "evidence": [{"type": "static_dependency", "detail": f"{e['source']} -> {e['target']} ({e['relationship']})", "files": e["evidence"], "confidence": e["confidence"]}
                         for e in graph.get("edges", []) if e["source"] in mentioned or e["target"] in mentioned],
            "required_runtime_evidence": ["Distributed traces showing failing dependency calls and timestamps.",
                                           "Per-service error rate and latency metrics around incident start.",
                                           "Logs or health checks from the suspected service."],
            "scoring_note": "Scores are heuristic ranking weights, not calibrated probabilities."}

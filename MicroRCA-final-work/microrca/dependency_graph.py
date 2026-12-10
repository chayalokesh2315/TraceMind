"""Dependency graph utilities for MicroRCA incidents.

The incident adjacency matrix follows the simulator convention A[caller, dependency] > 0.
"""
from collections import deque


def build_dependency_graph(names, adjacency):
    names = list(names)
    edges = []
    outgoing = {name: [] for name in names}  # dependencies called by this service
    incoming = {name: [] for name in names}  # callers depending on this service
    for caller_idx, row in enumerate(adjacency):
        for dependency_idx, weight in enumerate(row):
            if weight <= 0:
                continue
            caller, dependency = names[int(caller_idx)], names[int(dependency_idx)]
            edges.append({"source": caller, "target": dependency, "relationship": "calls"})
            outgoing[caller].append(dependency)
            incoming[dependency].append(caller)
    return {"nodes": [{"id": n, "dependencies": outgoing[n], "dependents": incoming[n]} for n in names],
            "edges": edges, "direction": "caller_to_dependency"}


def downstream_impact(graph, roots):
    """Return transitive callers affected by a root (reverse dependency traversal)."""
    callers = {n["id"]: list(n.get("dependents", [])) for n in graph.get("nodes", [])}
    seen, queue = set(), deque(roots)
    while queue:
        node = queue.popleft()
        for caller in callers.get(node, []):
            if caller not in roots and caller not in seen:
                seen.add(caller)
                queue.append(caller)
    return sorted(seen)


def graph_summary(graph, roots=()):
    root_set = set(roots)
    return {"nodes": len(graph.get("nodes", [])), "edges": len(graph.get("edges", [])),
            "roots": sorted(root_set), "impact": downstream_impact(graph, root_set)}

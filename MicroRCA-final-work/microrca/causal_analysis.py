"""Evidence-oriented dependency analysis layered over the existing RCA ranker."""
from .dependency_graph import build_dependency_graph, downstream_impact


def analyze_dependencies(names, adjacency, roots, roles=None, timeline=None):
    graph = build_dependency_graph(names, adjacency)
    roots = list(roots)
    impact = downstream_impact(graph, roots)
    role_map = {name: (roles[i] if roles and i < len(roles) else "unknown") for i, name in enumerate(names)}
    return {"graph": graph, "root_candidates": roots, "affected_services": impact,
            "role_by_service": role_map, "timeline": timeline or [],
            "interpretation": "Edges represent caller-to-dependency calls; impact is traced back through callers."}

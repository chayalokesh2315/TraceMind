"""Repository analysis tools shared by the MicroRCA Repository MCP server.

The tools reuse MicroRCA's existing read-only scanner and repository graph.
They do not execute source code from the submitted repository.
"""
from __future__ import annotations

import os
from typing import Any

from .repo_scan import fetch_repo, scan_repo
from .repository_graph import build_repository_graph


class RepositoryWorkspace:
    """Holds the most recently scanned repository for one MCP server process."""

    def __init__(self, workspace_root: str = "workspace/repos", allow_local: bool = False):
        self.workspace_root = workspace_root
        self.allow_local = allow_local
        self.current: dict[str, Any] | None = None

    def scan_repository(self, repo_url: str) -> dict[str, Any]:
        """Clone and scan a GitHub repository, then discover its service graph."""
        if not isinstance(repo_url, str) or not repo_url.strip():
            raise ValueError("repo_url is required")
        repo_url = repo_url.strip()
        path = fetch_repo(repo_url, dest_root=self.workspace_root, allow_local=self.allow_local)
        scan = scan_repo(path)
        graph = build_repository_graph(path)
        self.current = {"url": repo_url, "path": path, "scan": scan, "graph": graph}
        return self.repository_summary()

    def _require_repository(self) -> dict[str, Any]:
        if self.current is None:
            raise ValueError("No repository has been scanned. Call scan_repository first.")
        return self.current

    def repository_summary(self) -> dict[str, Any]:
        """Return a compact summary of the active repository scan."""
        repo = self._require_repository()
        scan, graph = repo["scan"], repo["graph"]
        return {
            "repository": repo["url"],
            "files_scanned": scan.get("files", 0),
            "skipped_files": scan.get("skipped", 0),
            "languages": scan.get("languages", {}),
            "finding_counts": scan.get("counts", {}),
            "service_count": len(graph.get("nodes", [])),
            "dependency_count": len(graph.get("edges", [])),
            "services": [node.get("name") or node.get("id") for node in graph.get("nodes", [])],
            "graph_discovery": graph.get("discovery", "static_repository_analysis"),
            "limitations": graph.get("limitations", []),
        }

    def get_repository_findings(self, severity: str = "all", limit: int = 25) -> dict[str, Any]:
        """Return static-analysis findings, optionally filtered by severity."""
        repo = self._require_repository()
        allowed = {"all", "high", "medium", "low", "info"}
        severity = (severity or "all").lower()
        if severity not in allowed:
            raise ValueError("severity must be all, high, medium, low, or info")
        limit = max(1, min(int(limit), 100))
        findings = repo["scan"].get("findings", [])
        if severity != "all":
            findings = [item for item in findings if item.get("severity") == severity]
        return {"repository": repo["url"], "severity_filter": severity,
                "total_matching": len(findings), "returned": min(len(findings), limit),
                "findings": findings[:limit],
                "evidence_type": "static_source_code_analysis"}

    def get_service_details(self, service_name: str) -> dict[str, Any]:
        """Return one discovered service and its direct topology relationships."""
        repo = self._require_repository()
        name = (service_name or "").strip()
        if not name:
            raise ValueError("service_name is required")
        graph = repo["graph"]
        node = next((n for n in graph.get("nodes", [])
                     if (n.get("name") or n.get("id", "")).lower() == name.lower()), None)
        if node is None:
            matches = [n.get("name") or n.get("id") for n in graph.get("nodes", [])
                       if name.lower() in (n.get("name") or n.get("id", "")).lower()]
            return {"status": "not_found", "requested_service": name,
                    "available_services": [n.get("name") or n.get("id") for n in graph.get("nodes", [])],
                    "similar_matches": matches[:10]}
        return {"status": "found", "service": node,
                "dependencies": node.get("dependencies", []),
                "dependents": node.get("dependents", []),
                "evidence_type": "static_repository_topology"}

    def get_service_dependencies(self, service_name: str) -> dict[str, Any]:
        """Return incoming/outgoing dependency edges for a discovered service."""
        repo = self._require_repository()
        details = self.get_service_details(service_name)
        if details.get("status") != "found":
            return details
        name = details["service"].get("id") or details["service"].get("name")
        edges = repo["graph"].get("edges", [])
        outgoing = [e for e in edges if e.get("source") == name]
        incoming = [e for e in edges if e.get("target") == name]
        return {"service": name, "direction": "caller_to_dependency",
                "dependencies": outgoing, "dependents": incoming,
                "evidence_type": "static_repository_topology",
                "warning": "Static relationships do not prove live runtime traffic."}

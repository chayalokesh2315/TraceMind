"""MicroRCA Repository MCP server.

Run from the project root with: python -m mcp_servers.repository_server
Transport: stdio (suitable for an MCP client such as the MicroRCA agent).
"""
from mcp.server.fastmcp import FastMCP

from microrca.mcp_repository_tools import RepositoryWorkspace

mcp = FastMCP(
    "MicroRCA Repository Server",
    instructions=(
        "Provides read-only repository scanning, static service topology, and source findings. "
        "Call scan_repository before requesting findings or service details. "
        "Static repository evidence must not be described as confirmed runtime behavior."
    ),
)
workspace = RepositoryWorkspace()


@mcp.tool()
def scan_repository(repo_url: str) -> dict:
    """Scan a public GitHub repository and discover services and static dependencies."""
    return workspace.scan_repository(repo_url)


@mcp.tool()
def get_repository_findings(severity: str = "all", limit: int = 25) -> dict:
    """Get static code findings from the repository most recently scanned."""
    return workspace.get_repository_findings(severity=severity, limit=limit)


@mcp.tool()
def get_service_details(service_name: str) -> dict:
    """Get a discovered service's source evidence, direct dependencies and dependents."""
    return workspace.get_service_details(service_name)


@mcp.tool()
def get_service_dependencies(service_name: str) -> dict:
    """Get caller-to-dependency edges associated with a discovered service."""
    return workspace.get_service_dependencies(service_name)


if __name__ == "__main__":
    mcp.run(transport="stdio")

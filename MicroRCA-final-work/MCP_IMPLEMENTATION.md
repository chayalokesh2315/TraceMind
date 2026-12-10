# MicroRCA MCP integration — Phase 1

## What is implemented

The Repository MCP server wraps the repository-analysis functionality already
present in MicroRCA. It exposes these tools over MCP stdio:

1. `scan_repository(repo_url)`
2. `get_repository_findings(severity="all", limit=25)`
3. `get_service_details(service_name)`
4. `get_service_dependencies(service_name)`

The server keeps the latest scan in its own process memory. Call
`scan_repository` before calling the other three tools. Each MCP server process
has its own active repository state.

## Windows setup

Run these commands in PowerShell from the extracted project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks activation, use Command Prompt and run:

```bat
.venv\Scripts\activate.bat
```

## Start the MCP server

From the project root, run:

```powershell
python -m mcp_servers.repository_server
```

This server uses **stdio transport**. It is designed to be started by an MCP
client as a child process. Do not add ordinary `print()` debugging output to
this server because stdout is reserved for MCP protocol messages; use logging
to stderr if diagnostics are needed.

## Current boundary

This phase implements the Repository MCP server only. The MCP SDK dependency
is declared in `requirements.txt`; the SDK must be installed in the local
Python environment before starting the server. This build environment had no
network access, so installation and end-to-end MCP protocol negotiation could
not be verified here.

The repository-tool functions were tested directly against a local fixture.
The existing MicroRCA test suite also passed. The MCP client connection to the
LLM agent, telemetry MCP server, incident MCP server, and RCA orchestration are
not yet implemented in this phase.

Repository findings and service relationships are static evidence. They must
not be represented as confirmed runtime failures or live dependency traffic.
The scanner does not execute code from the submitted repository.

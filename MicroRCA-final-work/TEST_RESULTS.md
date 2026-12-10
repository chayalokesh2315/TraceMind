# MicroRCA verification report

Build verification performed in the available Linux/Python environment on 2026-12-10.

- `python -m compileall -q microrca dashboard mcp_servers tests`: passed.
- `python -m pytest -q`: **102 passed, 1 skipped**.
- `node --check dashboard/static/login.js`: passed (when Node.js is available).
- Registration/auth tests cover first-owner creation, password hashing/authentication, duplicate/closed registration, signed sessions, HTTP registration, authenticated access, sign-in and invalid credentials.
- Repository MCP tool tests cover scan summary, findings filtering, service details and dependency direction using controlled mocks.
- Repository clone regression tests run in the suite, including local bare-Git clone and repeat scan behavior.

The one skipped test is the optional jsdom browser smoke test because jsdom is not installed. The MCP SDK runtime import/stdio server could not be executed in this build environment: the SDK was not present and package-network access was unavailable. `mcp>=1.9,<2.0` is declared in `requirements.txt`; install the requirements in the target environment before launching the MCP server. A real public GitHub clone on Windows, Windows OneDrive/antivirus filesystem behavior, and live telemetry integrations still require end-to-end verification on the user's machine.

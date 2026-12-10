# MicroRCA access and interface update

## Access control

- `/` and `/welcome` serve the public product homepage.
- `/login` serves the sign-in page.
- `/app`, `/dashboard`, `/static/index.html`, and dashboard data APIs require a valid session.
- Authentication is enabled by default, including on localhost.
- Set `DASHBOARD_PASSWORD` in `.env` to choose a stable password. If it is unset, the server generates a temporary password and prints it to the terminal at startup.
- The current authentication model is a shared dashboard password, not individual user accounts. Registration, password reset, roles and per-user permissions are not implemented.

## Interface refresh

- Reworked the dashboard into a responsive application shell with a persistent sidebar, workspace header, connection state, and clearer navigation.
- Added consistent spacing, typography, cards, table hierarchy, status colors, form controls, and mobile layouts.
- Rebuilt the sign-in page with clearer instructions and terminal-generated-password guidance.
- Existing RCA, incidents, repository scan, settings, LLM recovery and verification features remain wired to their existing backend endpoints.

## Security note

The homepage, login page and static assets are intentionally public. The dashboard document and its data APIs are protected. The current shared-password approach is suitable as a development gate, but a production multi-user deployment should add persisted user accounts, password hashing, role-based authorization, CSRF protections and an account lifecycle before public exposure.

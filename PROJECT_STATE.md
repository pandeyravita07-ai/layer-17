# PROJECT_STATE

## Current Phase
- **Part 1 — Permanent Orchestrator Bridge & Foundation:** IMPLEMENTED & TESTED
- **Part 2 — AI Company Live Control Center:** IMPLEMENTED & TESTED
- **Part 3 — AI Model & Provider Control Center:** IMPLEMENTED & TESTED
- **Part 4 — Live Building Studio & Permanent Product Library:** IMPLEMENTED & TESTED
- **Part 5 — Final Integration & End-to-End Verification:** VERIFIED (APK CI `52447645761` SUCCESS)

## Repository Boundary Note
- `layer-17` is currently a **public** repository.
- Only generic, zero-secret Bridge foundation code lives here; do **not** commit `.bridge_data/`, tokens, `.env` files, or proprietary Business Orchestrator source code.
- Changes are left **uncommitted** awaiting explicit user approval before committing/pushing.

## Architecture Summary
- **Runtime:** Python 3.12 stdlib only (`http.server`, `sqlite3`, `hmac`, `hashlib`, `secrets`, `urllib`). Zero paid services, zero pip dependencies, Termux/Ubuntu compatible.
- **Bind Address:** `127.0.0.1:8787` (configurable via `BRIDGE_HOST` / `BRIDGE_PORT`).
- **Storage:** SQLite WAL-mode (`.bridge_data/bridge.db`) with idempotent schema migrations (`schema_migrations`), `agents`, `tasks`, `events`, `artifacts`, `audit_log`, and online `backup()`/`restore()`.
- **Adapter:** `OrchestratorAdapter` (`LocalStubAdapter` default when `ORCHESTRATOR_BACKEND_URL` is unset; `HttpOrchestratorAdapter` ready for connecting to an existing private backend).
- **Security:** Bearer token auth (`hmac.compare_digest`), CORS allowlist, per-IP sliding-window rate limiter, command allowlist, explicit-approval gate (`403`) for `deploy`/`publish`/`payment`/`send_message`/`delete_data`, and full audit trail.

## Part 1 Verification Results
- Automated tests: `python3 -m unittest discover -s tests -v` — **6/6 PASS** (3.657s).
- Backend detection against real private Business Orchestrator: **NOT TESTED** (private repo access not attached; verified against `LocalStubAdapter`).

## Exact Next Steps for Part 2
1. Grant read access / attach the private Business Orchestrator repository so a custom adapter can replace `LocalStubAdapter`.
2. Build the agent-control UI against `/api/v1/agents`, `/api/v1/tasks`, `/api/v1/events/stream`, and `/api/v1/commands`.
3. Keep Bridge token out of client-side public bundles; inject at runtime via secure local config.

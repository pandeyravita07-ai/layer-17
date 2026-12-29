# Orchestrator Bridge — API & Event Contract (`v1`)

Base URL (local default): `http://127.0.0.1:8787/api/v1`

## Authentication
All endpoints except `GET /api/v1/health` require:
```http
Authorization: Bearer <BRIDGE_API_TOKEN>
```
The token is generated automatically into `.bridge_data/bridge.token` (mode `0600`, gitignored) during `setup`. Never expose this token in frontend bundles, logs, or public repositories.

## Endpoints

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | No | Bridge status, version, uptime, and connected Orchestrator adapter health. |
| `GET` | `/api/v1/agents` | Yes | List registered agents. |
| `GET` | `/api/v1/agents/{id}` | Yes | Retrieve a single agent. |
| `POST` | `/api/v1/agents` | Yes | Register or update an agent (emits `agent.registered`). |
| `GET` | `/api/v1/tasks` | Yes | List tasks (optional `?status=` filter). |
| `GET` | `/api/v1/tasks/{id}` | Yes | Retrieve a single task. |
| `POST` | `/api/v1/tasks` | Yes | Register a task (supports `idempotency_key`; emits `task.registered`). |
| `GET` | `/api/v1/events` | Yes | Replay events after `?since=<seq>` (or `Last-Event-ID` header). |
| `GET` | `/api/v1/events/stream` | Yes | SSE stream replaying missed events since `Last-Event-ID` + heartbeat comment. |
| `POST` | `/api/v1/events` | Yes | Publish an event (deduplicated by `event_id`). |
| `POST` | `/api/v1/events/ack` | Yes | Acknowledge an event by `seq` or `event_id`. |
| `GET` | `/api/v1/artifacts` | Yes | List registered artifact metadata. |
| `POST` | `/api/v1/artifacts` | Yes | Register artifact metadata (`verified=true` only when file exists; stores size & SHA-256). |
| `POST` | `/api/v1/commands` | Yes | Execute allowlisted command; destructive/external commands require explicit approval (`403`). |
| `GET` | `/api/v1/audit` | Yes | Retrieve audit trail of auth denials, commands, and state changes. |

## Command Allowlist
- **Allowed:** `ping`, `get_status`, `list_agents`, `list_tasks`, `register_task`, `ack_event`
- **Requires explicit approval (`403 explicit_approval_required`):** `deploy`, `publish`, `payment`, `send_message`, `delete_data`

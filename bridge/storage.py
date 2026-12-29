"""SQLite WAL-mode persistent storage for Orchestrator Bridge."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unknown',
    current_task_id TEXT,
    progress REAL,
    model TEXT,
    provider TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    last_heartbeat TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    agent_id TEXT,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    progress REAL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error_json TEXT,
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL,
    agent_id TEXT,
    task_id TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL,
    acked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    path TEXT NOT NULL,
    agent_id TEXT,
    task_id TEXT,
    version TEXT NOT NULL DEFAULT '1.0.0',
    qa_status TEXT,
    size_bytes INTEGER,
    sha256 TEXT,
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT,
    status TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
);
"""

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS recoveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT,
    task_id TEXT,
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    error_message TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT,
    task_id TEXT,
    summary TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    alternatives_json TEXT NOT NULL DEFAULT '[]',
    rationale TEXT,
    uncertainty TEXT,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key TEXT UNIQUE,
    severity TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    agent_id TEXT,
    task_id TEXT,
    acked INTEGER NOT NULL DEFAULT 0,
    timestamp TEXT NOT NULL
);
"""

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    api_type TEXT NOT NULL DEFAULT 'openai-compatible',
    base_url TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'configured',
    auth_status TEXT NOT NULL DEFAULT 'unverified',
    requests_ok INTEGER NOT NULL DEFAULT 0,
    requests_fail INTEGER NOT NULL DEFAULT 0,
    rate_limits INTEGER NOT NULL DEFAULT 0,
    last_ok TEXT,
    last_fail TEXT,
    quota_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS models (
    id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    name TEXT NOT NULL,
    capabilities_json TEXT NOT NULL DEFAULT '["general"]',
    context_limit INTEGER,
    verified INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    is_paid INTEGER NOT NULL DEFAULT 0,
    is_default INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms REAL,
    success_count INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_model_policies (
    agent_id TEXT PRIMARY KEY,
    preferred_model TEXT,
    backup_model TEXT,
    auto_route INTEGER NOT NULL DEFAULT 1,
    task_prefs_json TEXT NOT NULL DEFAULT '{}',
    restrictions_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routing_rules (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    auto_fallback INTEGER NOT NULL DEFAULT 1,
    fallback_order_json TEXT NOT NULL DEFAULT '[]',
    category_map_json TEXT NOT NULL DEFAULT '{}',
    excluded_providers_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_switches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT,
    task_id TEXT,
    from_model TEXT,
    to_model TEXT,
    reason TEXT,
    timestamp TEXT NOT NULL
);
"""

SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS products (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'other',
    status TEXT NOT NULL DEFAULT 'draft',
    qa_status TEXT NOT NULL DEFAULT 'pending',
    approval_status TEXT NOT NULL DEFAULT 'pending',
    archived INTEGER NOT NULL DEFAULT 0,
    current_version TEXT NOT NULL DEFAULT '1.0.0',
    agent_id TEXT,
    task_id TEXT,
    entry_path TEXT,
    archive_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS product_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL,
    version TEXT NOT NULL,
    entry_path TEXT,
    archive_path TEXT,
    size_bytes INTEGER,
    sha256 TEXT,
    change_summary TEXT,
    qa_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
"""


class BridgeStorage:
    """Thread-safe SQLite storage with idempotent migrations and online backup."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._migrate()

    def _migrate(self) -> None:
        self._conn.executescript(SCHEMA_V1)
        row = self._conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 1"
        ).fetchone()
        if row is None:
            self._conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (1, utc_now_iso()),
            )
            self._conn.commit()
        self._conn.executescript(SCHEMA_V2)
        existing_cols = {
            r["name"] for r in self._conn.execute("PRAGMA table_info(tasks)").fetchall()
        }
        for col, col_type in (
            ("priority", "TEXT DEFAULT 'normal'"),
            ("model", "TEXT"),
            ("provider", "TEXT"),
        ):
            if col not in existing_cols:
                self._conn.execute(f"ALTER TABLE tasks ADD COLUMN {col} {col_type}")
        row2 = self._conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 2"
        ).fetchone()
        if row2 is None:
            self._conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (2, utc_now_iso()),
            )
        self._conn.executescript(SCHEMA_V3)
        rr = self._conn.execute("SELECT id FROM routing_rules WHERE id = 1").fetchone()
        if rr is None:
            self._conn.execute(
                "INSERT INTO routing_rules (id, auto_fallback, fallback_order_json, category_map_json, excluded_providers_json, updated_at) VALUES (1, 1, '[]', '{}', '[]', ?)",
                (utc_now_iso(),),
            )
        row3 = self._conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 3"
        ).fetchone()
        if row3 is None:
            self._conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (3, utc_now_iso()),
            )
        self._conn.executescript(SCHEMA_V4)
        row4 = self._conn.execute(
            "SELECT version FROM schema_migrations WHERE version = 4"
        ).fetchone()
        if row4 is None:
            self._conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (4, utc_now_iso()),
            )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Backup / Restore ---
    def backup(self, dest_path: Path) -> Path:
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dst_conn = sqlite3.connect(str(dest))
            try:
                self._conn.backup(dst_conn)
            finally:
                dst_conn.close()
        return dest

    def restore(self, src_path: Path) -> None:
        src = Path(src_path)
        if not src.exists():
            raise FileNotFoundError(f"Backup file not found: {src}")
        with self._lock:
            src_conn = sqlite3.connect(str(src))
            try:
                src_conn.backup(self._conn)
            finally:
                src_conn.close()
            self._migrate()

    # --- Agents ---
    def upsert_agent(self, data: dict[str, Any]) -> dict[str, Any]:
        agent_id = str(data.get("id") or f"agent-{uuid.uuid4().hex[:12]}")
        now = utc_now_iso()
        progress = data.get("progress")
        if progress is not None:
            progress = float(progress)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO agents (
                    id, name, status, current_task_id, progress, model, provider,
                    metadata_json, last_heartbeat, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    status=excluded.status,
                    current_task_id=excluded.current_task_id,
                    progress=excluded.progress,
                    model=excluded.model,
                    provider=excluded.provider,
                    metadata_json=excluded.metadata_json,
                    last_heartbeat=excluded.last_heartbeat,
                    updated_at=excluded.updated_at
                """,
                (
                    agent_id,
                    str(data.get("name") or agent_id),
                    str(data.get("status") or "unknown"),
                    data.get("current_task_id"),
                    progress,
                    data.get("model"),
                    data.get("provider"),
                    json.dumps(data.get("metadata") or {}),
                    data.get("last_heartbeat") or now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_agent(agent_id)  # type: ignore[return-value]

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
        return self._row_to_agent(row) if row else None

    def list_agents(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM agents ORDER BY name ASC").fetchall()
        return [self._row_to_agent(r) for r in rows]

    @staticmethod
    def _row_to_agent(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "status": row["status"],
            "current_task_id": row["current_task_id"],
            "progress": row["progress"],
            "model": row["model"],
            "provider": row["provider"],
            "metadata": json.loads(row["metadata_json"]),
            "last_heartbeat": row["last_heartbeat"],
            "updated_at": row["updated_at"],
        }

    # --- Tasks ---
    def register_task(self, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Register a task idempotently. Returns (task, created)."""
        idem_key = data.get("idempotency_key")
        with self._lock:
            if idem_key:
                existing = self._conn.execute(
                    "SELECT * FROM tasks WHERE idempotency_key = ?", (str(idem_key),)
                ).fetchone()
                if existing:
                    return self._row_to_task(existing), False
            task_id = str(data.get("id") or f"task-{uuid.uuid4().hex[:12]}")
            now = utc_now_iso()
            progress = data.get("progress")
            if progress is not None:
                progress = float(progress)
            self._conn.execute(
                """
                INSERT INTO tasks (
                    id, agent_id, title, status, progress, payload_json,
                    result_json, error_json, idempotency_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    data.get("agent_id"),
                    str(data.get("title") or task_id),
                    str(data.get("status") or "queued"),
                    progress,
                    json.dumps(data.get("payload") or {}),
                    json.dumps(data["result"]) if data.get("result") is not None else None,
                    json.dumps(data["error"]) if data.get("error") is not None else None,
                    str(idem_key) if idem_key else None,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_task(task_id), True  # type: ignore[return-value]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def list_tasks(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC", (status,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM tasks ORDER BY created_at DESC").fetchall()
        return [self._row_to_task(r) for r in rows]

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "agent_id": row["agent_id"],
            "title": row["title"],
            "status": row["status"],
            "progress": row["progress"],
            "payload": json.loads(row["payload_json"]),
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": json.loads(row["error_json"]) if row["error_json"] else None,
            "idempotency_key": row["idempotency_key"],
            "priority": row["priority"] if "priority" in row.keys() else "normal",
            "model": row["model"] if "model" in row.keys() else None,
            "provider": row["provider"] if "provider" in row.keys() else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # --- Events ---
    def publish_event(self, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Publish an event with duplicate-event detection via event_id. Returns (event, created)."""
        event_id = str(data.get("event_id") or f"evt-{uuid.uuid4().hex[:16]}")
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM events WHERE event_id = ?", (event_id,)
            ).fetchone()
            if existing:
                return self._row_to_event(existing), False
            ts = str(data.get("timestamp") or utc_now_iso())
            cur = self._conn.execute(
                """
                INSERT INTO events (event_id, type, agent_id, task_id, payload_json, timestamp, acked)
                VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    event_id,
                    str(data.get("type") or "generic"),
                    data.get("agent_id"),
                    data.get("task_id"),
                    json.dumps(data.get("payload") or {}),
                    ts,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM events WHERE seq = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_event(row), True

    def list_events_since(self, since_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
                (int(since_seq), int(limit)),
            ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def ack_event(self, seq_or_id: int | str) -> bool:
        with self._lock:
            if isinstance(seq_or_id, int) or (isinstance(seq_or_id, str) and seq_or_id.isdigit()):
                cur = self._conn.execute(
                    "UPDATE events SET acked = 1 WHERE seq = ?", (int(seq_or_id),)
                )
            else:
                cur = self._conn.execute(
                    "UPDATE events SET acked = 1 WHERE event_id = ?", (str(seq_or_id),)
                )
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "seq": row["seq"],
            "event_id": row["event_id"],
            "type": row["type"],
            "agent_id": row["agent_id"],
            "task_id": row["task_id"],
            "payload": json.loads(row["payload_json"]),
            "timestamp": row["timestamp"],
            "acked": bool(row["acked"]),
        }

    # --- Artifacts ---
    def register_artifact(self, data: dict[str, Any]) -> dict[str, Any]:
        """Register artifact metadata. Marks verified=True ONLY if file actually exists."""
        art_id = str(data.get("id") or f"art-{uuid.uuid4().hex[:12]}")
        path_str = str(data.get("path") or "")
        file_path = Path(path_str) if path_str else None
        verified = False
        size_bytes: int | None = None
        sha256: str | None = None
        if file_path and file_path.is_file():
            verified = True
            size_bytes = file_path.stat().st_size
            h = hashlib.sha256()
            with file_path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
            sha256 = h.hexdigest()
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO artifacts (
                    id, type, path, agent_id, task_id, version, qa_status,
                    size_bytes, sha256, verified, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    art_id,
                    str(data.get("type") or "file"),
                    path_str,
                    data.get("agent_id"),
                    data.get("task_id"),
                    str(data.get("version") or "1.0.0"),
                    data.get("qa_status"),
                    size_bytes,
                    sha256,
                    1 if verified else 0,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_artifact(art_id)  # type: ignore[return-value]

    def get_artifact(self, art_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM artifacts WHERE id = ?", (art_id,)).fetchone()
        return self._row_to_artifact(row) if row else None

    def list_artifacts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM artifacts ORDER BY created_at DESC").fetchall()
        return [self._row_to_artifact(r) for r in rows]

    @staticmethod
    def _row_to_artifact(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "type": row["type"],
            "path": row["path"],
            "agent_id": row["agent_id"],
            "task_id": row["task_id"],
            "version": row["version"],
            "qa_status": row["qa_status"],
            "size_bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "verified": bool(row["verified"]),
            "created_at": row["created_at"],
        }

    # --- Audit Log ---
    def record_audit(
        self,
        actor: str,
        action: str,
        status: str,
        target: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_log (actor, action, target, status, details_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (actor, action, target, status, json.dumps(details or {}), utc_now_iso()),
            )
            self._conn.commit()

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "actor": r["actor"],
                "action": r["action"],
                "target": r["target"],
                "status": r["status"],
                "details": json.loads(r["details_json"]),
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    # --- Task control updates ---
    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"status", "progress", "priority", "model", "provider", "error", "result"}
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "error":
                updates["error_json"] = json.dumps(v) if v is not None else None
            elif k == "result":
                updates["result_json"] = json.dumps(v) if v is not None else None
            else:
                updates[k] = v
        if not updates:
            return self.get_task(task_id)
        updates["updated_at"] = utc_now_iso()
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        values = list(updates.values()) + [task_id]
        with self._lock:
            self._conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", values)
            self._conn.commit()
        return self.get_task(task_id)

    def list_events_filtered(
        self,
        agent_id: str | None = None,
        task_id: str | None = None,
        event_type: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        if event_type:
            clauses.append("type = ?")
            params.append(event_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM events {where} ORDER BY seq DESC LIMIT ?", params
            ).fetchall()
        return [self._row_to_event(r) for r in rows]

    # --- Recoveries ---
    def record_recovery(
        self,
        category: str,
        action: str,
        status: str,
        agent_id: str | None = None,
        task_id: str | None = None,
        attempt_number: int = 1,
        error_message: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO recoveries (
                    agent_id, task_id, category, action, status, attempt_number,
                    error_message, details_json, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    agent_id,
                    task_id,
                    category,
                    action,
                    status,
                    int(attempt_number),
                    error_message,
                    json.dumps(details or {}),
                    ts,
                ),
            )
            self._conn.commit()
            rid = cur.lastrowid
        return {
            "id": rid,
            "agent_id": agent_id,
            "task_id": task_id,
            "category": category,
            "action": action,
            "status": status,
            "attempt_number": attempt_number,
            "error_message": error_message,
            "details": details or {},
            "timestamp": ts,
        }

    def list_recoveries(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM recoveries ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "agent_id": r["agent_id"],
                "task_id": r["task_id"],
                "category": r["category"],
                "action": r["action"],
                "status": r["status"],
                "attempt_number": r["attempt_number"],
                "error_message": r["error_message"],
                "details": json.loads(r["details_json"]),
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    # --- Decisions ---
    def record_decision(self, data: dict[str, Any]) -> dict[str, Any]:
        ts = utc_now_iso()
        evidence = data.get("evidence") or []
        alternatives = data.get("alternatives") or []
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO decisions (
                    agent_id, task_id, summary, evidence_json, alternatives_json,
                    rationale, uncertainty, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data.get("agent_id"),
                    data.get("task_id"),
                    str(data.get("summary") or ""),
                    json.dumps(evidence),
                    json.dumps(alternatives),
                    data.get("rationale"),
                    data.get("uncertainty"),
                    ts,
                ),
            )
            self._conn.commit()
            did = cur.lastrowid
        return {
            "id": did,
            "agent_id": data.get("agent_id"),
            "task_id": data.get("task_id"),
            "summary": str(data.get("summary") or ""),
            "evidence": evidence,
            "alternatives": alternatives,
            "rationale": data.get("rationale"),
            "uncertainty": data.get("uncertainty"),
            "timestamp": ts,
        }

    def list_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "agent_id": r["agent_id"],
                "task_id": r["task_id"],
                "summary": r["summary"],
                "evidence": json.loads(r["evidence_json"]),
                "alternatives": json.loads(r["alternatives_json"]),
                "rationale": r["rationale"],
                "uncertainty": r["uncertainty"],
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    # --- Alerts ---
    def create_alert(
        self,
        title: str,
        message: str,
        severity: str = "info",
        dedup_key: str | None = None,
        agent_id: str | None = None,
        task_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        with self._lock:
            if dedup_key:
                existing = self._conn.execute(
                    "SELECT * FROM alerts WHERE dedup_key = ?", (dedup_key,)
                ).fetchone()
                if existing:
                    return self._row_to_alert(existing), False
            ts = utc_now_iso()
            cur = self._conn.execute(
                """
                INSERT INTO alerts (dedup_key, severity, title, message, agent_id, task_id, acked, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (dedup_key, severity, title, message, agent_id, task_id, ts),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM alerts WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_alert(row), True

    def list_alerts(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [self._row_to_alert(r) for r in rows]

    def ack_alert(self, alert_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE alerts SET acked = 1 WHERE id = ?", (int(alert_id),))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_alert(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "dedup_key": row["dedup_key"],
            "severity": row["severity"],
            "title": row["title"],
            "message": row["message"],
            "agent_id": row["agent_id"],
            "task_id": row["task_id"],
            "acked": bool(row["acked"]),
            "timestamp": row["timestamp"],
        }

    # --- Providers & Models (Part 3) ---
    def upsert_provider(self, data: dict[str, Any]) -> dict[str, Any]:
        pid = str(data.get("id") or data.get("name", "")).strip().lower().replace(" ", "-")
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO providers (
                    id, name, api_type, base_url, enabled, status, auth_status,
                    quota_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    api_type=excluded.api_type,
                    base_url=excluded.base_url,
                    enabled=excluded.enabled,
                    status=excluded.status,
                    auth_status=excluded.auth_status,
                    quota_json=excluded.quota_json,
                    updated_at=excluded.updated_at
                """,
                (
                    pid,
                    str(data.get("name") or pid),
                    str(data.get("api_type") or "openai-compatible"),
                    data.get("base_url"),
                    1 if data.get("enabled", True) else 0,
                    str(data.get("status") or "configured"),
                    str(data.get("auth_status") or "unverified"),
                    json.dumps(data.get("quota") or {}),
                    now,
                ),
            )
            self._conn.commit()
        return self.get_provider(pid)  # type: ignore[return-value]

    def get_provider(self, pid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM providers WHERE id = ?", (pid,)).fetchone()
        return self._row_to_provider(row) if row else None

    def list_providers(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM providers ORDER BY name ASC").fetchall()
        return [self._row_to_provider(r) for r in rows]

    def toggle_provider(self, pid: str, enabled: bool) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE providers SET enabled = ?, updated_at = ? WHERE id = ?",
                (1 if enabled else 0, utc_now_iso(), pid),
            )
            self._conn.commit()
        return self.get_provider(pid)

    @staticmethod
    def _row_to_provider(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "name": r["name"],
            "api_type": r["api_type"],
            "base_url": r["base_url"],
            "enabled": bool(r["enabled"]),
            "status": r["status"],
            "auth_status": r["auth_status"],
            "requests_ok": r["requests_ok"],
            "requests_fail": r["requests_fail"],
            "rate_limits": r["rate_limits"],
            "last_ok": r["last_ok"],
            "last_fail": r["last_fail"],
            "quota": json.loads(r["quota_json"]) if r["quota_json"] else {},
            "updated_at": r["updated_at"],
        }

    def upsert_model(self, data: dict[str, Any]) -> dict[str, Any]:
        mid = str(data["id"]).strip()
        now = utc_now_iso()
        caps = data.get("capabilities") or ["general"]
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO models (
                    id, provider_id, name, capabilities_json, context_limit,
                    verified, enabled, is_paid, is_default, avg_latency_ms, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    provider_id=excluded.provider_id,
                    name=excluded.name,
                    capabilities_json=excluded.capabilities_json,
                    context_limit=excluded.context_limit,
                    verified=excluded.verified,
                    enabled=excluded.enabled,
                    is_paid=excluded.is_paid,
                    avg_latency_ms=COALESCE(excluded.avg_latency_ms, models.avg_latency_ms),
                    updated_at=excluded.updated_at
                """,
                (
                    mid,
                    str(data["provider_id"]),
                    str(data.get("name") or mid),
                    json.dumps(caps),
                    data.get("context_limit"),
                    1 if data.get("verified", False) else 0,
                    1 if data.get("enabled", True) else 0,
                    1 if data.get("is_paid", False) else 0,
                    1 if data.get("is_default", False) else 0,
                    data.get("avg_latency_ms"),
                    now,
                ),
            )
            self._conn.commit()
        return self.get_model(mid)  # type: ignore[return-value]

    def get_model(self, mid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM models WHERE id = ?", (mid,)).fetchone()
        return self._row_to_model(row) if row else None

    def list_models(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM models ORDER BY is_default DESC, name ASC").fetchall()
        return [self._row_to_model(r) for r in rows]

    def set_default_model(self, mid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT id FROM models WHERE id = ?", (mid,)).fetchone()
            if not row:
                return None
            self._conn.execute("UPDATE models SET is_default = 0")
            self._conn.execute("UPDATE models SET is_default = 1, updated_at = ? WHERE id = ?", (utc_now_iso(), mid))
            self._conn.commit()
        return self.get_model(mid)

    def toggle_model(self, mid: str, enabled: bool) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE models SET enabled = ?, updated_at = ? WHERE id = ?",
                (1 if enabled else 0, utc_now_iso(), mid),
            )
            self._conn.commit()
        return self.get_model(mid)

    @staticmethod
    def _row_to_model(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "provider_id": r["provider_id"],
            "name": r["name"],
            "capabilities": json.loads(r["capabilities_json"]),
            "context_limit": r["context_limit"],
            "verified": bool(r["verified"]),
            "enabled": bool(r["enabled"]),
            "is_paid": bool(r["is_paid"]),
            "is_default": bool(r["is_default"]),
            "avg_latency_ms": r["avg_latency_ms"],
            "success_count": r["success_count"],
            "fail_count": r["fail_count"],
            "tokens_used": r["tokens_used"],
            "updated_at": r["updated_at"],
        }

    def get_routing_rules(self) -> dict[str, Any]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM routing_rules WHERE id = 1").fetchone()
        if not r:
            return {"auto_fallback": True, "fallback_order": [], "category_map": {}, "excluded_providers": []}
        return {
            "auto_fallback": bool(r["auto_fallback"]),
            "fallback_order": json.loads(r["fallback_order_json"]),
            "category_map": json.loads(r["category_map_json"]),
            "excluded_providers": json.loads(r["excluded_providers_json"]),
            "updated_at": r["updated_at"],
        }

    def update_routing_rules(self, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_routing_rules()
        auto_fb = data.get("auto_fallback", cur["auto_fallback"])
        fb_order = data.get("fallback_order", cur["fallback_order"])
        cat_map = data.get("category_map", cur["category_map"])
        excluded = data.get("excluded_providers", cur["excluded_providers"])
        with self._lock:
            self._conn.execute(
                """
                UPDATE routing_rules SET
                    auto_fallback = ?, fallback_order_json = ?, category_map_json = ?,
                    excluded_providers_json = ?, updated_at = ?
                WHERE id = 1
                """,
                (1 if auto_fb else 0, json.dumps(fb_order), json.dumps(cat_map), json.dumps(excluded), utc_now_iso()),
            )
            self._conn.commit()
        return self.get_routing_rules()

    def upsert_agent_policy(self, data: dict[str, Any]) -> dict[str, Any]:
        aid = str(data["agent_id"])
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO agent_model_policies (
                    agent_id, preferred_model, backup_model, auto_route,
                    task_prefs_json, restrictions_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    preferred_model=excluded.preferred_model,
                    backup_model=excluded.backup_model,
                    auto_route=excluded.auto_route,
                    task_prefs_json=excluded.task_prefs_json,
                    restrictions_json=excluded.restrictions_json,
                    updated_at=excluded.updated_at
                """,
                (
                    aid,
                    data.get("preferred_model"),
                    data.get("backup_model"),
                    1 if data.get("auto_route", True) else 0,
                    json.dumps(data.get("task_prefs") or {}),
                    json.dumps(data.get("restrictions") or {}),
                    now,
                ),
            )
            self._conn.commit()
        return self.get_agent_policy(aid)  # type: ignore[return-value]

    def get_agent_policy(self, agent_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM agent_model_policies WHERE agent_id = ?", (agent_id,)).fetchone()
        if not r:
            return None
        return {
            "agent_id": r["agent_id"],
            "preferred_model": r["preferred_model"],
            "backup_model": r["backup_model"],
            "auto_route": bool(r["auto_route"]),
            "task_prefs": json.loads(r["task_prefs_json"]),
            "restrictions": json.loads(r["restrictions_json"]),
            "updated_at": r["updated_at"],
        }

    def list_agent_policies(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM agent_model_policies ORDER BY agent_id ASC").fetchall()
        return [
            {
                "agent_id": r["agent_id"],
                "preferred_model": r["preferred_model"],
                "backup_model": r["backup_model"],
                "auto_route": bool(r["auto_route"]),
                "task_prefs": json.loads(r["task_prefs_json"]),
                "restrictions": json.loads(r["restrictions_json"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def record_model_switch(self, agent_id: str | None, task_id: str | None, from_model: str | None, to_model: str | None, reason: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO model_switches (agent_id, task_id, from_model, to_model, reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                (agent_id, task_id, from_model, to_model, reason, utc_now_iso()),
            )
            self._conn.commit()

    def list_model_switches(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM model_switches ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [
            {
                "id": r["id"],
                "agent_id": r["agent_id"],
                "task_id": r["task_id"],
                "from_model": r["from_model"],
                "to_model": r["to_model"],
                "reason": r["reason"],
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    # --- Products & Version Management (Part 4) ---
    def create_product(self, data: dict[str, Any]) -> dict[str, Any]:
        pid = str(data.get("id") or f"prod-{uuid.uuid4().hex[:10]}")
        now = utc_now_iso()
        version = str(data.get("version") or "1.0.0")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO products (
                    id, name, description, category, status, qa_status, approval_status,
                    archived, current_version, agent_id, task_id, entry_path, archive_path,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    str(data.get("name") or pid),
                    str(data.get("description") or ""),
                    str(data.get("category") or "other"),
                    str(data.get("status") or "draft"),
                    str(data.get("qa_status") or "pending"),
                    str(data.get("approval_status") or "pending"),
                    version,
                    data.get("agent_id"),
                    data.get("task_id"),
                    data.get("entry_path"),
                    data.get("archive_path"),
                    now,
                    now,
                ),
            )
            self._conn.execute(
                """
                INSERT INTO product_versions (
                    product_id, version, entry_path, archive_path, size_bytes,
                    sha256, change_summary, qa_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    version,
                    data.get("entry_path"),
                    data.get("archive_path"),
                    data.get("size_bytes"),
                    data.get("sha256"),
                    str(data.get("change_summary") or "Initial version"),
                    json.dumps(data.get("qa") or {}),
                    now,
                ),
            )
            self._conn.commit()
        return self.get_product(pid)  # type: ignore[return-value]

    def get_product(self, pid: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
            if not r:
                return None
            vers = self._conn.execute(
                "SELECT * FROM product_versions WHERE product_id = ? ORDER BY id DESC", (pid,)
            ).fetchall()
        prod = self._row_to_product(r)
        prod["versions"] = [self._row_to_version(v) for v in vers]
        return prod

    def list_products(self, category: str | None = None, include_archived: bool = False) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_archived:
            clauses.append("archived = 0")
        if category:
            clauses.append("category = ?")
            params.append(category)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM products {where} ORDER BY updated_at DESC", params).fetchall()
        return [self._row_to_product(r) for r in rows]

    def rename_product(self, pid: str, name: str, category: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if category is not None:
                self._conn.execute(
                    "UPDATE products SET name = ?, category = ?, updated_at = ? WHERE id = ?",
                    (name, category, utc_now_iso(), pid),
                )
            else:
                self._conn.execute(
                    "UPDATE products SET name = ?, updated_at = ? WHERE id = ?",
                    (name, utc_now_iso(), pid),
                )
            self._conn.commit()
        return self.get_product(pid)

    def archive_product(self, pid: str, archived: bool = True) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE products SET archived = ?, updated_at = ? WHERE id = ?",
                (1 if archived else 0, utc_now_iso(), pid),
            )
            self._conn.commit()
        return self.get_product(pid)

    def add_product_version(self, pid: str, data: dict[str, Any]) -> dict[str, Any] | None:
        prod = self.get_product(pid)
        if not prod:
            return None
        now = utc_now_iso()
        version = str(data["version"])
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO product_versions (
                    product_id, version, entry_path, archive_path, size_bytes,
                    sha256, change_summary, qa_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    version,
                    data.get("entry_path"),
                    data.get("archive_path"),
                    data.get("size_bytes"),
                    data.get("sha256"),
                    str(data.get("change_summary") or f"Version {version}"),
                    json.dumps(data.get("qa") or {}),
                    now,
                ),
            )
            self._conn.execute(
                """
                UPDATE products SET current_version = ?, entry_path = COALESCE(?, entry_path),
                    archive_path = COALESCE(?, archive_path), updated_at = ?
                WHERE id = ?
                """,
                (version, data.get("entry_path"), data.get("archive_path"), now, pid),
            )
            self._conn.commit()
        return self.get_product(pid)

    def restore_product_version(self, pid: str, target_version: str) -> dict[str, Any] | None:
        """Restore a prior version by recording a new version entry (never overwrites history)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM product_versions WHERE product_id = ? AND version = ? ORDER BY id DESC LIMIT 1",
                (pid, target_version),
            ).fetchone()
            if not row:
                return None
            new_ver = f"{target_version}-restored-{uuid.uuid4().hex[:4]}"
        return self.add_product_version(
            pid,
            {
                "version": new_ver,
                "entry_path": row["entry_path"],
                "archive_path": row["archive_path"],
                "size_bytes": row["size_bytes"],
                "sha256": row["sha256"],
                "change_summary": f"Restored from version {target_version}",
                "qa": json.loads(row["qa_json"]),
            },
        )

    @staticmethod
    def _row_to_product(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "category": r["category"],
            "status": r["status"],
            "qa_status": r["qa_status"],
            "approval_status": r["approval_status"],
            "archived": bool(r["archived"]),
            "current_version": r["current_version"],
            "agent_id": r["agent_id"],
            "task_id": r["task_id"],
            "entry_path": r["entry_path"],
            "archive_path": r["archive_path"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    @staticmethod
    def _row_to_version(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "product_id": r["product_id"],
            "version": r["version"],
            "entry_path": r["entry_path"],
            "archive_path": r["archive_path"],
            "size_bytes": r["size_bytes"],
            "sha256": r["sha256"],
            "change_summary": r["change_summary"],
            "qa": json.loads(r["qa_json"]) if r["qa_json"] else {},
            "created_at": r["created_at"],
        }

"""HTTP/REST + SSE server for Orchestrator Bridge (localhost-bound)."""

from __future__ import annotations

import json
import mimetypes
import re
import threading
import zipfile
from html import escape as html_escape
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__
from .adapter import OrchestratorAdapter, build_adapter
from .config import BridgeConfig
from .router import ROUTING_PROFILES, select_fallback, select_model
from .security import RateLimiter, classify_command, is_origin_allowed, verify_bearer_token
from .self_healing import decide_recovery, detect_stuck_agents
from .storage import BridgeStorage, utc_now_iso
from .studio import decode_upload_content, import_html, import_zip

UI_DIR = Path(__file__).resolve().parent.parent / "ui"
MAX_JSON_BODY_BYTES = 28 * 1024 * 1024
PREVIEW_CSP = ("sandbox allow-scripts; default-src 'self' data: blob:; "
               "script-src 'self' 'unsafe-inline'; connect-src 'none'; object-src 'none'; "
               "base-uri 'self'; form-action 'none'; img-src 'self' data: blob:; "
               "style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
               "media-src 'self' data: blob:; frame-src 'none'")


class BridgeApp:
    """Container holding Bridge config, storage, adapter, and rate limiter."""

    def __init__(self, config: BridgeConfig, adapter: OrchestratorAdapter | None = None) -> None:
        self.config = config
        self.config.ensure_initialized()
        self.storage = BridgeStorage(self.config.db_path)
        self.adapter = adapter or build_adapter(self.config.orchestrator_url)
        self.rate_limiter = RateLimiter(self.config.rate_limit_per_min)
        self.started_at = utc_now_iso()

    def close(self) -> None:
        self.storage.close()


def _make_handler(app: BridgeApp) -> type[BaseHTTPRequestHandler]:
    class BridgeRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Suppress default stderr logging to avoid leaking query/token info.
            return

        def _set_cors(self) -> None:
            origin = self.headers.get("Origin")
            if is_origin_allowed(origin, app.config.allowed_origins):
                self.send_header("Access-Control-Allow-Origin", origin)  # type: ignore[arg-type]
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Last-Event-ID")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self._set_cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def _send_preview_file(self, file_path: Path, base_href: str) -> None:
            """Serve one file inside an opaque-origin preview sandbox."""
            target = file_path.resolve()
            if target.is_dir():
                target = (target / "index.html").resolve()
            if not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "preview_file_not_found"})
                return

            raw = target.read_bytes()
            content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix.lower() in (".html", ".htm"):
                document = raw.decode("utf-8", errors="replace")
                document = re.sub(r"<base\b[^>]*>", "", document, flags=re.IGNORECASE)
                base_tag = f'<base href="{html_escape(base_href, quote=True)}">'
                head_pattern = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
                if head_pattern.search(document):
                    document = head_pattern.sub(lambda match: match.group(0) + base_tag, document, count=1)
                else:
                    document = base_tag + document
                raw = document.encode("utf-8")

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Content-Security-Policy", PREVIEW_CSP)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)


        def _read_json(self) -> dict[str, Any] | None:
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                return None
            if length < 0 or length > MAX_JSON_BODY_BYTES:
                return None
            if length == 0:
                return {}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                return data if isinstance(data, dict) else None
            except (json.JSONDecodeError, UnicodeDecodeError):
                return None

        def _check_auth_and_rate(self) -> bool:
            client_ip = self.client_address[0] if self.client_address else "unknown"
            if not app.rate_limiter.allow(client_ip):
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"ok": False, "error": "rate_limit_exceeded"},
                )
                return False
            if not verify_bearer_token(self.headers.get("Authorization"), app.config.api_token):
                app.storage.record_audit(
                    actor=client_ip,
                    action="auth_check",
                    status="denied",
                    target=self.path,
                )
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"ok": False, "error": "unauthorized"},
                )
                return False
            return True

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self._set_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            # Public health endpoint (non-sensitive only)
            if path == "/api/v1/health":
                backend_health = app.adapter.health()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "version": __version__,
                        "started_at": app.started_at,
                        "timestamp": utc_now_iso(),
                        "orchestrator": backend_health,
                    },
                )
                return

            # Mobile-first Control Center UI (static shell, contains zero secrets)
            if path in ("/", "/index.html", "/ui", "/ui/", "/ui/index.html"):
                self._serve_file(UI_DIR / "index.html", "text/html; charset=utf-8")
                return
            if path in ("/styles.css", "/ui/styles.css"):
                self._serve_file(UI_DIR / "styles.css", "text/css; charset=utf-8")
                return
            if path in ("/app.js", "/ui/app.js"):
                self._serve_file(UI_DIR / "app.js", "application/javascript; charset=utf-8")
                return

            if path in ("/studio-validation.js", "/ui/studio-validation.js"):
                self._serve_file(UI_DIR / "studio-validation.js", "application/javascript; charset=utf-8")
                return

            # Sandboxed artifact preview. The iframe gets an opaque origin and no network/API access.
            if path.startswith("/preview/"):
                parts = [part for part in unquote(path.removeprefix("/preview/")).split("/") if part]
                if not parts:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "artifact_id_required"})
                    return
                art_id, *asset_parts = parts
                art = app.storage.get_artifact(art_id)
                if not art or not art.get("verified"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "artifact_not_verified_or_missing"})
                    return
                entry_path = Path(art["path"]).resolve()
                root = entry_path.parent
                target = entry_path if not asset_parts else root.joinpath(*asset_parts).resolve()
                if not target.is_relative_to(root):
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "preview_path_forbidden"})
                    return
                base_href = f"/preview/{quote(art_id, safe='')}/"
                self._send_preview_file(target, base_href)
                return

            # Sandboxed Studio preview. Relative ZIP assets are served from that product version.
            if path.startswith("/studio/preview/"):
                parts = [part for part in unquote(path.removeprefix("/studio/preview/")).split("/") if part]
                if not parts:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_id_required"})
                    return
                pid, *tail = parts
                prod = app.storage.get_product(pid)
                if not prod:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_not_found"})
                    return

                versions = prod.get("versions", [])
                selected_version = str(prod.get("current_version") or "")
                entry_path = prod.get("entry_path")
                if tail:
                    matched = next((v for v in versions if str(v["version"]) == tail[0]), None)
                    if matched:
                        selected_version = str(matched["version"])
                        entry_path = matched.get("entry_path")
                        tail = tail[1:]

                if not entry_path or not selected_version:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_entry_missing"})
                    return

                version_root = (app.config.data_dir / "studio" / pid / selected_version).resolve()
                entry_file = Path(entry_path).resolve()
                if not entry_file.is_relative_to(version_root):
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "product_path_forbidden"})
                    return

                target = entry_file if not tail else version_root.joinpath(*tail).resolve()
                if not target.is_relative_to(version_root):
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "preview_path_forbidden"})
                    return
                base_dir = entry_file.parent.relative_to(version_root)
                base_suffix = "" if str(base_dir) == "." else quote(base_dir.as_posix(), safe="/") + "/"
                base_href = f"/studio/preview/{quote(pid, safe='')}/{quote(selected_version, safe='')}/{base_suffix}"
                self._send_preview_file(target, base_href)
                return

            if not self._check_auth_and_rate():
                return

            if path == "/api/v1/agents":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "agents": app.storage.list_agents()},
                )
                return

            if path.startswith("/api/v1/agents/"):
                agent_id = path.removeprefix("/api/v1/agents/")
                agent = app.storage.get_agent(agent_id)
                if not agent:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "agent_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "agent": agent})
                return

            if path == "/api/v1/tasks":
                status_filter = qs.get("status", [None])[0]
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "tasks": app.storage.list_tasks(status=status_filter)},
                )
                return

            if path.startswith("/api/v1/tasks/"):
                task_id = path.removeprefix("/api/v1/tasks/")
                task = app.storage.get_task(task_id)
                if not task:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "task_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "task": task})
                return

            if path == "/api/v1/events":
                since_raw = qs.get("since", [self.headers.get("Last-Event-ID", "0")])[0]
                try:
                    since_seq = int(since_raw)
                except ValueError:
                    since_seq = 0
                events = app.storage.list_events_since(since_seq=since_seq)
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "events": events, "last_seq": events[-1]["seq"] if events else since_seq},
                )
                return

            if path == "/api/v1/timeline":
                events = app.storage.list_events_filtered(
                    agent_id=qs.get("agent_id", [None])[0],
                    task_id=qs.get("task_id", [None])[0],
                    event_type=qs.get("type", [None])[0],
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "events": events})
                return

            if path == "/api/v1/events/stream":
                self._handle_sse(qs)
                return

            if path == "/api/v1/artifacts":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "artifacts": app.storage.list_artifacts()},
                )
                return

            if path.startswith("/api/v1/artifacts/") and path.endswith("/download"):
                art_id = path.removeprefix("/api/v1/artifacts/").removesuffix("/download").strip("/")
                art = app.storage.get_artifact(art_id)
                if not art or not art.get("verified") or not Path(art["path"]).is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "artifact_not_available"})
                    return
                fp = Path(art["path"])
                raw = fp.read_bytes()
                self.send_response(HTTPStatus.OK)
                self._set_cors()
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fp.name}"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/v1/audit":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "audit": app.storage.list_audit()},
                )
                return

            if path == "/api/v1/recoveries":
                self._send_json(HTTPStatus.OK, {"ok": True, "recoveries": app.storage.list_recoveries()})
                return

            if path == "/api/v1/stuck":
                try:
                    threshold = int(qs.get("threshold", ["300"])[0])
                except ValueError:
                    threshold = 300
                stuck = detect_stuck_agents(app.storage.list_agents(), inactivity_threshold_sec=threshold)
                self._send_json(HTTPStatus.OK, {"ok": True, "stuck_agents": stuck})
                return

            if path == "/api/v1/decisions":
                self._send_json(HTTPStatus.OK, {"ok": True, "decisions": app.storage.list_decisions()})
                return

            if path == "/api/v1/alerts":
                self._send_json(HTTPStatus.OK, {"ok": True, "alerts": app.storage.list_alerts()})
                return

            if path == "/api/v1/providers":
                self._send_json(HTTPStatus.OK, {"ok": True, "providers": app.storage.list_providers()})
                return

            if path == "/api/v1/models":
                self._send_json(HTTPStatus.OK, {"ok": True, "models": app.storage.list_models(), "profiles": ROUTING_PROFILES})
                return

            if path == "/api/v1/routing/rules":
                self._send_json(HTTPStatus.OK, {"ok": True, "rules": app.storage.get_routing_rules()})
                return

            if path == "/api/v1/routing/switches":
                self._send_json(HTTPStatus.OK, {"ok": True, "switches": app.storage.list_model_switches()})
                return

            if path == "/api/v1/agent-policies":
                self._send_json(HTTPStatus.OK, {"ok": True, "policies": app.storage.list_agent_policies()})
                return

            if path == "/api/v1/products":
                cat = qs.get("category", [None])[0]
                inc_arch = qs.get("archived", ["0"])[0] in ("1", "true", "yes")
                self._send_json(HTTPStatus.OK, {"ok": True, "products": app.storage.list_products(category=cat, include_archived=inc_arch)})
                return

            if path.startswith("/api/v1/products/") and path.endswith("/download"):
                pid = path.removeprefix("/api/v1/products/").removesuffix("/download").strip("/")
                prod = app.storage.get_product(pid)
                dl_path = (prod.get("archive_path") or prod.get("entry_path")) if prod else None
                if not dl_path or not Path(dl_path).is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_download_unavailable"})
                    return
                fp = Path(dl_path)
                raw = fp.read_bytes()
                self.send_response(HTTPStatus.OK)
                self._set_cors()
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fp.name}"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path.startswith("/api/v1/products/"):
                pid = path.removeprefix("/api/v1/products/").strip("/")
                prod = app.storage.get_product(pid)
                if not prod:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "product": prod})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})

        def _serve_file(self, file_path: Path, content_type: str) -> None:
            if not file_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "ui_file_missing"})
                return
            raw = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def _handle_sse(self, qs: dict[str, list[str]]) -> None:
            since_raw = self.headers.get("Last-Event-ID") or qs.get("since", ["0"])[0]
            try:
                last_seq = int(since_raw)
            except ValueError:
                last_seq = 0

            self.send_response(HTTPStatus.OK)
            self._set_cors()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            try:
                # Replay any missed events first.
                for evt in app.storage.list_events_since(since_seq=last_seq):
                    frame = f"id: {evt['seq']}\nevent: {evt['type']}\ndata: {json.dumps(evt)}\n\n"
                    self.wfile.write(frame.encode("utf-8"))
                    last_seq = evt["seq"]
                # Send one heartbeat comment and close cleanly in short-lived clients
                self.wfile.write(f": heartbeat {utc_now_iso()}\n\n".encode("utf-8"))
                self.wfile.flush()
            except OSError:
                return

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if not self._check_auth_and_rate():
                return

            body = self._read_json()
            if body is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json"})
                return

            actor = self.client_address[0] if self.client_address else "unknown"

            if path == "/api/v1/agents":
                agent = app.storage.upsert_agent(body)
                app.storage.record_audit(actor=actor, action="register_agent", status="ok", target=agent["id"])
                app.storage.publish_event(
                    {"type": "agent.registered", "agent_id": agent["id"], "payload": {"status": agent["status"]}}
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "agent": agent})
                return

            if path == "/api/v1/tasks":
                if not body.get("title"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "title_required"})
                    return
                task, created = app.storage.register_task(body)
                if created:
                    app.storage.record_audit(actor=actor, action="register_task", status="ok", target=task["id"])
                    app.storage.publish_event(
                        {
                            "type": "task.registered",
                            "agent_id": task.get("agent_id"),
                            "task_id": task["id"],
                            "payload": {"status": task["status"], "title": task["title"]},
                        }
                    )
                self._send_json(
                    HTTPStatus.CREATED if created else HTTPStatus.OK,
                    {"ok": True, "task": task, "created": created},
                )
                return

            if path == "/api/v1/events":
                evt, created = app.storage.publish_event(body)
                self._send_json(
                    HTTPStatus.CREATED if created else HTTPStatus.OK,
                    {"ok": True, "event": evt, "created": created},
                )
                return

            if path == "/api/v1/events/ack":
                ref = body.get("seq") if body.get("seq") is not None else body.get("event_id")
                if ref is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "seq_or_event_id_required"})
                    return
                updated = app.storage.ack_event(ref)
                self._send_json(HTTPStatus.OK, {"ok": True, "acked": updated})
                return

            if path == "/api/v1/artifacts":
                if not body.get("path"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "path_required"})
                    return
                art = app.storage.register_artifact(body)
                app.storage.record_audit(actor=actor, action="register_artifact", status="ok", target=art["id"])
                self._send_json(HTTPStatus.CREATED, {"ok": True, "artifact": art})
                return

            if path == "/api/v1/commands":
                command = str(body.get("command") or "")
                allowed, reason = classify_command(command)
                if not allowed:
                    app.storage.record_audit(
                        actor=actor,
                        action=f"command:{command}",
                        status="denied",
                        details={"reason": reason},
                    )
                    status_code = (
                        HTTPStatus.FORBIDDEN
                        if reason == "explicit_approval_required"
                        else HTTPStatus.BAD_REQUEST
                    )
                    self._send_json(HTTPStatus.FORBIDDEN if status_code == HTTPStatus.FORBIDDEN else HTTPStatus.BAD_REQUEST, {"ok": False, "error": reason})
                    return

                result = app.adapter.execute_command(command, body.get("payload") or {})
                app.storage.record_audit(
                    actor=actor,
                    action=f"command:{command}",
                    status="ok",
                    details={"adapter": app.adapter.name},
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "result": result})
                return

            if path.startswith("/api/v1/tasks/") and path.endswith("/control"):
                task_id = path.removeprefix("/api/v1/tasks/").removesuffix("/control").strip("/")
                task = app.storage.get_task(task_id)
                if not task:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "task_not_found"})
                    return
                action = str(body.get("action") or "").lower()
                updates: dict[str, Any] = {}
                if action in ("start", "resume", "retry"):
                    updates["status"] = "running"
                elif action == "pause":
                    updates["status"] = "paused"
                elif action == "cancel":
                    updates["status"] = "cancelled"
                elif action == "complete":
                    updates["status"] = "completed"
                    updates["progress"] = 100.0
                elif action == "set_priority":
                    updates["priority"] = str(body.get("priority") or "normal")
                elif action == "switch_model":
                    updates["model"] = body.get("model")
                    updates["provider"] = body.get("provider")
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "unsupported_control_action"})
                    return
                updated = app.storage.update_task(task_id, **updates)
                app.storage.record_audit(actor=actor, action=f"task_control:{action}", status="ok", target=task_id, details=updates)
                app.storage.publish_event(
                    {"type": f"task.{action}", "agent_id": task.get("agent_id"), "task_id": task_id, "payload": updates}
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "task": updated})
                return

            if path == "/api/v1/recoveries/diagnose":
                err_msg = str(body.get("error_message") or "")
                attempt_count = int(body.get("attempt_count") or 0)
                plan = decide_recovery(
                    error_message=err_msg,
                    attempt_count=attempt_count,
                    fallback_providers=body.get("fallback_providers") or [],
                    current_provider=body.get("current_provider"),
                )
                rec = app.storage.record_recovery(
                    category=plan["category"],
                    action=plan["action"],
                    status="retry_scheduled" if plan["should_retry"] else "stopped",
                    agent_id=body.get("agent_id"),
                    task_id=body.get("task_id"),
                    attempt_number=attempt_count + 1,
                    error_message=err_msg,
                    details=plan,
                )
                if not plan["should_retry"]:
                    app.storage.create_alert(
                        title=f"Recovery stopped: {plan['category']}",
                        message=plan["reason"],
                        severity="warning",
                        dedup_key=f"rec-stop:{body.get('task_id')}:{plan['category']}",
                        agent_id=body.get("agent_id"),
                        task_id=body.get("task_id"),
                    )
                self._send_json(HTTPStatus.OK, {"ok": True, "plan": plan, "recovery": rec})
                return

            if path == "/api/v1/decisions":
                if not body.get("summary"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "summary_required"})
                    return
                dec = app.storage.record_decision(body)
                self._send_json(HTTPStatus.CREATED, {"ok": True, "decision": dec})
                return

            if path == "/api/v1/alerts":
                if not body.get("title") or not body.get("message"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "title_and_message_required"})
                    return
                alert, created = app.storage.create_alert(
                    title=str(body["title"]),
                    message=str(body["message"]),
                    severity=str(body.get("severity") or "info"),
                    dedup_key=body.get("dedup_key"),
                    agent_id=body.get("agent_id"),
                    task_id=body.get("task_id"),
                )
                self._send_json(HTTPStatus.CREATED if created else HTTPStatus.OK, {"ok": True, "alert": alert, "created": created})
                return

            if path == "/api/v1/alerts/ack":
                aid = body.get("id")
                if aid is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "id_required"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "acked": app.storage.ack_alert(int(aid))})
                return

            if path == "/api/v1/providers":
                if not body.get("name") and not body.get("id"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "provider_name_or_id_required"})
                    return
                p = app.storage.upsert_provider(body)
                app.storage.record_audit(actor=actor, action="upsert_provider", status="ok", target=p["id"])
                self._send_json(HTTPStatus.OK, {"ok": True, "provider": p})
                return

            if path.startswith("/api/v1/providers/") and path.endswith("/toggle"):
                pid = path.removeprefix("/api/v1/providers/").removesuffix("/toggle").strip("/")
                p = app.storage.toggle_provider(pid, bool(body.get("enabled", True)))
                if not p:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "provider_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "provider": p})
                return

            if path == "/api/v1/models":
                if not body.get("id") or not body.get("provider_id"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "id_and_provider_id_required"})
                    return
                if not app.storage.get_provider(str(body["provider_id"])):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "provider_not_configured"})
                    return
                m = app.storage.upsert_model(body)
                app.storage.record_audit(actor=actor, action="upsert_model", status="ok", target=m["id"])
                self._send_json(HTTPStatus.OK, {"ok": True, "model": m})
                return

            if path.startswith("/api/v1/models/") and path.endswith("/default"):
                mid = path.removeprefix("/api/v1/models/").removesuffix("/default").strip("/")
                m = app.storage.set_default_model(mid)
                if not m:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "model_not_found"})
                    return
                app.storage.record_audit(actor=actor, action="set_default_model", status="ok", target=mid)
                self._send_json(HTTPStatus.OK, {"ok": True, "model": m})
                return

            if path.startswith("/api/v1/models/") and path.endswith("/toggle"):
                mid = path.removeprefix("/api/v1/models/").removesuffix("/toggle").strip("/")
                m = app.storage.toggle_model(mid, bool(body.get("enabled", True)))
                if not m:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "model_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "model": m})
                return

            if path == "/api/v1/routing/rules":
                rules = app.storage.update_routing_rules(body)
                app.storage.record_audit(actor=actor, action="update_routing_rules", status="ok")
                self._send_json(HTTPStatus.OK, {"ok": True, "rules": rules})
                return

            if path == "/api/v1/routing/select":
                policy = app.storage.get_agent_policy(str(body["agent_id"])) if body.get("agent_id") else None
                res = select_model(
                    providers=app.storage.list_providers(),
                    models=app.storage.list_models(),
                    task_type=str(body.get("task_type") or "default"),
                    agent_policy=policy,
                    rules=app.storage.get_routing_rules(),
                    allow_paid=bool(body.get("allow_paid", False)),
                )
                self._send_json(HTTPStatus.OK, {"ok": True, **res})
                return

            if path == "/api/v1/routing/fallback":
                failed_id = str(body.get("failed_model_id") or "")
                failure_type = str(body.get("failure_type") or "service_failure")
                policy = app.storage.get_agent_policy(str(body["agent_id"])) if body.get("agent_id") else None
                res = select_fallback(
                    providers=app.storage.list_providers(),
                    models=app.storage.list_models(),
                    failed_model_id=failed_id,
                    failure_type=failure_type,
                    agent_policy=policy,
                    rules=app.storage.get_routing_rules(),
                    allow_paid=bool(body.get("allow_paid", False)),
                )
                if res.get("selected"):
                    app.storage.record_model_switch(
                        agent_id=body.get("agent_id"),
                        task_id=body.get("task_id"),
                        from_model=failed_id,
                        to_model=res["selected"]["id"],
                        reason=res["reason"],
                    )
                self._send_json(HTTPStatus.OK, {"ok": True, **res})
                return

            if path == "/api/v1/agent-policies":
                if not body.get("agent_id"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "agent_id_required"})
                    return
                pol = app.storage.upsert_agent_policy(body)
                self._send_json(HTTPStatus.OK, {"ok": True, "policy": pol})
                return

            if path == "/api/v1/products":
                prod = app.storage.create_product(body)
                app.storage.record_audit(actor=actor, action="create_product", status="ok", target=prod["id"])
                self._send_json(HTTPStatus.CREATED, {"ok": True, "product": prod})
                return

            if path == "/api/v1/studio/import":
                kind = str(body.get("kind") or "html").lower()
                name = str(body.get("name") or "Imported Product")
                category = str(body.get("category") or "websites")
                pid = str(body.get("product_id") or "")
                version = str(body.get("version") or "1.0.0")
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", version) or ".." in version:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_product_version"})
                    return
                if pid and not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", pid):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_product_id"})
                    return
                try:
                    raw = decode_upload_content(body)
                    studio_root = app.config.data_dir / "studio"
                    import uuid as _uuid
                    target_pid = pid or f"prod-{_uuid.uuid4().hex[:10]}"
                    if kind == "zip":
                        info = import_zip(studio_root, target_pid, version, raw)
                    else:
                        info = import_html(studio_root, target_pid, version, str(body.get("filename") or "index.html"), raw)
                except zipfile.BadZipFile:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_zip_archive"})
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    return
                if pid and app.storage.get_product(pid):
                    prod = app.storage.add_product_version(pid, {"version": version, "change_summary": body.get("change_summary") or f"Imported {kind}", **info})
                else:
                    prod = app.storage.create_product({"id": target_pid, "name": name, "category": category, "version": version, "agent_id": body.get("agent_id"), "task_id": body.get("task_id"), **info})
                app.storage.record_audit(actor=actor, action=f"studio_import:{kind}", status="ok", target=target_pid)
                self._send_json(HTTPStatus.CREATED, {"ok": True, "product": prod, "imported_files": info["files"]})
                return

            if path.startswith("/api/v1/products/") and path.endswith("/rename"):
                pid = path.removeprefix("/api/v1/products/").removesuffix("/rename").strip("/")
                if not body.get("name"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "name_required"})
                    return
                prod = app.storage.rename_product(pid, str(body["name"]), body.get("category"))
                if not prod:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "product": prod})
                return

            if path.startswith("/api/v1/products/") and path.endswith("/archive"):
                pid = path.removeprefix("/api/v1/products/").removesuffix("/archive").strip("/")
                prod = app.storage.archive_product(pid, bool(body.get("archived", True)))
                if not prod:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "product_not_found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "product": prod})
                return

            if path.startswith("/api/v1/products/") and path.endswith("/restore"):
                pid = path.removeprefix("/api/v1/products/").removesuffix("/restore").strip("/")
                if not body.get("version"):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "version_required"})
                    return
                prod = app.storage.restore_product_version(pid, str(body["version"]))
                if not prod:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "version_not_found"})
                    return
                app.storage.record_audit(actor=actor, action="restore_product_version", status="ok", target=pid, details={"version": body["version"]})
                self._send_json(HTTPStatus.OK, {"ok": True, "product": prod})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})

    return BridgeRequestHandler


def create_server(app: BridgeApp) -> ThreadingHTTPServer:
    handler = _make_handler(app)
    return ThreadingHTTPServer((app.config.host, app.config.port), handler)


def run_server(config: BridgeConfig | None = None) -> None:
    cfg = config or BridgeConfig.from_env()
    app = BridgeApp(cfg)
    server = create_server(app)
    try:
        print(f"Orchestrator Bridge listening on http://{cfg.host}:{cfg.port} (adapter={app.adapter.name})")
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.close()

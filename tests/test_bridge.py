"""Automated integration tests for Part 1 Orchestrator Bridge."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from bridge.config import BridgeConfig
from bridge.server import BridgeApp, create_server
from bridge.storage import BridgeStorage


class TestOrchestratorBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = BridgeConfig(
            host="127.0.0.1",
            port=0,
            data_dir=self.root / "data",
            db_path=self.root / "data" / "bridge.db",
            token_file=self.root / "data" / "bridge.token",
        )
        self.app = BridgeApp(self.cfg)
        self.server = create_server(self.app)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.token = self.cfg.api_token
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.app.close()
        self.tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        auth: bool = True,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict | str]:
        hdrs = dict(headers or {})
        if auth:
            hdrs["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
                try:
                    return resp.status, json.loads(raw)
                except json.JSONDecodeError:
                    return resp.status, raw
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                return err.code, json.loads(raw)
            except json.JSONDecodeError:
                return err.code, raw

    def test_01_health_and_adapter_detection(self) -> None:
        status, data = self._req("GET", "/api/v1/health", auth=False)
        self.assertEqual(status, 200)
        assert isinstance(data, dict)
        self.assertTrue(data["ok"])
        self.assertEqual(data["orchestrator"]["adapter"], "local-stub")

    def test_02_agent_and_task_registration_and_idempotency(self) -> None:
        s, a = self._req("POST", "/api/v1/agents", {"id": "agt-test-1", "name": "Test Agent", "status": "idle"})
        self.assertEqual(s, 200)
        assert isinstance(a, dict)
        self.assertEqual(a["agent"]["id"], "agt-test-1")

        s, t1 = self._req(
            "POST",
            "/api/v1/tasks",
            {"title": "Verify bridge", "agent_id": "agt-test-1", "idempotency_key": "idem-1"},
        )
        self.assertEqual(s, 201)
        assert isinstance(t1, dict)
        self.assertTrue(t1["created"])

        s, t2 = self._req(
            "POST",
            "/api/v1/tasks",
            {"title": "Verify bridge", "agent_id": "agt-test-1", "idempotency_key": "idem-1"},
        )
        self.assertEqual(s, 200)
        assert isinstance(t2, dict)
        self.assertFalse(t2["created"])
        self.assertEqual(t1["task"]["id"], t2["task"]["id"])

    def test_03_events_dedup_replay_and_ack(self) -> None:
        s, e1 = self._req("POST", "/api/v1/events", {"event_id": "evt-fixed-1", "type": "custom.test"})
        self.assertEqual(s, 201)
        assert isinstance(e1, dict)
        seq = e1["event"]["seq"]

        s, e2 = self._req("POST", "/api/v1/events", {"event_id": "evt-fixed-1", "type": "custom.test"})
        self.assertEqual(s, 200)
        assert isinstance(e2, dict)
        self.assertFalse(e2["created"])
        self.assertEqual(e2["event"]["seq"], seq)

        s, ack = self._req("POST", "/api/v1/events/ack", {"seq": seq})
        self.assertEqual(s, 200)
        assert isinstance(ack, dict)
        self.assertTrue(ack["acked"])

        # Replay via REST
        s, replay = self._req("GET", f"/api/v1/events?since={seq - 1}")
        self.assertEqual(s, 200)
        assert isinstance(replay, dict)
        self.assertEqual(len(replay["events"]), 1)
        self.assertTrue(replay["events"][0]["acked"])

        # Replay via SSE with Last-Event-ID
        s, sse = self._req("GET", "/api/v1/events/stream", headers={"Last-Event-ID": str(seq - 1)})
        self.assertEqual(s, 200)
        assert isinstance(sse, str)
        self.assertIn("evt-fixed-1", sse)
        self.assertIn(": heartbeat", sse)

    def test_04_command_authorization_and_unauth_rejection(self) -> None:
        s, _ = self._req("GET", "/api/v1/agents", auth=False)
        self.assertEqual(s, 401)

        s, ok_cmd = self._req("POST", "/api/v1/commands", {"command": "ping"})
        self.assertEqual(s, 200)
        assert isinstance(ok_cmd, dict)
        self.assertTrue(ok_cmd["ok"])

        s, blocked = self._req("POST", "/api/v1/commands", {"command": "deploy"})
        self.assertEqual(s, 403)
        assert isinstance(blocked, dict)
        self.assertEqual(blocked["error"], "explicit_approval_required")

        s, unknown = self._req("POST", "/api/v1/commands", {"command": "rm_rf"})
        self.assertEqual(s, 400)
        assert isinstance(unknown, dict)
        self.assertEqual(unknown["error"], "command_not_in_allowlist")

    def test_05_artifact_verification(self) -> None:
        real_file = self.root / "output.txt"
        real_file.write_text("hello bridge", encoding="utf-8")

        s, a1 = self._req("POST", "/api/v1/artifacts", {"type": "text", "path": str(real_file)})
        self.assertEqual(s, 201)
        assert isinstance(a1, dict)
        self.assertTrue(a1["artifact"]["verified"])
        self.assertIsNotNone(a1["artifact"]["sha256"])

        s, a2 = self._req("POST", "/api/v1/artifacts", {"type": "text", "path": str(self.root / "missing.txt")})
        self.assertEqual(s, 201)
        assert isinstance(a2, dict)
        self.assertFalse(a2["artifact"]["verified"])

    def test_06_persistence_backup_and_restore(self) -> None:
        self._req("POST", "/api/v1/agents", {"id": "agt-persist", "name": "Persist Agent", "status": "ready"})
        bak_path = self.root / "backup.db"
        self.app.storage.backup(bak_path)
        self.assertTrue(bak_path.exists())

        restored_db = self.root / "restored.db"
        restored = BridgeStorage(restored_db)
        try:
            restored.restore(bak_path)
            agent = restored.get_agent("agt-persist")
            self.assertIsNotNone(agent)
            assert agent is not None
            self.assertEqual(agent["name"], "Persist Agent")
        finally:
            restored.close()


    def test_07_studio_preview_runs_scripts_in_sandbox_and_serves_zip_assets(self) -> None:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "index.html",
                "<!doctype html><html><head><script>window.previewWorks = true;</script></head>"
                "<body><img src='assets/mark.svg'></body></html>",
            )
            zf.writestr("assets/app.js", "window.assetLoaded = true;")
            zf.writestr("assets/mark.svg", "<svg xmlns='http://www.w3.org/2000/svg'></svg>")

        payload = {
            "kind": "zip",
            "name": "Preview fixture",
            "category": "websites",
            "version": "1.0.0",
            "filename": "fixture.zip",
            "content_base64": base64.b64encode(archive.getvalue()).decode("ascii"),
        }
        status, imported = self._req("POST", "/api/v1/studio/import", payload)
        self.assertEqual(status, 201)
        assert isinstance(imported, dict)
        product_id = imported["product"]["id"]

        preview_url = f"{self.base}/studio/preview/{product_id}/1.0.0/"
        with urllib.request.urlopen(preview_url, timeout=5.0) as response:
            document = response.read().decode("utf-8")
            csp = response.headers.get("Content-Security-Policy", "")
        self.assertIn("sandbox allow-scripts", csp)
        self.assertIn("connect-src 'none'", csp)
        self.assertIn(f'<base href="/studio/preview/{product_id}/1.0.0/">', document)
        self.assertIn("window.previewWorks = true", document)

        status, asset = self._req("GET", f"/studio/preview/{product_id}/1.0.0/assets/app.js", auth=False)
        self.assertEqual(status, 200)
        self.assertIsInstance(asset, str)
        self.assertIn("window.assetLoaded = true", asset)

    def test_08_studio_upload_accepts_payloads_larger_than_one_megabyte(self) -> None:
        large_markup = "<!doctype html><html><body>" + ("x" * (1024 * 1024 + 100)) + "</body></html>"
        status, imported = self._req(
            "POST",
            "/api/v1/studio/import",
            {
                "kind": "html",
                "name": "Large import fixture",
                "category": "websites",
                "version": "1.0.0",
                "content": large_markup,
            },
        )
        self.assertEqual(status, 201)
        assert isinstance(imported, dict)
        self.assertTrue(imported["ok"])

    def test_09_studio_rejects_path_traversal_product_ids(self) -> None:
        status, result = self._req(
            "POST",
            "/api/v1/studio/import",
            {
                "kind": "html",
                "name": "Unsafe path",
                "product_id": "../outside",
                "version": "1.0.0",
                "content": "<h1>no</h1>",
            },
        )
        self.assertEqual(status, 400)
        assert isinstance(result, dict)
        self.assertEqual(result["error"], "invalid_product_id")

if __name__ == "__main__":
    unittest.main()

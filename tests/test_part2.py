"""End-to-end tests for Part 2 AI Company Live Control Center."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bridge.config import BridgeConfig
from bridge.server import BridgeApp, create_server


class TestPart2ControlCenter(unittest.TestCase):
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

    def _req(self, method: str, path: str, body: dict | None = None, auth: bool = True) -> tuple[int, dict | str, dict[str, str]]:
        hdrs: dict[str, str] = {}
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
                    return resp.status, json.loads(raw), dict(resp.headers)
                except json.JSONDecodeError:
                    return resp.status, raw, dict(resp.headers)
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                return err.code, json.loads(raw), dict(err.headers)
            except json.JSONDecodeError:
                return err.code, raw, dict(err.headers)

    def test_01_ui_shell_served(self) -> None:
        s, body, _ = self._req("GET", "/", auth=False)
        self.assertEqual(s, 200)
        assert isinstance(body, str)
        self.assertIn("AI Company Command Center", body)
        self.assertIn('href="./styles.css"', body)
        self.assertIn('src="./app.js"', body)

        s, css, _ = self._req("GET", "/styles.css", auth=False)
        self.assertEqual(s, 200)
        self.assertIn("--accent", css)

        s, js, _ = self._req("GET", "/app.js", auth=False)
        self.assertEqual(s, 200)
        self.assertIn("sessionStorage", js)

        s, validator, _ = self._req("GET", "/studio-validation.js", auth=False)
        self.assertEqual(s, 200)
        self.assertIn("isHtmlDocument", validator)

    def test_02_task_controls_lifecycle(self) -> None:
        self._req("POST", "/api/v1/agents", {"id": "agt-1", "name": "Builder", "status": "running"})
        _, created, _ = self._req("POST", "/api/v1/tasks", {"title": "Build Landing Page", "agent_id": "agt-1"})
        assert isinstance(created, dict)
        tid = created["task"]["id"]

        for action, expected in (("pause", "paused"), ("resume", "running"), ("retry", "running"), ("cancel", "cancelled")):
            s, r, _ = self._req("POST", f"/api/v1/tasks/{tid}/control", {"action": action})
            self.assertEqual(s, 200)
            assert isinstance(r, dict)
            self.assertEqual(r["task"]["status"], expected)

        s, r, _ = self._req("POST", f"/api/v1/tasks/{tid}/control", {"action": "set_priority", "priority": "high"})
        self.assertEqual(s, 200)
        assert isinstance(r, dict)
        self.assertEqual(r["task"]["priority"], "high")

        s, r, _ = self._req("POST", f"/api/v1/tasks/{tid}/control", {"action": "switch_model", "model": "gemini-flash", "provider": "google"})
        self.assertEqual(s, 200)
        assert isinstance(r, dict)
        self.assertEqual(r["task"]["provider"], "google")

    def test_03_self_healing_and_loop_detection(self) -> None:
        s, r, _ = self._req(
            "POST",
            "/api/v1/recoveries/diagnose",
            {
                "task_id": "t-1",
                "error_message": "HTTP 429 rate limit exceeded",
                "attempt_count": 0,
                "current_provider": "openai",
                "fallback_providers": ["openai", "google"],
            },
        )
        self.assertEqual(s, 200)
        assert isinstance(r, dict)
        self.assertTrue(r["plan"]["should_retry"])
        self.assertEqual(r["plan"]["category"], "rate_limit")
        self.assertEqual(r["plan"]["next_provider"], "google")

        # Loop detection at max_retries
        s, r2, _ = self._req(
            "POST",
            "/api/v1/recoveries/diagnose",
            {"task_id": "t-1", "error_message": "HTTP 429 rate limit", "attempt_count": 3},
        )
        self.assertEqual(s, 200)
        assert isinstance(r2, dict)
        self.assertFalse(r2["plan"]["should_retry"])
        self.assertEqual(r2["plan"]["action"], "stop_loop_detected")

    def test_04_stuck_agent_detection(self) -> None:
        stale_hb = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
        self._req("POST", "/api/v1/agents", {"id": "agt-stale", "name": "StuckBot", "status": "running", "last_heartbeat": stale_hb})
        s, r, _ = self._req("GET", "/api/v1/stuck?threshold=300")
        self.assertEqual(s, 200)
        assert isinstance(r, dict)
        ids = [x["agent_id"] for x in r["stuck_agents"]]
        self.assertIn("agt-stale", ids)

    def test_05_sandboxed_preview_and_download(self) -> None:
        html_file = self.root / "demo.html"
        html_file.write_text("<h1>Live Preview</h1>", encoding="utf-8")
        _, reg, _ = self._req("POST", "/api/v1/artifacts", {"type": "html", "path": str(html_file)})
        assert isinstance(reg, dict)
        art_id = reg["artifact"]["id"]

        s, body, hdrs = self._req("GET", f"/preview/{art_id}", auth=False)
        self.assertEqual(s, 200)
        assert isinstance(body, str)
        self.assertIn("Live Preview", body)
        self.assertIn("sandbox", hdrs.get("Content-Security-Policy", ""))

        s, dl, _ = self._req("GET", f"/api/v1/artifacts/{art_id}/download")
        self.assertEqual(s, 200)
        assert isinstance(dl, str)
        self.assertIn("Live Preview", dl)

    def test_06_decisions_alerts_dedup_and_timeline(self) -> None:
        s, d, _ = self._req("POST", "/api/v1/decisions", {"summary": "Switch to fallback provider", "rationale": "429 error"})
        self.assertEqual(s, 201)
        assert isinstance(d, dict)

        s, a1, _ = self._req("POST", "/api/v1/alerts", {"title": "Fail", "message": "boom", "severity": "critical", "dedup_key": "k-1"})
        self.assertEqual(s, 201)
        s, a2, _ = self._req("POST", "/api/v1/alerts", {"title": "Fail", "message": "boom", "severity": "critical", "dedup_key": "k-1"})
        self.assertEqual(s, 200)
        assert isinstance(a2, dict)
        self.assertFalse(a2["created"])

        s, tl, _ = self._req("GET", "/api/v1/timeline")
        self.assertEqual(s, 200)
        assert isinstance(tl, dict)
        self.assertIn("events", tl)


if __name__ == "__main__":
    unittest.main()

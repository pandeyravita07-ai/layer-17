"""Automated tests for Part 3 Model & Provider Control Center."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from bridge.config import BridgeConfig
from bridge.server import BridgeApp, create_server


class TestPart3ModelsAndRouting(unittest.TestCase):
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

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        hdrs = {"Authorization": f"Bearer {self.token}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_01_provider_and_model_validation(self) -> None:
        # Reject model for unconfigured provider
        s, r = self._req("POST", "/api/v1/models", {"id": "m-bad", "provider_id": "nonexistent"})
        self.assertEqual(s, 400)
        self.assertEqual(r["error"], "provider_not_configured")

        # Add provider & model
        s, p = self._req("POST", "/api/v1/providers", {"id": "local-free", "name": "Local Free", "status": "healthy"})
        self.assertEqual(s, 200)
        self.assertEqual(p["provider"]["quota"], {})  # unavailable quota stays empty, never invented

        s, m = self._req(
            "POST",
            "/api/v1/models",
            {"id": "coder-free", "provider_id": "local-free", "name": "Coder Free", "capabilities": ["coding"], "verified": True},
        )
        self.assertEqual(s, 200)
        self.assertTrue(m["model"]["verified"])

        s, d = self._req("POST", "/api/v1/models/coder-free/default", {})
        self.assertEqual(s, 200)
        self.assertTrue(d["model"]["is_default"])

    def test_02_auto_routing_and_paid_block(self) -> None:
        self._req("POST", "/api/v1/providers", {"id": "p1", "name": "Provider 1", "status": "healthy"})
        self._req("POST", "/api/v1/models", {"id": "fast-free", "provider_id": "p1", "capabilities": ["fast"], "verified": True, "is_paid": False})
        self._req("POST", "/api/v1/models", {"id": "reason-paid", "provider_id": "p1", "capabilities": ["reasoning"], "verified": True, "is_paid": True})

        s, r1 = self._req("POST", "/api/v1/routing/select", {"task_type": "fast"})
        self.assertEqual(s, 200)
        self.assertEqual(r1["selected"]["id"], "fast-free")

        # Paid model must NOT be selected unless explicitly approved
        s, r2 = self._req("POST", "/api/v1/routing/select", {"task_type": "reasoning", "allow_paid": False})
        self.assertEqual(s, 200)
        self.assertNotEqual(r2["selected"]["id"], "reason-paid")

    def test_03_fallback_and_switch_audit(self) -> None:
        self._req("POST", "/api/v1/providers", {"id": "p1", "name": "P1", "status": "healthy"})
        self._req("POST", "/api/v1/providers", {"id": "p2", "name": "P2", "status": "healthy"})
        self._req("POST", "/api/v1/models", {"id": "m1", "provider_id": "p1", "capabilities": ["general"], "verified": True})
        self._req("POST", "/api/v1/models", {"id": "m2", "provider_id": "p2", "capabilities": ["general"], "verified": True})

        self._req("POST", "/api/v1/agent-policies", {"agent_id": "agt-1", "preferred_model": "m1", "backup_model": "m2"})

        s, fb = self._req(
            "POST",
            "/api/v1/routing/fallback",
            {"agent_id": "agt-1", "task_id": "t-1", "failed_model_id": "m1", "failure_type": "rate_limit"},
        )
        self.assertEqual(s, 200)
        self.assertEqual(fb["selected"]["id"], "m2")

        s, sw = self._req("GET", "/api/v1/routing/switches")
        self.assertEqual(s, 200)
        self.assertEqual(len(sw["switches"]), 1)
        self.assertEqual(sw["switches"][0]["to_model"], "m2")

    def test_04_provider_disable_and_rate_limit(self) -> None:
        self._req("POST", "/api/v1/providers", {"id": "p-rl", "name": "RateLimited", "status": "rate_limited"})
        self._req("POST", "/api/v1/models", {"id": "m-rl", "provider_id": "p-rl", "capabilities": ["general"], "verified": True})

        s, r = self._req("POST", "/api/v1/routing/select", {"task_type": "default"})
        self.assertEqual(s, 200)
        self.assertIsNone(r["selected"])
        self.assertEqual(r["reason"], "no_eligible_model_available")


if __name__ == "__main__":
    unittest.main()

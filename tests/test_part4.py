"""Automated tests for Part 4 Live Building Studio & Permanent Product Library."""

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


class TestPart4StudioAndLibrary(unittest.TestCase):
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
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(raw), dict(resp.headers)
                except json.JSONDecodeError:
                    return resp.status, raw, dict(resp.headers)
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                return err.code, json.loads(raw), dict(err.headers)
            except json.JSONDecodeError:
                return err.code, raw, dict(err.headers)

    def test_01_html_import_preview_sandbox_and_download(self) -> None:
        s, res, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "html", "name": "Demo Site", "category": "websites", "filename": "index.html", "content": "<h1>Studio Demo</h1>"},
        )
        self.assertEqual(s, 201)
        assert isinstance(res, dict)
        pid = res["product"]["id"]

        s, body, hdrs = self._req("GET", f"/studio/preview/{pid}", auth=False)
        self.assertEqual(s, 200)
        assert isinstance(body, str)
        self.assertIn("Studio Demo", body)
        self.assertIn("sandbox", hdrs.get("Content-Security-Policy", ""))

        s, dl, _ = self._req("GET", f"/api/v1/products/{pid}/download")
        self.assertEqual(s, 200)
        assert isinstance(dl, str)
        self.assertIn("Studio Demo", dl)

    def test_02_zip_import_and_zip_slip_rejection(self) -> None:
        # Good zip
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("index.html", "<h2>Zip App</h2>")
            zf.writestr("style.css", "body{margin:0}")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        s, res, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "zip", "name": "Zip App", "category": "applications", "content_base64": b64},
        )
        self.assertEqual(s, 201)
        assert isinstance(res, dict)
        self.assertIn("index.html", res["imported_files"])

        # Malicious zip-slip archive must be rejected
        bad_buf = io.BytesIO()
        with zipfile.ZipFile(bad_buf, "w") as zf:
            zf.writestr("../evil.txt", "pwned")
        bad_b64 = base64.b64encode(bad_buf.getvalue()).decode("ascii")
        s, err, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "zip", "name": "Bad Zip", "content_base64": bad_b64},
        )
        self.assertEqual(s, 400)
        assert isinstance(err, dict)
        self.assertIn("unsafe_zip_path", err["error"])

    def test_03_invalid_or_non_html_zip_is_rejected_cleanly(self) -> None:
        invalid_archive = base64.b64encode(b"this is not a zip archive").decode("ascii")
        status, invalid, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "zip", "name": "Invalid archive", "content_base64": invalid_archive},
        )
        self.assertEqual(status, 400)
        assert isinstance(invalid, dict)
        self.assertEqual(invalid["error"], "invalid_zip_archive")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("README.md", "source project without a built HTML entry")
        source_only_zip = base64.b64encode(buf.getvalue()).decode("ascii")
        status, missing_entry, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "zip", "name": "Source-only archive", "content_base64": source_only_zip},
        )
        self.assertEqual(status, 400)
        assert isinstance(missing_entry, dict)
        self.assertEqual(missing_entry["error"], "zip_missing_html_entry")

    def test_03_version_history_restore_rename_and_archive(self) -> None:
        s, res, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "html", "name": "My App", "version": "1.0.0", "content": "<h1>V1</h1>"},
        )
        assert isinstance(res, dict)
        pid = res["product"]["id"]

        # Import v2
        s, res2, _ = self._req(
            "POST",
            "/api/v1/studio/import",
            {"kind": "html", "product_id": pid, "version": "2.0.0", "content": "<h1>V2</h1>"},
        )
        self.assertEqual(s, 201)
        assert isinstance(res2, dict)
        self.assertEqual(len(res2["product"]["versions"]), 2)

        # Restore v1 (preserves v1 & v2, creates new restored version)
        s, rest, _ = self._req("POST", f"/api/v1/products/{pid}/restore", {"version": "1.0.0"})
        self.assertEqual(s, 200)
        assert isinstance(rest, dict)
        self.assertEqual(len(rest["product"]["versions"]), 3)
        self.assertTrue(rest["product"]["current_version"].startswith("1.0.0-restored-"))

        # Rename & archive
        s, rn, _ = self._req("POST", f"/api/v1/products/{pid}/rename", {"name": "Renamed App", "category": "saas"})
        self.assertEqual(s, 200)
        assert isinstance(rn, dict)
        self.assertEqual(rn["product"]["name"], "Renamed App")

        s, ar, _ = self._req("POST", f"/api/v1/products/{pid}/archive", {"archived": True})
        self.assertEqual(s, 200)
        s, lst, _ = self._req("GET", "/api/v1/products")
        assert isinstance(lst, dict)
        self.assertEqual(len(lst["products"]), 0)


if __name__ == "__main__":
    unittest.main()

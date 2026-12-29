"""Adapter interfaces connecting Orchestrator Bridge to an existing backend."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class OrchestratorAdapter:
    """Base adapter interface. Subclass to integrate any existing backend."""

    name: str = "base"

    def health(self) -> dict[str, Any]:
        return {"connected": False, "adapter": self.name, "detail": "not_implemented"}

    def list_agents(self) -> list[dict[str, Any]]:
        return []

    def execute_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "adapter": self.name, "command": command, "echo": payload}


class LocalStubAdapter(OrchestratorAdapter):
    """Default adapter when no external private Orchestrator backend is configured."""

    name: str = "local-stub"

    def health(self) -> dict[str, Any]:
        return {
            "connected": False,
            "adapter": self.name,
            "detail": "no_orchestrator_backend_configured",
        }

    def execute_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "adapter": self.name,
            "command": command,
            "message": "handled_by_local_stub_adapter",
        }


class HttpOrchestratorAdapter(OrchestratorAdapter):
    """HTTP adapter for an existing local/private Orchestrator service."""

    name: str = "http"

    def __init__(self, base_url: str, timeout_sec: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec

    def _get_json(self, path: str) -> dict[str, Any]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def health(self) -> dict[str, Any]:
        try:
            data = self._get_json("/health")
            return {"connected": True, "adapter": self.name, "backend": data}
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            return {"connected": False, "adapter": self.name, "detail": str(exc)}

    def list_agents(self) -> list[dict[str, Any]]:
        try:
            data = self._get_json("/agents")
            return data if isinstance(data, list) else data.get("agents", [])
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return []


def build_adapter(orchestrator_url: str) -> OrchestratorAdapter:
    if orchestrator_url:
        return HttpOrchestratorAdapter(orchestrator_url)
    return LocalStubAdapter()

"""Environment-driven configuration for the Orchestrator Bridge."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class BridgeConfig:
    host: str = "127.0.0.1"
    port: int = 8787
    data_dir: Path = field(default_factory=lambda: DEFAULT_ROOT / ".bridge_data")
    db_path: Path = field(default_factory=lambda: DEFAULT_ROOT / ".bridge_data" / "bridge.db")
    token_file: Path = field(default_factory=lambda: DEFAULT_ROOT / ".bridge_data" / "bridge.token")
    allowed_origins: list[str] = field(
        default_factory=lambda: [
            "http://127.0.0.1:3000",
            "http://localhost:3000",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8787",
            "http://localhost:8787",
            "https://localhost",
            "http://localhost",
            "capacitor://localhost",
        ]
    )
    rate_limit_per_min: int = 120
    heartbeat_interval_sec: int = 15
    orchestrator_url: str = ""
    api_token: str = ""

    @classmethod
    def from_env(cls, data_dir: Path | None = None) -> "BridgeConfig":
        root = data_dir or Path(os.environ.get("BRIDGE_DATA_DIR", str(DEFAULT_ROOT / ".bridge_data")))
        db_path = Path(os.environ.get("BRIDGE_DB_PATH", str(root / "bridge.db")))
        token_file = Path(os.environ.get("BRIDGE_TOKEN_FILE", str(root / "bridge.token")))
        origins_env = os.environ.get("BRIDGE_ALLOWED_ORIGINS", "")
        allowed_origins = (
            [o.strip() for o in origins_env.split(",") if o.strip()]
            if origins_env
            else [
                "http://127.0.0.1:3000",
                "http://localhost:3000",
                "http://127.0.0.1:5173",
                "http://localhost:5173",
                "http://127.0.0.1:8787",
                "http://localhost:8787",
                "https://localhost",
                "http://localhost",
                "capacitor://localhost",
            ]
        )
        return cls(
            host=os.environ.get("BRIDGE_HOST", "127.0.0.1"),
            port=int(os.environ.get("BRIDGE_PORT", "8787")),
            data_dir=root,
            db_path=db_path,
            token_file=token_file,
            allowed_origins=allowed_origins,
            rate_limit_per_min=int(os.environ.get("BRIDGE_RATE_LIMIT_PER_MIN", "120")),
            heartbeat_interval_sec=int(os.environ.get("BRIDGE_HEARTBEAT_SEC", "15")),
            orchestrator_url=os.environ.get("ORCHESTRATOR_BACKEND_URL", "").strip().rstrip("/"),
            api_token=os.environ.get("BRIDGE_API_TOKEN", "").strip(),
        )

    def ensure_initialized(self) -> str:
        """Create data dir and generate a local API token if missing (idempotent)."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.api_token:
            return self.api_token
        if self.token_file.exists():
            token = self.token_file.read_text(encoding="utf-8").strip()
            if token:
                self.api_token = token
                return token
        token = secrets.token_urlsafe(32)
        self.token_file.write_text(token + "\n", encoding="utf-8")
        try:
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass
        self.api_token = token
        return token

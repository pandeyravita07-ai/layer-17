"""Security helpers: token auth, CORS allowlist, rate limiting, command allowlist."""

from __future__ import annotations

import hmac
import threading
import time
from collections import defaultdict, deque


ALLOWED_COMMANDS: frozenset[str] = frozenset(
    {
        "ping",
        "get_status",
        "list_agents",
        "list_tasks",
        "register_task",
        "ack_event",
        "pause_task",
        "resume_task",
        "retry_task",
        "cancel_task",
        "set_priority",
        "switch_model",
        "run_recovery",
        "detect_stuck",
    }
)

REQUIRES_APPROVAL_COMMANDS: frozenset[str] = frozenset(
    {
        "deploy",
        "publish",
        "payment",
        "send_message",
        "delete_data",
    }
)


def verify_bearer_token(auth_header: str | None, expected_token: str) -> bool:
    if not auth_header or not expected_token:
        return False
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), expected_token)


def is_origin_allowed(origin: str | None, allowed_origins: list[str]) -> bool:
    if not origin:
        return False
    return origin in allowed_origins


def classify_command(command: str) -> tuple[bool, str]:
    """Return (allowed, reason) for a command name."""
    cmd = (command or "").strip().lower()
    if not cmd:
        return False, "empty_command"
    if cmd in REQUIRES_APPROVAL_COMMANDS:
        return False, "explicit_approval_required"
    if cmd not in ALLOWED_COMMANDS:
        return False, "command_not_in_allowlist"
    return True, "allowed"


class RateLimiter:
    """Thread-safe per-client sliding-window rate limiter."""

    def __init__(self, limit_per_minute: int = 120) -> None:
        self.limit = max(1, limit_per_minute)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            q = self._buckets[client_key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

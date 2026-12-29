"""Self-healing engine: failure classification, bounded retries, loop detection, and stuck-agent detection."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


MAX_RETRIES_DEFAULT = 3

FAILURE_PATTERNS: list[tuple[str, tuple[str, ...], bool, str]] = [
    ("rate_limit", ("rate limit", "429", "quota", "too many requests"), True, "backoff_and_switch_provider"),
    ("network", ("timeout", "timed out", "connection", "unreachable", "dns"), True, "retry_with_backoff"),
    ("model_provider", ("502", "503", "504", "model", "provider", "overloaded"), True, "switch_provider_fallback"),
    ("build_dependency", ("modulenotfounderror", "importerror", "npm err", "syntaxerror", "build failed"), True, "diagnose_and_rebuild"),
    ("preview_error", ("preview", "iframe", "screenshot", "render"), True, "restart_preview_session"),
    ("invalid_output", ("jsondecodeerror", "invalid json", "schema", "malformed"), True, "retry_with_strict_format"),
    ("permission_auth", ("401", "403", "unauthorized", "forbidden", "permission denied"), False, "manual_auth_required"),
    ("destructive_blocked", ("delete", "rm ", "drop table", "deploy", "payment"), False, "explicit_approval_required"),
]


def classify_failure(error_message: str) -> dict[str, Any]:
    msg = (error_message or "").lower()
    for category, keywords, recoverable, action in FAILURE_PATTERNS:
        if any(k in msg for k in keywords):
            return {
                "category": category,
                "recoverable": recoverable,
                "recommended_action": action,
                "error_message": error_message,
            }
    return {
        "category": "unknown",
        "recoverable": True,
        "recommended_action": "safe_retry_once",
        "error_message": error_message,
    }


def decide_recovery(
    error_message: str,
    attempt_count: int,
    max_retries: int = MAX_RETRIES_DEFAULT,
    fallback_providers: list[str] | None = None,
    current_provider: str | None = None,
) -> dict[str, Any]:
    """Return a bounded, loop-safe recovery plan without executing destructive actions."""
    info = classify_failure(error_message)
    if attempt_count >= max_retries:
        return {
            **info,
            "action": "stop_loop_detected",
            "should_retry": False,
            "next_provider": None,
            "reason": f"max_retries_reached ({attempt_count}/{max_retries})",
        }
    if not info["recoverable"]:
        return {
            **info,
            "action": info["recommended_action"],
            "should_retry": False,
            "next_provider": None,
            "reason": "non_recoverable_requires_human_action",
        }
    next_provider: str | None = None
    if info["category"] in ("rate_limit", "model_provider") and fallback_providers:
        for p in fallback_providers:
            if p != current_provider:
                next_provider = p
                break
    return {
        **info,
        "action": info["recommended_action"],
        "should_retry": True,
        "attempt_number": attempt_count + 1,
        "next_provider": next_provider,
        "backoff_seconds": min(30, 2 ** attempt_count),
        "reason": "safe_bounded_recovery",
    }


def detect_stuck_agents(
    agents: list[dict[str, Any]],
    inactivity_threshold_sec: int = 300,
) -> list[dict[str, Any]]:
    """Detect agents marked running/busy whose last_heartbeat exceeds inactivity_threshold_sec."""
    now = datetime.now(timezone.utc)
    stuck: list[dict[str, Any]] = []
    for ag in agents:
        status = str(ag.get("status") or "").lower()
        if status not in ("running", "busy", "in_progress"):
            continue
        hb_raw = ag.get("last_heartbeat") or ag.get("updated_at")
        if not hb_raw:
            stuck.append(
                {
                    "agent_id": ag.get("id"),
                    "name": ag.get("name"),
                    "status": status,
                    "inactivity_sec": None,
                    "suspected_cause": "missing_heartbeat",
                    "suggestion": "Verify agent process and check Bridge connection health.",
                }
            )
            continue
        try:
            hb_dt = datetime.fromisoformat(str(hb_raw).replace("Z", "+00:00"))
            if hb_dt.tzinfo is None:
                hb_dt = hb_dt.replace(tzinfo=timezone.utc)
            inactive_sec = int((now - hb_dt).total_seconds())
        except ValueError:
            inactive_sec = inactivity_threshold_sec + 1
        if inactive_sec >= inactivity_threshold_sec:
            stuck.append(
                {
                    "agent_id": ag.get("id"),
                    "name": ag.get("name"),
                    "status": status,
                    "current_task_id": ag.get("current_task_id"),
                    "inactivity_sec": inactive_sec,
                    "suspected_cause": "heartbeat_stale",
                    "suggestion": "Check execution logs, pause/resume task, or trigger safe recovery.",
                }
            )
    return stuck

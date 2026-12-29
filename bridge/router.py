"""Centralized Model & Provider Routing Engine (Part 3)."""

from __future__ import annotations

from typing import Any


ROUTING_PROFILES: dict[str, dict[str, Any]] = {
    "fast": {"preferred_capability": "fast", "description": "Fast and low-token tasks"},
    "coding": {"preferred_capability": "coding", "description": "Coding and debugging"},
    "research": {"preferred_capability": "research", "description": "Research and analysis"},
    "reasoning": {"preferred_capability": "reasoning", "description": "Complex reasoning"},
    "content": {"preferred_capability": "content", "description": "Content and creative generation"},
    "default": {"preferred_capability": "general", "description": "General purpose"},
}


def select_model(
    providers: list[dict[str, Any]],
    models: list[dict[str, Any]],
    task_type: str = "default",
    agent_policy: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
    allow_paid: bool = False,
) -> dict[str, Any]:
    """Select the best eligible model using real configured provider/model state."""
    rules = rules or {}
    excluded = set(rules.get("excluded_providers") or [])
    provider_map = {p["id"]: p for p in providers}

    def is_eligible(m: dict[str, Any]) -> bool:
        if not m.get("enabled"):
            return False
        if m.get("is_paid") and not allow_paid:
            return False
        p = provider_map.get(m.get("provider_id"))
        if not p or not p.get("enabled"):
            return False
        if p["id"] in excluded:
            return False
        if p.get("status") in ("auth_failed", "rate_limited", "exhausted"):
            return False
        return True

    eligible = [m for m in models if is_eligible(m)]
    if not eligible:
        return {"selected": None, "reason": "no_eligible_model_available", "task_type": task_type}

    model_by_id = {m["id"]: m for m in eligible}

    # 1. Agent policy override when auto_route is disabled or preferred model matches
    if agent_policy:
        task_prefs = agent_policy.get("task_prefs") or {}
        if task_type in task_prefs and task_prefs[task_type] in model_by_id:
            return {
                "selected": model_by_id[task_prefs[task_type]],
                "reason": f"agent_task_preference:{task_type}",
                "task_type": task_type,
            }
        pref = agent_policy.get("preferred_model")
        if pref and pref in model_by_id and not agent_policy.get("auto_route", True):
            return {"selected": model_by_id[pref], "reason": "agent_manual_override", "task_type": task_type}

    # 2. Category routing rule
    cat_map = rules.get("category_map") or {}
    if task_type in cat_map and cat_map[task_type] in model_by_id:
        return {"selected": model_by_id[cat_map[task_type]], "reason": f"category_rule:{task_type}", "task_type": task_type}

    # 3. Capability match for task profile
    profile = ROUTING_PROFILES.get(task_type, ROUTING_PROFILES["default"])
    cap = profile["preferred_capability"]
    matching = [m for m in eligible if cap in (m.get("capabilities") or [])]
    if matching:
        # Prefer verified, then lower latency
        matching.sort(key=lambda m: (0 if m.get("verified") else 1, m.get("avg_latency_ms") or 999999))
        return {"selected": matching[0], "reason": f"capability_match:{cap}", "task_type": task_type}

    # 4. Default model if eligible
    defaults = [m for m in eligible if m.get("is_default")]
    if defaults:
        return {"selected": defaults[0], "reason": "default_model", "task_type": task_type}

    # 5. First eligible fallback order
    for mid in rules.get("fallback_order") or []:
        if mid in model_by_id:
            return {"selected": model_by_id[mid], "reason": "fallback_order", "task_type": task_type}

    return {"selected": eligible[0], "reason": "first_eligible_model", "task_type": task_type}


def select_fallback(
    providers: list[dict[str, Any]],
    models: list[dict[str, Any]],
    failed_model_id: str,
    failure_type: str = "service_failure",
    agent_policy: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
    allow_paid: bool = False,
) -> dict[str, Any]:
    """Select a safe backup model after a provider/model failure."""
    rules = rules or {}
    if not rules.get("auto_fallback", True):
        return {"selected": None, "reason": "auto_fallback_disabled", "failure_type": failure_type}

    remaining = [m for m in models if m["id"] != failed_model_id]
    if agent_policy and agent_policy.get("backup_model"):
        backup_id = agent_policy["backup_model"]
        for m in remaining:
            if m["id"] == backup_id and m.get("enabled") and (allow_paid or not m.get("is_paid")):
                return {
                    "selected": m,
                    "reason": f"agent_backup_after:{failure_type}",
                    "failure_type": failure_type,
                }

    res = select_model(providers, remaining, task_type="default", rules=rules, allow_paid=allow_paid)
    return {
        "selected": res["selected"],
        "reason": f"fallback_after:{failure_type}:{res['reason']}",
        "failure_type": failure_type,
    }

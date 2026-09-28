"""Deterministic, abstaining task routing for the local harness.

This is deliberately a planning surface: it recommends bounded tools and
context layers but never invokes an LLM or mutates the workspace.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


_UI_EXTS = {".css", ".scss", ".html", ".jsx", ".tsx", ".vue", ".svelte"}
_CODE_EXTS = {".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".cs"}
_WORDS: dict[str, set[str]] = {
    "debug": {"bug", "debug", "error", "exception", "crash", "regression", "lỗi", "loi"},
    "security": {"security", "secret", "token", "password", "auth", "cors", "bảo mật", "bao mat"},
    "release": {"release", "deploy", "production", "prod", "publish", "push"},
    "refactor": {"refactor", "rename", "move", "cleanup", "deprecate", "đổi tên", "doi ten"},
    "research": {"research", "compare", "alternative", "idea", "market", "ý tưởng", "y tuong"},
}


def _terms(value: str) -> set[str]:
    return {part.lower() for part in re.findall(r"[\w-]{2,}", value or "", flags=re.UNICODE)}


def deterministic_route(
    *, task: str = "", files: list[str] | None = None, stage: str = "preflight",
    budget_chars: int = 12000,
) -> dict[str, Any]:
    """Recommend a safe, explainable route or abstain when evidence is weak."""
    clean_task = str(task or "").strip()
    clean_files = [str(item).replace("\\", "/") for item in (files or []) if isinstance(item, str) and item.strip()][:50]
    try:
        budget = max(500, min(60_000, int(budget_chars)))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_budget_chars"}
    if not clean_task and not clean_files:
        return {
            "status": "abstained", "reason": "task_or_files_required", "confidence": 0.0,
            "recommended_tools": [], "context_layers": [], "llm_required": False,
        }

    text = " ".join([clean_task, *clean_files])
    terms = _terms(text)
    categories = sorted(name for name, words in _WORDS.items() if terms.intersection(words))
    suffixes = {Path(item).suffix.lower() for item in clean_files}
    if suffixes.intersection(_UI_EXTS):
        categories.append("ui")
    if suffixes.intersection(_CODE_EXTS) and "implementation" not in categories:
        categories.append("implementation")
    categories = sorted(set(categories))
    tools = ["context_bundle"]
    layers = ["search"]
    reasons = ["all actionable routes begin with an explainable local context bundle"]
    if len(clean_files) > 1 or "refactor" in categories or "debug" in categories:
        tools.append("context_timeline")
        layers.append("timeline")
        reasons.append("multiple files or history-sensitive task needs chronological evidence")
    if len(clean_files) > 3 or "implementation" in categories:
        tools.append("graph_minimal_context")
        layers.append("detail")
        reasons.append("code changes benefit from minimal dependency detail")
    if "debug" in categories:
        tools.append("bug_repro_guard")
    if "security" in categories:
        tools.extend(["secret_scanner", "config_security_audit"])
    if "release" in categories:
        tools.extend(["provenance_checker", "production_change_pack"])
    if "refactor" in categories:
        tools.append("incremental_refactor_guard")
    if "ui" in categories:
        tools.extend(["ui_skill_router", "a11y_auditor"])
    if "research" in categories:
        tools.append("skill_eval_suite")

    confidence = min(0.95, 0.35 + 0.12 * len(categories) + 0.04 * min(len(clean_files), 5))
    return {
        "status": "completed", "schema": "deterministic_route.v1", "stage": str(stage or "preflight")[:80],
        "task": clean_task[:8000], "files": clean_files, "categories": categories,
        "confidence": round(confidence, 2), "recommended_tools": list(dict.fromkeys(tools)),
        "context_layers": list(dict.fromkeys(layers)), "budget_chars": budget,
        "reasons": reasons, "llm_required": False,
        "safety": "recommendations only; risky tools still require their own approval gates",
    }

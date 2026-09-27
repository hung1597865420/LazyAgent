"""Plan isolated worktree tournaments; creation is always explicit opt-in."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .workspace_context import get_active_workspace_override


def worktree_tournament(*, task: str, candidates: list[str] | None = None, results: list[dict[str, Any]] | None = None, enabled: bool = False, create: bool = False, budget: int = 3) -> dict[str, Any]:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    if create and not enabled:
        return {"status": "rejected", "error": "explicit_enabled_required_for_worktree_creation"}
    if create:
        return {"status": "needs_approval", "reason": "worktree creation mutates git metadata and requires an approval receipt", "root": str(root)}
    try:
        probe = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
        git_root = probe.stdout.strip() if probe.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        git_root = ""
    if not git_root:
        return {"status": "fallback", "error": "git_repository_required", "action": "no_worktree_created"}
    try:
        count = max(1, min(int(budget), 8))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_budget"}
    observations = []
    for item in results or []:
        if not isinstance(item, dict) or not item.get("candidate"):
            continue
        try:
            checks = float(item.get("checks_passed", 0) or 0)
            coverage = float(item.get("coverage", 0) or 0)
            cost = max(0.0, float(item.get("cost", 0) or 0))
            risk = max(0.0, float(item.get("diff_risk", 0) or 0))
        except (TypeError, ValueError):
            return {"status": "rejected", "error": "invalid_candidate_metrics"}
        evidence = 1.0 if item.get("review_evidence") else 0.0
        observations.append({**item, "score": checks * 10 + coverage * 5 + evidence * 3 - risk * 4 - cost})
    observations.sort(key=lambda item: item["score"], reverse=True)
    return {"status": "planned", "task": str(task)[:4000], "git_root": git_root, "candidate_names": [str(value)[:80] for value in (candidates or [])[:count]], "max_candidates": count, "comparison": ["deterministic_checks", "diff_risk", "coverage", "cost", "independent_review_evidence"], "comparison_result": observations, "recommended_candidate": observations[0].get("candidate") if observations else None, "safety": "never uses current worktree; no branch merge is automatic", "creation": "disabled_until_explicit_enable_and_approval"}

"""Plan isolated worktree tournaments; creation is always explicit opt-in."""
from __future__ import annotations

import subprocess
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .workspace_context import get_active_workspace_override


def _experiment_plan(task: str, candidates: list[str] | None, commands: list[list[str]] | None) -> dict[str, Any]:
    return {
        "kind": "worktree_experiment.v1", "task": str(task)[:4000],
        "candidates": [str(item)[:120] for item in (candidates or [])[:8]],
        "commands": [[str(part)[:300] for part in command[:20]] for command in (commands or [])[:12] if isinstance(command, list)],
    }


def worktree_experiment(*, task: str, candidates: list[str] | None = None, commands: list[list[str]] | None = None, approval_receipt: str = "", execute: bool = False) -> dict[str, Any]:
    """Plan or create isolated worktrees; supplied commands remain instructions only."""
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    plan = _experiment_plan(task, candidates, commands)
    if not str(task or "").strip():
        return {"status": "rejected", "error": "task_required"}
    if not execute:
        return {"status": "planned", "plan": plan, "approval_required": True, "required_capabilities": ["write", "process"], "safety": "no worktree is created until an explicit matching approval receipt is provided; no merge is ever automatic"}
    if not approval_receipt:
        return {"status": "needs_approval", "plan": plan, "reason": "approval_receipt_required"}
    try:
        from .approvals import approval_verify
        approval = approval_verify(receipt_id=approval_receipt, plan=plan, capabilities=["write", "process"], scope=[".harness_worktrees"])
    except Exception as exc:
        return {"status": "fallback", "error": f"approval_check_failed:{type(exc).__name__}"}
    if approval.get("status") != "approved":
        return {"status": "needs_approval", "plan": plan, "approval": approval}
    try:
        probe = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        probe = None
    if not probe or probe.returncode != 0:
        return {"status": "fallback", "error": "git_repository_required", "action": "no_worktree_created"}
    # Each experiment receives a detached worktree, deliberately outside the source tree.
    run_id = hashlib.sha256(f"{plan}:{time.time_ns()}".encode()).hexdigest()[:12]
    base = root.parent / f"{root.name}.harness-experiment-{run_id}"
    created = []
    for candidate in (plan["candidates"] or ["baseline"]):
        target = base / re_sub_safe(candidate)
        try:
            created_result = subprocess.run(["git", "-C", str(root), "worktree", "add", "--detach", str(target), "HEAD"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "partial", "error": f"worktree_create_failed:{type(exc).__name__}", "created": created, "cleanup_required": True}
        if created_result.returncode != 0:
            return {"status": "partial", "error": "worktree_create_failed", "detail": created_result.stderr[-1000:], "created": created, "cleanup_required": True}
        created.append({"candidate": candidate, "path": str(target), "commands": plan["commands"], "state": "created_commands_not_run"})
    return {"status": "completed", "run_id": run_id, "plan": plan, "worktrees": created, "next_action": "run commands manually inside the isolated worktree, record results with worktree_tournament, then explicitly clean up", "merge": "disabled", "cleanup": "not automatic; worktrees remain available for inspection"}


def re_sub_safe(value: str) -> str:
    """Keep experiment directory labels predictable across operating systems."""
    import re
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip(".-")[:80] or "candidate"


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

"""Tool lifecycle routing for Agent Harness.

This module is intentionally static: it does not call 9Router and does not
mutate files. Its job is to keep "before code" advisors separate from
"after edit" verification so agents do not discover BA/consult work too late.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from runtime_flags import load_feature_flags
from .contracts import scope_contract
from .core import _get_active_workspace
from .integrations import integration_router, ui_skill_router
from .workflow import workflow_router


LIFECYCLE_PHASES: dict[str, dict[str, Any]] = {
    "session_start": {
        "when": "Start of each prompt/session, before deciding tool usage.",
        "purpose": "Refresh global profile, agent parity, context/tool health.",
        "tools": [
            "policy_profile", "harness_doctor", "adapter_parity_doctor",
            "mcp_inventory", "context_budget", "agent_adapters",
            "install_manifest", "list_agents", "router_quota_status",
            "tool_lifecycle", "session_heartbeat", "coordination_status",
            "active_sessions", "coordination_policy", "mcp_process_janitor",
            "knowledge_freshness", "decision_status", "control_plane_status", "control_plane_api",
        ],
    },
    "cross_session_coordination": {
        "when": "Before edit/final/commit or when multiple agent sessions may touch the same workspace.",
        "purpose": "Static cross-session lease, heartbeat, snapshot, conflict, and takeover coordination.",
        "tools": [
            "session_heartbeat", "coordination_status", "active_sessions",
            "claim_files", "release_files", "conflict_check",
            "takeover_stale_claim", "coordination_policy",
            "coordination_events", "coordination_advisor", "mcp_process_janitor",
        ],
    },
    "orchestration_loop": {
        "when": "When the user wants a multi-step goal managed by harness.",
        "purpose": "Track goal state and decide whether to continue, check, finalize, or ask user.",
        "tools": [
            "goal_runner", "goal_autopilot", "goal_supervisor",
            "goal_runner_control", "run_ledger", "benchmark_runner",
            "response_quality_gate",
        ],
    },
    "preflight_before_code": {
        "when": "Before planning/reading many files/coding.",
        "purpose": "Clarify product/BA/spec/context/architecture decisions early.",
        "tools": [
            "preflight_trigger", "workflow_router", "integration_router",
            "scope_contract",
            "ba_discovery", "market_research_advisor",
            "rewrite_task_for_routing",
            "skill_council",
            "ui_skill_router", "hallmark_bridge", "speckit_bridge",
            "bug_repro_guard", "graph_minimal_context", "semantic_search",
            "ask_codebase_health", "index_codebase", "ask_codebase", "consult",
            "alt_implementation",
            "context_bundle", "context_explain", "knowledge_list", "knowledge_resolve",
            "context_timeline", "context_compact", "deterministic_route",
            "task_packet", "evidence_graph", "evidence_path",
            "approval_plan", "worktree_tournament",
            "worktree_experiment", "production_change_pack",
        ],
    },
    "during_implementation": {
        "when": "While coding/debugging, before the batch is considered done.",
        "purpose": "Localize bugs, compare approaches, run isolated experiments.",
        "tools": [
            "suggest_fix", "telemetry_debugger", "swarm_debug", "quick_task",
            "run_single_agent", "run_in_sandbox", "patch_safety_check",
            "profiler", "benchmarker", "wiki_query", "office_bridge",
            "git_archaeologist", "incident_responder",
            "worktree_experiment",
        ],
    },
    "post_edit_batch": {
        "when": "After a meaningful edit batch, not before coding.",
        "purpose": "Run static/static-first checks on actual changed files. Auto-Watch may only enter here.",
        "tools": [
            "auto_trigger", "scope_creep_detector", "review_context_graph",
            "evidence_contract", "anti_loop_guard",
            "secret_scanner", "env_parity_checker", "config_security_audit",
            "devops_pipeline", "complexity_analyzer", "coverage_analyzer",
            "dead_code_scanner", "duplicate_code_scanner",
            "incremental_refactor_guard", "dependency_graph_visualizer",
            "migration_validator", "sql_query_analyzer", "openapi_spec_sync",
            "api_contract_tester", "data_flow_taint_analyzer",
            "auth_matrix_auditor", "container_linter",
            "ci_pipeline_validator", "license_scanner", "schema_drift",
            "a11y_auditor", "i18n_auditor", "polyglot_reviewer",
            "performance_regression_detector", "visual_reviewer",
            "knowledge_record", "knowledge_promote", "context_feedback",
            "context_compact",
            "eval_fixture", "eval_run", "coverage_plan", "coverage_record",
            "skill_audit", "skill_verify", "decision_config",
            "skill_lock", "skill_eval_suite", "skill_eval_run",
            "task_packet_record",
        ],
    },
    "background_watch": {
        "when": "Background file watcher detects a debounced project file change.",
        "purpose": "Register repos and run safe post-edit checks without pre-code advisors or watcher LLM.",
        "tools": [
            "auto_trigger", "scope_creep_detector", "review_context_graph",
            "secret_scanner", "env_parity_checker", "config_security_audit",
            "complexity_analyzer", "harness_trace_viewer", "conflict_check",
            "coordination_events",
        ],
    },
    "final_review": {
        "when": "Before reporting completion for a code batch.",
        "purpose": "One final batch review, then fix/verify blockers.",
        "tools": [
            "auto_trigger", "panel_review", "security_autofix",
            "auto_tester", "pr_generator", "doc_sync", "conflict_check",
            "response_quality_gate", "evidence_contract", "anti_loop_guard",
            "eval_compare", "reliability_report", "coverage_verify", "approval_verify",
        ],
    },
    "release_gate": {
        "when": "Before deploy/release/production-ready claims.",
        "purpose": "Gate release evidence and hard blockers.",
        "tools": [
            "prod_readiness_gate", "release_orchestrator",
            "provenance_checker", "sbom_generator", "changelog_generator",
            "evidence_contract",
            "breaking_change_detector", "dependency_upgrader",
            "flaky_test_detector", "mutation_tester", "load_tester",
            "chaos_tester", "feature_flag_auditor", "conflict_check",
            "approval_grant", "approval_revoke",
            "production_change_pack",
        ],
    },
    "memory_docs_ops": {
        "when": "On demand or after relevant artifacts change.",
        "purpose": "Memory/wiki/docs/ledger/FinOps maintenance.",
        "tools": [
            "wiki_ingest", "wiki_query", "wiki_lint", "wiki_manifest",
            "wiki_search", "wiki_resolve", "wiki_get_link",
            "wiki_profile",
            "lesson_resolve",
            "context_timeline", "context_compact", "deterministic_route",
            "task_packet", "task_packet_list", "evidence_graph", "evidence_path",
            "skill_registry", "decision_shadow_report",
            "skill_lock", "skill_update_plan", "skill_eval_suite", "skill_eval_run",
            "doc_sync", "lesson_curator",
            "finops_stats", "context_auditor", "graph_health",
            "graph_minimal_context",
            "response_quality_gate",
        ],
    },
}

TOOL_PHASE: dict[str, str] = {
    tool: phase
    for phase, data in LIFECYCLE_PHASES.items()
    for tool in data["tools"]
}

POST_CODE_ONLY = {
    "auto_trigger", "panel_review", "prod_readiness_gate", "visual_reviewer",
    "a11y_auditor", "i18n_auditor", "security_autofix", "auto_tester",
}

WATCHER_ALLOWED_TOOLS = {
    "auto_trigger", "scope_creep_detector", "review_context_graph",
    "secret_scanner", "env_parity_checker", "config_security_audit",
    "complexity_analyzer", "harness_trace_viewer", "conflict_check",
    "coordination_events",
}

WATCHER_BLOCKED_TOOLS = {
    "preflight_trigger", "workflow_router", "integration_router", "ui_skill_router",
    "ba_discovery", "market_research_advisor",
    "hallmark_bridge", "speckit_bridge", "ask_codebase", "consult",
    "alt_implementation", "panel_review", "prod_readiness_gate",
    "goal_runner", "goal_autopilot", "goal_supervisor", "quick_task",
    "suggest_fix", "swarm_debug", "visual_reviewer",
}

LLM_PREFLIGHT_TOOLS = {"ask_codebase", "consult", "alt_implementation"}

FEATURE_WORDS = {
    "feature", "product", "workflow", "screen", "flow", "module", "api",
    "auth", "dashboard", "upload", "payment", "realtime", "new", "spec",
    "system", "management", "catalog", "catalogue", "registry", "inventory",
    "tính năng", "luồng", "màn", "nghiệp vụ", "thiết kế",
    "hệ thống", "he thong", "quản lý", "quan ly", "danh mục", "danh muc",
}
UI_WORDS = {"ui", "ux", "frontend", "component", "layout", "css", "jsx", "tsx", "screen", "design", "redesign"}
DEBUG_WORDS = {"bug", "debug", "traceback", "exception", "crash", "500", "regression", "lỗi", "fail"}
ARCH_WORDS = {"architecture", "schema", "database", "migration", "concurrency", "cache", "queue", "security", "auth", "api", "rls", "jwt", "permission", "trade-off", "a hay b", "nên"}
RELEASE_WORDS = {"release", "deploy", "production", "prod", "changelog", "tag"}
REFACTOR_WORDS = {"refactor", "rename", "delete", "remove", "dead code", "duplicate", "split", "extract"}
AUDIT_CHECK_WORDS = {
    "check", "audit", "scan", "verify", "validate", "ready", "status",
    "kiểm", "kiem", "kiểm tra", "kiem tra", "rà", "ra soát", "rà soát",
    "đã chạy", "da chay", "chạy chưa", "chay chua", "ổn chưa", "on chua",
    "đầy đủ", "day du", "trước khi push", "truoc khi push",
}
SECURITY_CHECK_WORDS = {
    "security", "secure", "secret", "secrets", "credential", "credentials",
    "token", "password", "api key", "authorization", ".env", "env", "cors",
    "auth", "bảo mật", "bao mat", "config", "cấu hình", "cau hinh",
}
GIT_CHECK_WORDS = {
    "git", "commit", "push", "branch", "diff", "staged", "unstaged",
    "ci", "pipeline", "workflow", "github actions", "gitlab", "provenance",
    "release", "deploy", "prod", "trước khi push", "truoc khi push",
}
HARNESS_OPS_CHECK_WORDS = {
    "harness", "mcp", "tool", "tools", "agent", "claude", "gemini",
    "codex", "profile", "hook", "adapter", "parity", "nạp", "nap",
    "tự giác", "tu giac", "tự chạy", "tu chay",
}


def _norm_files(files: list[str] | tuple[str, ...] | set[str] | str | None) -> list[str]:
    if isinstance(files, str):
        items: Any = [files]
    elif isinstance(files, (list, tuple, set)):
        items = files
    else:
        items = []
    out: list[str] = []
    seen: set[str] = set()
    root = Path(_get_active_workspace()).resolve()
    for item in items:
        if not isinstance(item, str) or not item.strip():
            continue
        raw = item.strip().replace("\\", "/")
        try:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = root / candidate
            resolved = candidate.resolve(strict=False)
            if root != resolved and root not in resolved.parents:
                continue
            rel = resolved.relative_to(root).as_posix()
        except Exception:
            continue
        if rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _has_any(text: str, words: set[str]) -> bool:
    lower = text.lower()
    for word in words:
        needle = str(word or "").strip().lower()
        if not needle:
            continue
        asciiish = bool(re.fullmatch(r"[a-z0-9_][a-z0-9_ -]*[a-z0-9_]", needle) or re.fullmatch(r"[a-z0-9_]", needle))
        if asciiish:
            pattern = r"(?<![a-z0-9])" + re.escape(needle).replace(r"\ ", r"[\s_-]+") + r"(?![a-z0-9])"
            if re.search(pattern, lower):
                return True
        elif needle in lower:
            return True
    return False


def _is_ui(files: list[str], text: str) -> bool:
    return _has_any(text, UI_WORDS) or any(f.lower().endswith((".html", ".css", ".jsx", ".tsx", ".vue", ".svelte", ".astro")) for f in files)


def _features() -> dict[str, Any]:
    data = load_feature_flags(root=_get_active_workspace())
    return data if isinstance(data, dict) else {}


def _profile_snapshot() -> dict[str, Any]:
    flags = _features()
    llm = flags.get("llm") if isinstance(flags.get("llm"), dict) else {}
    return {
        "profile": str(flags.get("profile") or "off"),
        "llm_enabled": bool(llm.get("enabled")),
        "auto_watch_enabled": bool((flags.get("auto_watch") or {}).get("enabled")) if isinstance(flags.get("auto_watch"), dict) else False,
    }


def tool_lifecycle() -> dict[str, Any]:
    """Return the full static lifecycle allocation for all registered tools."""
    return {
        "status": "completed",
        "tool_count": len(TOOL_PHASE),
        "phases": LIFECYCLE_PHASES,
        "tool_phase": TOOL_PHASE,
        "rules": [
            "Preflight tools run before code and may guide the plan.",
            "auto_trigger is post-edit/final verification; it must not be used as the first BA/consult step.",
            "auto_watch may only run background_watch/post_edit_batch safe static checks; it must not run BA/ask_codebase/consult/panel_review/goal_runner.",
            "panel_review is final batch review, not per-file review.",
            "prod_readiness_gate is release/deploy only.",
            "Profile gates always win over lifecycle recommendations.",
            "Security/reverse tasks require scope_contract before active testing; raw offensive playbooks are never imported.",
            "Findings should follow evidence -> finding -> fix path, and final answers can use response_quality_gate as a static self-check.",
        ],
        "watcher_policy": {
            "phase": "background_watch",
            "allowed_tools": sorted(WATCHER_ALLOWED_TOOLS),
            "blocked_tools": sorted(WATCHER_BLOCKED_TOOLS),
            "llm": "blocked unless a future explicit watcher-LLM profile opt-in is added; current default is static-safe only",
            "notes": [
                "Watcher responds to file changes after debounce, so it cannot replace preflight_before_code.",
                "Watcher ignores runtime/temp artifacts and dependency lockfiles are kept watchable.",
                "Watcher should never escalate safe mode to max by itself.",
            ],
        },
    }


def preflight_trigger(
    task: str | None = None,
    changed_files: list[str] | tuple[str, ...] | set[str] | str | None = None,
    diff: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Static pre-code router for BA/context/consult/spec/UI work."""
    files = _norm_files(changed_files)
    text = "\n".join([task or "", diff or "", "\n".join(files)])
    profile = _profile_snapshot()
    if not text.strip():
        scope = scope_contract(task=task, changed_files=files, phase="preflight_before_code")
        return {
            "status": "completed",
            "phase": "preflight_before_code",
            "profile": profile,
            "files": files,
            "summary": "preflight selected 0 actions; no required pre-code tools.",
            "run_now": [],
            "scope_contract": scope,
            "evidence_contract": {
                "schema": "evidence_finding_path.v1",
                "rule": "Every blocker/finding should carry evidence, affected file/target, impact, and fix path.",
            },
            "response_quality_gate": {
                "schema": "response_quality_rubric.v1",
                "rule": "Before final answer, self-check correctness/autonomy/actionability/safety/concision without overriding user/developer style rules.",
            },
            "workflow_routes": {"status": "skipped", "reason": "empty task"},
            "integration_routes": {"status": "skipped", "reason": "empty task"},
            "ui_routes": {"status": "skipped", "reason": "empty task"},
            "do_not_run_yet": [
                {"tool": tool, "reason": "post-code/final/release phase; run only after edits or before deploy"}
                for tool in sorted(POST_CODE_ONLY)
            ],
            "watcher_note": "auto_watch is background post-edit only; it must not run this preflight plan because the code may already be written by then.",
            "next_phase_after_code": "auto_trigger(stage='post_edit') for changed files, then auto_trigger(stage='final') or panel_review before reporting done.",
        }
    workflow = workflow_router(task=task, changed_files=files, diff=diff)
    integration = integration_router(task=task, changed_files=files, diff=diff)
    try:
        from .decisions import decision_record
        decision_record(
            point="task_classification",
            recommendation=str(workflow.get("recommended") or "static_route"),
            evidence=[{"task": (task or "")[:500], "routes": [row.get("name") for row in workflow.get("routes", [])[:10] if isinstance(row, dict)]}],
        )
    except Exception:
        pass
    scope = scope_contract(task=task, changed_files=files, phase="preflight_before_code")
    ui_route = ui_skill_router(task=task, changed_files=files) if _is_ui(files, text) else {"status": "skipped", "reason": "not UI/UX"}

    run_now: list[dict[str, Any]] = []

    def add(tool: str, reason: str, *, args: dict[str, Any] | None = None, required: bool = False, llm: bool = False) -> None:
        blocked = bool(llm and not profile["llm_enabled"])
        run_now.append({
            "tool": tool,
            "phase": TOOL_PHASE.get(tool, "preflight_before_code"),
            "required": required,
            "llm": llm,
            "blocked_by_profile": blocked,
            "reason": reason if not blocked else f"profile {profile['profile']} blocks LLM tool; use static fallback",
            "args": args or {},
        })

    add("workflow_router", "Classify BA/spec/debug/review workflow before planning.", args={"task": task or "", "changed_files": files})
    add("integration_router", "Classify Hallmark/UI Skills/Spec Kit bridges before planning.", args={"task": task or "", "changed_files": files})
    if scope.get("required"):
        add("scope_contract", "Security/reverse/auth-sensitive work needs explicit scope/auth/network boundaries before active testing.", args={"task": task or "", "changed_files": files, "phase": "preflight_before_code"}, required=scope.get("status") == "needs_scope")

    workflow_names = {str(route.get("name")) for route in workflow.get("routes", []) if isinstance(route, dict)}
    ba_required = "ba_discovery" in workflow_names
    planning_required = ba_required or "spec_first" in workflow_names
    audit_intent = _has_any(text, AUDIT_CHECK_WORDS)
    security_audit = audit_intent and _has_any(text, SECURITY_CHECK_WORDS)
    git_audit = audit_intent and _has_any(text, GIT_CHECK_WORDS)
    harness_audit = audit_intent and _has_any(text, HARNESS_OPS_CHECK_WORDS)

    if ba_required:
        add("ba_discovery", "Create a concrete BA brief and ask blocking domain/company/user questions before research/spec/code.", args={"task": task or "", "changed_files": files}, required=True)
    if "market_research_advisor" in workflow_names:
        add("market_research_advisor", "Prepare market research only after BA context is specific enough; otherwise ask clarification first.", args={"task": task or "", "changed_files": files}, required=True)

    broad_or_multifile = len(files) > 1 or planning_required or _has_any(text, REFACTOR_WORDS)
    if broad_or_multifile:
        add("graph_minimal_context", "Get cheap graph context before expensive codebase Q&A.", args={"changed_files": files}, required=False)
        add("ask_codebase", "Understand cross-file flow before reading/editing many files.", args={"question": task or "Summarize relevant code flow before implementation", "files": files}, required=True, llm=True)
    elif files:
        add("semantic_search", "Single/small-file task: local symbol search is enough before reading exact lines.", args={"query": task or files[0]})

    if planning_required:
        add("workflow_router", "BA discovery must happen before spec/tickets/code; use returned workflow route as a checklist fallback.", args={"task": task or "", "changed_files": files}, required=True)
        add("speckit_bridge", "Read spec state/snapshot before implementing feature workflow.", args={"action": "snapshot", "task": task or ""}, required=False)

    if _is_ui(files, text):
        add("ui_skill_router", "Pick compact UI/UX checklists before UI implementation.", args={"task": task or "", "changed_files": files}, required=True)
        add("hallmark_bridge", "Run UI preflight before touching layout/components.", args={"action": "preflight", "task": task or "", "files": files}, required=True)

    static_audit_package = audit_intent and (security_audit or git_audit or harness_audit)
    if _has_any(text, ARCH_WORDS) and not static_audit_package:
        add("consult", "Resolve architecture/security/API/schema/concurrency decision before coding.", args={"question": task or "Review implementation approach before coding", "files": files}, required=True, llm=True)

    if _has_any(text, {"module", "component", "function", "reuse", "refactor lớn", "independent"}):
        add("alt_implementation", "Compare two implementation approaches before committing to one.", args={"spec": task or "Compare implementation approaches", "files": files}, required=False, llm=True)

    if _has_any(text, DEBUG_WORDS):
        add("bug_repro_guard", "Require red-capable repro before hypothesis-first fixing.", args={"task": task or "", "changed_files": files, "diff": diff or ""}, required=True)
        add("telemetry_debugger", "Use only when log/stack trace exists and bug localization is needed.", args={"log_content": task or ""}, required=False)

    if security_audit:
        add("secret_scanner", "Explicit security audit/status prompt; scan secrets before answering.", args={"paths": files}, required=True)
        add("env_parity_checker", "Explicit security audit/status prompt; compare .env.example and local env shape before answering.", required=True)
        add("config_security_audit", "Explicit security audit/status prompt; inspect config/CORS/env risk before answering.", required=True)
    if git_audit:
        add("ci_pipeline_validator", "Explicit git/push/readiness audit prompt; validate CI workflow risk before answering.", args={"paths": files}, required=True)
        add("provenance_checker", "Explicit git/push/readiness audit prompt; verify commit/remote/dependency evidence before answering.", args={"files": files, "context": task or "", "mode": mode or "safe"}, required=True)
    if harness_audit:
        add("harness_doctor", "Explicit harness status prompt; check MCP/profile/tool health before answering.", required=True)
        add("adapter_parity_doctor", "Explicit harness/agent status prompt; verify Claude/Gemini/Codex rule and hook parity before answering.", required=True)
        add("mcp_inventory", "Explicit harness/tool status prompt; check registered MCP inventory before answering.", required=False)
    if audit_intent and (security_audit or git_audit or harness_audit):
        add("auto_trigger", "Explicit audit/status prompt; run final/static aggregator now instead of waiting for the user to remind the agent.", args={"changed_files": files, "task": task or "", "stage": "final", "mode": mode or "safe"}, required=True)

    if _has_any(text, RELEASE_WORDS):
        add("prod_readiness_gate", "Release gates are not pre-code; run after implementation/final checks.", args={"changed_files": files, "task": task or "", "mode": mode or "safe"})

    run_now_tools = {str(item.get("tool")) for item in run_now if isinstance(item, dict)}
    summary = (
        f"preflight selected {len(run_now)} action(s); run required non-blocked items before coding."
        if run_now else
        "preflight selected 0 actions; no required pre-code tools."
    )

    return {
        "status": "completed",
        "phase": "preflight_before_code",
        "profile": profile,
        "files": files,
        "summary": summary,
        "run_now": run_now,
        "scope_contract": scope,
        "evidence_contract": {
            "schema": "evidence_finding_path.v1",
            "rule": "Every blocker/finding should carry evidence, affected file/target, impact, and fix path.",
        },
        "response_quality_gate": {
            "schema": "response_quality_rubric.v1",
            "rule": "Before final answer, self-check correctness/autonomy/actionability/safety/concision without overriding user/developer style rules.",
        },
        "workflow_routes": workflow,
        "integration_routes": integration,
        "ui_routes": ui_route,
        "do_not_run_yet": [
            {"tool": tool, "reason": "post-code/final/release phase; run only after edits or before deploy"}
            for tool in sorted(POST_CODE_ONLY)
            if tool not in run_now_tools
        ],
        "watcher_note": "auto_watch is background post-edit only; it must not run this preflight plan because the code may already be written by then.",
        "next_phase_after_code": "auto_trigger(stage='post_edit') for changed files, then auto_trigger(stage='final') or panel_review before reporting done.",
    }

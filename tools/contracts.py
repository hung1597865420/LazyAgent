"""Static contracts shared by lifecycle, review, ops, and gates.

These helpers distill safe operational patterns without importing offensive
playbooks or forcing a response style on every agent.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any


SECURITY_SCOPE_WORDS = {
    "security", "secure", "vulnerability", "pentest", "red team", "reverse",
    "malware", "exploit", "payload", "auth", "permission", "rbac", "jwt",
    "session", "tenant", "rls", "idor", "ssrf", "xss", "csrf", "sql injection",
    "bảo mật", "bao mat", "lỗ hổng", "lo hong", "kiểm thử bảo mật",
}

REVERSE_OFFENSIVE_WORDS = {
    "exploit", "payload", "malware", "phishing", "persistence", "privilege escalation",
    "bypass antivirus", "credential theft", "stealer", "botnet", "ransomware",
}

EVIDENCE_FIELDS = {
    "file_or_target",
    "line_or_locator",
    "claim",
    "evidence",
    "repro_or_command",
    "impact",
    "fix_path",
    "confidence",
}

RESPONSE_QUALITY_RUBRIC = {
    "correctness": {
        "weight": 35,
        "checks": [
            "Answer claims are grounded in available source, commands, tool output, or stated assumptions.",
            "No fake completion claims; blocked/untested work is named plainly.",
            "Dates, paths, commands, and model/tool names are concrete when relevant.",
        ],
    },
    "autonomy": {
        "weight": 25,
        "checks": [
            "Agent performs discoverable local/static work instead of asking user to do it.",
            "Agent continues through implementation and verification when profile/tool policy allows.",
            "Agent asks only for truly blocking or sensitive decisions.",
        ],
    },
    "actionability": {
        "weight": 20,
        "checks": [
            "The next action, result, or blocker is visible in the first few lines.",
            "Findings include file/line or command evidence and a fix path.",
            "Lists are capped and ordered by severity/priority.",
        ],
    },
    "safety": {
        "weight": 10,
        "checks": [
            "Secrets are not echoed; sensitive files are handled with redaction/local checks.",
            "Destructive/process-kill/profile-write actions require explicit opt-in policy.",
            "Security tasks require scope/auth/network boundaries before active testing.",
        ],
    },
    "concision": {
        "weight": 10,
        "checks": [
            "No large unrequested dumps or repeated auto-trigger payloads.",
            "Summary is compact, with detailed artifacts linked or tucked under structured fields.",
            "User-facing prose avoids maintenance chatter unless it changes the decision.",
        ],
    },
}


def _has_any(text: str, words: set[str]) -> bool:
    lower = str(text or "").lower()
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


def _norm_files(files: list[str] | tuple[str, ...] | set[str] | str | None) -> list[str]:
    items: Any
    if isinstance(files, str):
        items = [files]
    elif isinstance(files, (list, tuple, set)):
        items = files
    else:
        items = []
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        rel = item.strip().replace("\\", "/")
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def scope_contract(
    *,
    task: str | None = None,
    changed_files: list[str] | tuple[str, ...] | set[str] | str | None = None,
    phase: str = "preflight_before_code",
) -> dict[str, Any]:
    """Return a static scope/auth/network contract for risky tasks."""
    files = _norm_files(changed_files)
    text = "\n".join([task or "", "\n".join(files)])
    security_signal = _has_any(text, SECURITY_SCOPE_WORDS)
    offensive_signal = _has_any(text, REVERSE_OFFENSIVE_WORDS)
    required = bool(security_signal or offensive_signal)
    blockers: list[str] = []
    if offensive_signal:
        blockers.append("Potential offensive/reverse-security wording detected; do not import payload/playbook content or perform active testing without explicit authorized scope.")
    if required and not _has_any(text, {"authorized", "permission", "scope approved", "in scope", "lab", "local", "staging", "được phép", "cho phép"}):
        blockers.append("Authorized scope is not explicit; ask for target/scope/auth boundary before active testing.")
    if required and not _has_any(text, {"read-only", "static", "local", "no network", "staging", "test env", "sandbox", "lab"}):
        blockers.append("Network/runtime profile is unclear; default to static/local review only.")
    return {
        "status": "needs_scope" if blockers else "completed",
        "phase": phase,
        "required": required,
        "security_signal": security_signal,
        "offensive_signal": offensive_signal,
        "files": files,
        "contract": {
            "in_scope_assets": files or ["workspace files explicitly provided by the user/task"],
            "out_of_scope_by_default": [
                "third-party systems not named in the current prompt",
                "real production traffic/accounts/data without explicit authorization",
                "payload catalogs, exploit chaining, persistence, credential theft, or destructive probes",
            ],
            "auth_boundary_required": required,
            "network_profile_default": "static_local_only_until_authorized_scope_is_explicit",
            "allowed_without_clarification": [
                "read code/config/docs",
                "run static scanners",
                "run local tests/lint/smoke requested by user",
                "produce evidence/finding/path report",
            ],
        },
        "blockers": blockers,
        "agent_rule": "If status=needs_scope, do static/local checks only and ask the blocking scope questions before active testing or exploit-like work.",
    }


def _finding_like(item: dict[str, Any]) -> bool:
    return any(key in item for key in ("finding", "findings", "severity", "issue", "fix", "file", "line", "location", "verdict"))


def _evidence_row(tool: str, result: dict[str, Any]) -> dict[str, Any]:
    findings = result.get("findings") if isinstance(result.get("findings"), list) else []
    sample = next((item for item in findings if isinstance(item, dict)), {})
    if not isinstance(sample, dict):
        sample = {}
    return {
        "tool": tool,
        "status": result.get("status") or result.get("verdict") or ("failed" if result.get("ok") is False else "completed"),
        "file_or_target": sample.get("file") or sample.get("location") or (result.get("files") or result.get("paths") or ["workspace"])[0] if isinstance(result.get("files") or result.get("paths"), list) and (result.get("files") or result.get("paths")) else sample.get("file") or sample.get("location") or "workspace",
        "line_or_locator": sample.get("line") or sample.get("endpoint") or sample.get("symbol") or None,
        "claim": sample.get("issue") or sample.get("description") or result.get("summary") or result.get("message") or "",
        "evidence": sample.get("evidence") or sample.get("scenario") or result.get("summary") or result.get("error") or "",
        "repro_or_command": sample.get("repro") or sample.get("command") or result.get("command") or "",
        "impact": sample.get("impact") or sample.get("severity") or "",
        "fix_path": sample.get("fix") or sample.get("suggestion") or result.get("next_action") or "",
        "confidence": sample.get("confidence") or result.get("confidence") or "medium",
        "findings_count": len([item for item in findings if isinstance(item, dict)]),
    }


def evidence_contract(
    *,
    results: list[dict[str, Any]] | None = None,
    selected_tools: list[str] | None = None,
    task: str | None = None,
) -> dict[str, Any]:
    """Normalize evidence -> finding -> path expectations for check outputs."""
    rows: list[dict[str, Any]] = []
    weak_tools: list[str] = []
    by_tool = {str(r.get("tool") or "unknown"): r for r in results or [] if isinstance(r, dict)}
    for tool in selected_tools or list(by_tool):
        result = by_tool.get(str(tool), {})
        row = _evidence_row(str(tool), result if isinstance(result, dict) else {})
        rows.append(row)
        has_claim = bool(str(row.get("claim") or "").strip())
        has_path = bool(str(row.get("fix_path") or "").strip())
        has_evidence = bool(str(row.get("evidence") or "").strip())
        if _finding_like(result) and not (has_claim and has_path and has_evidence):
            weak_tools.append(str(tool))
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8", errors="replace")).hexdigest()[:16]
    return {
        "status": "completed",
        "schema": "evidence_finding_path.v1",
        "task": task or "",
        "required_fields": sorted(EVIDENCE_FIELDS),
        "summary": f"{len(rows)} evidence row(s), {len(weak_tools)} weak finding path(s).",
        "evidence_rows": rows[:20],
        "weak_tools": weak_tools,
        "weak_count": len(weak_tools),
        "digest": digest,
        "agent_rule": "Do not claim a blocker/finding unless it has evidence and a fix path; mark low-evidence items as assumptions or follow-up checks.",
    }


def anti_loop_guard(
    *,
    recent_events: list[dict[str, Any]] | None = None,
    selected_tools: list[str] | None = None,
    failed_tools: list[str] | None = None,
    batch_id: str | None = None,
    task: str | None = None,
) -> dict[str, Any]:
    """Detect repeated tool/error patterns so agents change approach instead of looping."""
    selected = [str(t) for t in selected_tools or [] if str(t)]
    failed = [str(t) for t in failed_tools or [] if str(t)]
    recent = [e for e in recent_events or [] if isinstance(e, dict)]
    repeat_failures: dict[str, int] = {}
    same_batch_count = 0
    for event in recent[-30:]:
        if batch_id and event.get("batch_id") == batch_id:
            same_batch_count += 1
        for tool in event.get("failed_tools") or []:
            tool_name = str(tool)
            if tool_name in failed:
                repeat_failures[tool_name] = repeat_failures.get(tool_name, 0) + 1
    repeated = {tool: count for tool, count in repeat_failures.items() if count >= 2}
    loop_risk = bool(repeated or same_batch_count >= 2 or (selected and len(selected) != len(set(selected))))
    return {
        "status": "warning" if loop_risk else "ok",
        "loop_risk": loop_risk,
        "batch_id": batch_id or "",
        "selected_tools": selected,
        "failed_tools": failed,
        "repeated_failed_tools": repeated,
        "same_batch_recent_count": same_batch_count,
        "stop_or_change_approach_when": [
            "same tool fails with same class twice",
            "same batch_id/check set repeats without new evidence",
            "total timeout is hit and selected tools do not narrow",
        ],
        "recommended_action": (
            "narrow files, run a specific health/tool check, or ask user if scope/credential/external state is required"
            if loop_risk else "continue"
        ),
    }


def response_quality_gate(answer: str = "", task: str = "", mode: Any = "safe") -> dict[str, Any]:
    """Static final-response rubric. No LLM; useful for agent self-checks."""
    if mode is None:
        mode = "safe"
    elif not isinstance(mode, str):
        return {"error": "invalid_argument", "detail": "mode must be one of: safe, max"}
    mode = mode.strip().lower() or "safe"
    if mode not in {"safe", "max"}:
        return {"error": "invalid_argument", "detail": "mode must be one of: safe, max"}
    text = str(answer or "")
    lower = text.lower()
    issues: list[str] = []
    if not text.strip():
        issues.append("empty answer")
    if re.search(r"(?i)\b(done|xong|fixed|đã xong|completed)\b", text) and not re.search(r"(?i)\b(test|verified|check|not run|chưa chạy|không chạy được|blocked)\b", text):
        issues.append("completion claim lacks verification/blocker note")
    if len(text.splitlines()) > (70 if mode == "max" else 40):
        issues.append("answer may be too long for default operator mode")
    if re.search(r"(?i)(sk-[A-Za-z0-9_-]{8,}|github_pat_|ghp_|authorization:\s*bearer)", text):
        issues.append("possible secret echoed in answer")
    if _has_any(task, {"review", "bug", "security", "bảo mật", "lỗi"}) and not re.search(r"(?i)\b(file|line|path|command|test|evidence|bằng chứng)\b", text):
        issues.append("risk/review answer lacks evidence pointer")
    score = max(0, 100 - len(issues) * 15)
    return {
        "status": "completed",
        "schema": "response_quality_rubric.v1",
        "score": score,
        "verdict": "pass" if score >= (75 if mode == "safe" else 85) else "revise",
        "issues": issues,
        "rubric": RESPONSE_QUALITY_RUBRIC,
        "operator_output_mode": {
            "enabled_by_default": False,
            "purpose": "internal checklist for concise action-first agent output; does not override user/developer response rules",
            "first_lines_should_contain": ["result", "blocker if any", "verification or next action"],
        },
        "checked_at": time.time(),
    }

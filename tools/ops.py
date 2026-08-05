"""Operational tools for harness self-management and evaluation."""
from __future__ import annotations

import json
import os
import base64
import hashlib
import re
import shlex
import shutil
import sqlite3
import sys
import time
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from contextlib import nullcontext

from .contracts import RESPONSE_QUALITY_RUBRIC, anti_loop_guard, response_quality_gate as _response_quality_gate
from .core import (
    LESSON_INDEX_FILE,
    _assemble_context,
    _get_active_workspace,
    _lesson_file_lock,
    _run_cmd_safe,
    get_global_lessons_path,
    read_lessons,
    read_workspace_files,
    resolve_workspace_for_files,
)
from .orchestrator import ORCH_FILE, orchestrate
from .goal import load_goal_state
from .runner import RUNNER_LOCK_FILE, _read_lock
from .workspace_context import workspace_scope
from runtime_flags import load_feature_flags

LEDGER_FILE = ".harness_run_ledger.jsonl"
INSTALL_MANIFEST_FILE = "harness.install.json"
HARNESS_SERVER_FILE = Path(__file__).resolve().parents[1] / "mcp_server.py"
HARNESS_ROOT = Path(__file__).resolve().parents[1]
MCP_PROCESS_DIR_NAME = "mcp_processes"

POLICY_PROFILES: dict[str, dict[str, Any]] = {
    "off": {"mode": "safe", "max_iterations": 0, "final_prod_gate": False, "llm": "blocked", "auto_llm": False},
    "light": {"mode": "safe", "max_iterations": 1, "final_prod_gate": False, "llm": "manual-only", "auto_llm": False},
    "standard": {"mode": "safe", "max_iterations": 2, "final_prod_gate": False, "llm": "manual-only", "auto_llm": False},
    "balanced": {"mode": "safe", "max_iterations": 4, "final_prod_gate": False, "llm": "contextual", "auto_llm": True},
    "4": {"alias_for": "balanced"},
    "review": {"mode": "safe", "max_iterations": 5, "final_prod_gate": False, "llm": "review-contextual", "auto_llm": True},
    "5": {"alias_for": "review"},
    "heavy": {"mode": "max", "max_iterations": 8, "final_prod_gate": True, "llm": "heavy", "auto_llm": True},
    "7": {"alias_for": "heavy"},
    "max": {"mode": "max", "max_iterations": 12, "final_prod_gate": True, "llm": "max", "auto_llm": True},
    "fast": {"alias_for": "standard"},
    "prod": {"alias_for": "max"},
    "paranoid": {"alias_for": "max"},
}


async def router_quota_status(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """Compatibility shim for the removed quota feature.

    The previous implementation queried 9Router/dashboard quota endpoints. That
    feature was intentionally removed; this shim keeps old MCP clients from
    failing with unknown-tool while making the removal explicit.
    """
    return {
        "status": "deprecated",
        "deprecated": True,
        "removed": True,
        "tool": "router_quota_status",
        "replacement": "finops_stats",
        "message": (
            "router_quota_status was removed with the quota/costguard feature set. "
            "Use local finops_stats for recorded token/cost telemetry; no router quota endpoint is queried."
        ),
        "llm_used": False,
        "router_queried": False,
    }


def _root() -> Path:
    return Path(_get_active_workspace()).resolve()


def _display_path(value: str) -> str:
    text = str(value).replace("\\", "/")

    def replace_path_prefix(current: str, prefix: str, replacement: str) -> str:
        normalized_prefix = prefix.replace("\\", "/").rstrip("/")
        if not normalized_prefix:
            return current
        current_cmp = current.lower() if os.name == "nt" else current
        prefix_cmp = normalized_prefix.lower() if os.name == "nt" else normalized_prefix
        if current_cmp == prefix_cmp:
            return replacement
        if current_cmp.startswith(prefix_cmp + "/"):
            return replacement + current[len(normalized_prefix):]
        return current

    text = replace_path_prefix(text, str(_root()), "<workspace>")
    text = replace_path_prefix(text, str(Path.home()), "~")
    return text


def _home_display_path(path: Path) -> str:
    return _display_path(str(path.expanduser().resolve() if path.exists() else path.expanduser()))


def _expand_user_path(value: str) -> Path:
    text = str(value or "")
    if text.startswith("~/") or text == "~":
        return Path.home() / text[2:]
    return Path(text)


def _read_text_safe(path: Path, max_bytes: int = 2_000_000) -> str:
    try:
        if not path.exists() or not path.is_file():
            return ""
        data = path.read_bytes()[:max_bytes]
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return data.decode("utf-16", errors="replace")
        if data[:3] == b"\xef\xbb\xbf":
            return data.decode("utf-8-sig", errors="replace")
        return data.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _read_json_safe(path: Path) -> dict[str, Any]:
    text = _read_text_safe(path, max_bytes=10_000_000)
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _env_bytes(name: str, default: int, *, min_value: int, max_value: int) -> int:
    try:
        value = int(os.getenv(name, str(default)) or str(default))
    except (TypeError, ValueError):
        value = default
    return max(min_value, min(value, max_value))


def _compact_jsonl_tail(path: Path, *, locked: bool = False) -> bool:
    max_bytes = _env_bytes("HARNESS_RUNTIME_LOG_MAX_BYTES", 10_000_000, min_value=1_000_000, max_value=200_000_000)
    keep_bytes = _env_bytes("HARNESS_RUNTIME_LOG_KEEP_BYTES", 5_000_000, min_value=500_000, max_value=max_bytes)
    try:
        if path.is_symlink() or not path.exists() or path.stat().st_size <= max_bytes:
            return False
        lock_ctx = nullcontext() if locked else _lesson_file_lock(path)
        with lock_ctx:
            if path.is_symlink():
                return False
            size = path.stat().st_size
            if size <= max_bytes:
                return False
            read_flags = os.O_RDONLY
            if hasattr(os, "O_NOFOLLOW"):
                read_flags |= os.O_NOFOLLOW
            fd = os.open(path, read_flags)
            with os.fdopen(fd, "rb") as f:
                if size > keep_bytes:
                    f.seek(-keep_bytes, os.SEEK_END)
                tail = f.read(keep_bytes)
            first_newline = tail.find(b"\n")
            if first_newline >= 0:
                tail = tail[first_newline + 1:]
            marker = {
                "ts": time.time(),
                "tool": "runtime_retention",
                "event": "jsonl_tail_compacted",
                "original_bytes": size,
                "kept_bytes": len(tail),
            }
            payload = (json.dumps(marker, ensure_ascii=False) + "\n").encode("utf-8") + tail
            fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".compact.tmp", dir=str(path.parent))
            tmp = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(payload)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                if tmp.is_symlink():
                    return False
                os.replace(tmp, path)
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
            return True
    except OSError:
        return False
    return False


def _read_jsonl_tail_no_follow(path: Path, limit: int | None = 20) -> list[dict[str, Any]]:
    if path.is_symlink() or not path.exists():
        return []
    try:
        wanted = max(1, min(200, int(limit if limit is not None else 20)))
        max_tail_bytes = _env_bytes(
            "HARNESS_RUNTIME_LOG_READ_TAIL_BYTES",
            5_000_000,
            min_value=64_000,
            max_value=50_000_000,
        )
        lock_ctx = _lesson_file_lock(path)
        with lock_ctx:
            if path.is_symlink():
                return []
            flags = os.O_RDONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(path, flags)
            with os.fdopen(fd, "rb") as f:
                f.seek(0, os.SEEK_END)
                remaining = f.tell()
                chunks: list[bytes] = []
                bytes_read = 0
                newline_count = 0
                while remaining > 0 and bytes_read < max_tail_bytes and newline_count <= wanted:
                    read_size = min(65_536, remaining, max_tail_bytes - bytes_read)
                    remaining -= read_size
                    f.seek(remaining)
                    chunk = f.read(read_size)
                    chunks.append(chunk)
                    bytes_read += len(chunk)
                    newline_count += chunk.count(b"\n")
        data = b"".join(reversed(chunks)).decode("utf-8", errors="replace")
    except (OSError, TypeError, ValueError):
        return []
    rows: list[dict[str, Any]] = []
    for line in reversed(data.splitlines()):
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            redacted = _redact_value(item)
            rows.append(redacted if isinstance(redacted, dict) else item)
            if len(rows) >= wanted:
                break
    return list(reversed(rows))


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    words = len(re.findall(r"\S+", text))
    by_words = int(words * 1.3)
    by_chars = int(len(text) / 4)
    return max(by_words, by_chars)


def _file_budget(path: Path, label: str, category: str) -> dict[str, Any]:
    text = _read_text_safe(path)
    try:
        line_count = text.count("\n") + (1 if text else 0)
        byte_count = path.stat().st_size if path.exists() else 0
    except OSError:
        line_count = 0
        byte_count = 0
    return {
        "label": label,
        "category": category,
        "path": _display_path(str(path)),
        "exists": path.exists(),
        "lines": line_count,
        "bytes": byte_count,
        "estimated_tokens": _estimate_tokens(text),
        "content_hash": hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16] if text else "",
    }


_SECRET_KEY_RE = r"(?:api[_-]?key|access[_-]?key(?:[_-]?id)?|secret(?:[_-]?access[_-]?key)?|token|credential|password|passwd|pwd)"
_SECRET_TEXT_PATTERNS = (
    (re.compile(rf"(?i)(--?[A-Za-z0-9_.-]*{_SECRET_KEY_RE}[A-Za-z0-9_.-]*\b\s*=\s*)(?:'[^']*'|\"[^\"]*\"|[^'\"\s;&|]+)"), r"\1[REDACTED]"),
    (re.compile(rf"(?i)(--?[A-Za-z0-9_.-]*{_SECRET_KEY_RE}[A-Za-z0-9_.-]*\b\s+)(?:'[^']*'|\"[^\"]*\"|[^'\"\s;&|]+)"), r"\1[REDACTED]"),
    (re.compile(rf"(?i)\b([A-Za-z0-9_.-]*{_SECRET_KEY_RE}[A-Za-z0-9_.-]*)\b\s*[:=]\s*(?:'[^']*'|\"[^\"]*\"|[^'\"\s;&|]+)"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)\bAuthorization\s*:\s*Bearer\s+[A-Za-z0-9._~+/=-]+"), "Authorization: Bearer [REDACTED]"),
    (re.compile(r"(?i)\bAuthorization\s*[:=]\s*(?:Bearer\s+)?(?:'[^']*'|\"[^\"]*\"|[^'\"\s;&|]+)"), "Authorization=[REDACTED]"),
    (re.compile(r"(?i)(--?(?:api[_-]?key|token|secret|password)\b\s*(?:=\s*)?)(?:'[^']*'|\"[^\"]*\"|[^'\"\s;&|]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\b\s*[:=]\s*(?:'[^']*'|\"[^\"]*\"|[^'\"\s;&|]+)"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"), "Bearer [REDACTED]"),
    (re.compile(r"\b(?:sk-(?:proj-|ant-api03-)?[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9_]{12,}|github_pat_[A-Za-z0-9_]{12,})\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1[REDACTED]@"),
)


def _redact_secret_text(text: str) -> str:
    redacted = text
    for pattern, replacement in _SECRET_TEXT_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def _redact_value(value: Any, _seen: set[int] | None = None) -> Any:
    if _seen is None:
        _seen = set()
    if isinstance(value, str):
        text = _redact_secret_text(_display_path(value))
        return text[:4000]
    if isinstance(value, list):
        marker = id(value)
        if marker in _seen:
            return "<cycle>"
        _seen.add(marker)
        try:
            return [_redact_value(item, _seen) for item in value[:200]]
        finally:
            _seen.discard(marker)
    if isinstance(value, dict):
        marker = id(value)
        if marker in _seen:
            return "<cycle>"
        _seen.add(marker)
        try:
            redacted: dict[str, Any] = {}
            for k, v in value.items():
                raw_key = str(k)
                clean_key = _redact_secret_text(_display_path(raw_key))[:120]
                if re.search(_SECRET_KEY_RE, raw_key, re.IGNORECASE) or re.search(r"(?i)authorization", raw_key):
                    redacted[clean_key] = "[REDACTED]"
                else:
                    redacted[clean_key] = _redact_value(v, _seen)
            return redacted
        finally:
            _seen.discard(marker)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _redact_secret_text(_display_path(str(value)))[:4000]


def append_run_ledger(entry: dict[str, Any]) -> None:
    event_seed = json.dumps(_redact_value(entry), ensure_ascii=False, sort_keys=True, default=str)
    payload = {
        "ts": time.time(),
        "event_id": hashlib.sha256(f"{time.time()}:{event_seed}".encode("utf-8", errors="replace")).hexdigest()[:16],
        **_redact_value(entry),
    }
    path = _root() / LEDGER_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, ensure_ascii=False, default=str) + "\n"
        with _lesson_file_lock(path):
            if path.is_symlink():
                return
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(path, flags, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            _compact_jsonl_tail(path, locked=True)
    except OSError:
        pass


def _read_ledger(limit: int = 20) -> list[dict[str, Any]]:
    return _read_jsonl_tail_no_follow(_root() / LEDGER_FILE, limit)


def _read_orchestrator(limit: int = 20) -> list[dict[str, Any]]:
    return _read_jsonl_tail_no_follow(_root() / ORCH_FILE, limit)


def _ledger_timeline(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        tool = str(row.get("tool") or "unknown")
        event = str(row.get("event") or row.get("status") or row.get("verdict") or "event")
        files = row.get("files") if isinstance(row.get("files"), list) else []
        out.append({
            "ts": row.get("ts"),
            "event_id": row.get("event_id") or "",
            "tool": tool,
            "event": event,
            "batch_id": row.get("batch_id") or "",
            "goal_id": row.get("goal_id") or "",
            "files": files[:12],
            "summary": row.get("summary") or row.get("task") or row.get("prompt") or "",
            "blockers_count": row.get("blockers_count", 0),
            "failed_tools": row.get("failed_tools") or [],
        })
    return out


def _ledger_workitems(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    workitems: list[dict[str, Any]] = []
    for row in rows:
        blockers = _safe_int(row.get("blockers_count"), 0)
        skipped = row.get("skipped_tools") if isinstance(row.get("skipped_tools"), list) else []
        failed = row.get("failed_tools") if isinstance(row.get("failed_tools"), list) else []
        if blockers or skipped or failed:
            workitems.append({
                "source_event_id": row.get("event_id") or "",
                "batch_id": row.get("batch_id") or "",
                "status": "open" if blockers or failed else "deferred",
                "reason": "blockers_or_failed_tools" if blockers or failed else "deferred_skipped_tools",
                "failed_tools": failed,
                "skipped_tools": skipped[:12],
                "next_action": "Fix blockers/change approach, then rerun a narrower check." if blockers or failed else "Run skipped tools only if they match current task risk.",
            })
    return workitems[:30]


async def run_ledger(limit: int = 20) -> dict[str, Any]:
    """Return recent goal/benchmark runner ledger entries."""
    rows = _read_ledger(limit)
    lessons = read_lessons(limit)
    timeline = _ledger_timeline(rows)
    workitems = _ledger_workitems(rows)
    anti_loop = anti_loop_guard(
        recent_events=rows,
        selected_tools=[],
        failed_tools=[tool for row in rows[-5:] for tool in (row.get("failed_tools") or []) if isinstance(row, dict)],
        batch_id=str(rows[-1].get("batch_id") or "") if rows else "",
    )
    return {
        "status": "completed",
        "entries": rows,
        "entries_count": len(rows),
        "events": rows,
        "events_count": len(rows),
        "timeline": timeline,
        "workitems": workitems,
        "workitems_count": len(workitems),
        "anti_loop_guard": anti_loop,
        "file": _display_path(str(_root() / LEDGER_FILE)),
        "lessons": lessons,
        "lessons_count": len(lessons),
        "lessons_file": _display_path(str(_root() / LESSON_INDEX_FILE)),
        "global_lessons_file": _display_path(get_global_lessons_path()),
        "global_sync_manifest": _display_path(str(Path(get_global_lessons_path()).with_suffix(".manifest.json"))),
        "orchestrator": _read_orchestrator(limit),
        "orchestrator_file": _display_path(str(_root() / ORCH_FILE)),
    }


def _tool_index() -> list[dict[str, Any]]:
    try:
        from tools import _EXPORTS as exports
    except Exception:
        exports = {}
    rows: list[dict[str, Any]] = []
    for name, target in sorted(exports.items()):
        if not isinstance(target, tuple) or len(target) != 2:
            continue
        module, function = target
        rows.append({
            "name": name,
            "module": module,
            "function": function,
            "phase": _tool_phase_for_name(name),
            "verify": f"python -c \"from tools import {name}; print('ok')\"",
            "llm_risk": name in {
                "ask_codebase", "consult", "alt_implementation", "panel_review", "quick_task",
                "suggest_fix", "swarm_debug", "goal_runner",
            },
        })
    native = {
        "finops_stats": ("mcp_server", "finops_stats", "memory_docs_ops", False),
        "list_agents": ("mcp_server", "list_agents", "session_start", False),
        "run_single_agent": ("mcp_server", "run_single_agent", "during_implementation", True),
    }
    existing = {row["name"] for row in rows}
    for name, (module, function, phase, llm_risk) in native.items():
        if name not in existing:
            rows.append({
                "name": name,
                "module": module,
                "function": function,
                "phase": phase,
                "verify": f"python -c \"import mcp_server; print('{name}')\"",
                "llm_risk": llm_risk,
            })
    rows.sort(key=lambda row: str(row.get("name")))
    return rows


def _tool_phase_for_name(name: str) -> str:
    try:
        from .lifecycle import TOOL_PHASE
        return str(TOOL_PHASE.get(name) or "unmapped")
    except Exception:
        return "unknown"


async def response_quality_gate(answer: str = "", task: str = "", mode: str = "safe") -> dict[str, Any]:
    """Static action-first response quality check; does not call 9Router."""
    return _response_quality_gate(answer=answer, task=task, mode=mode)


async def policy_profile(profile: str | None = None) -> dict[str, Any]:
    """Return policy profile defaults for runner/check intensity."""
    flags = load_feature_flags(_get_active_workspace())
    active_profile = str(flags.get("profile") or "balanced").strip().lower() or "balanced"
    key = str(profile if profile is not None else active_profile).strip().lower()
    if key not in POLICY_PROFILES:
        return {"error": "invalid_argument", "detail": f"profile must be one of: {', '.join(POLICY_PROFILES)}"}
    raw_settings = POLICY_PROFILES[key]
    canonical = str(raw_settings.get("alias_for") or key)
    settings = POLICY_PROFILES.get(canonical, raw_settings)
    intelligence = orchestrate(stage="policy_profile", files=[], diff="", task=f"profile {canonical}", mode=settings.get("mode", "safe"))
    return {
        "status": "completed",
        "profile": canonical,
        "active_profile": active_profile,
        "requested_profile": key,
        "settings": settings,
        "profiles": POLICY_PROFILES,
        "rule": "balanced/review use mode=safe; only heavy/max/prod/paranoid use mode=max.",
        "orchestrator": intelligence,
    }


def _lock_status() -> dict[str, Any]:
    path = _root() / RUNNER_LOCK_FILE
    data = _read_lock(path) if path.exists() else {}
    return {"locked": path.exists(), "path": _display_path(str(path)), "owner": _redact_value(data)}


async def goal_runner_control(action: str = "status", prompt: str | None = None, mode: str = "max", dry_run: bool = False) -> dict[str, Any]:
    """Status/resume/cancel-stale wrapper for direct goal runner."""
    action = (action or "status").strip().lower()
    state = load_goal_state()
    if action == "status":
        return {"status": "completed", "goal": state.to_dict() if state else None, "lock": _lock_status(), "ledger": _read_ledger(5)}
    if action == "cancel_stale":
        lock = _lock_status()
        lock_path = _root() / RUNNER_LOCK_FILE
        owner = lock.get("owner") or {}
        pid = _safe_int(owner.get("pid"), 0) if isinstance(owner, dict) else 0
        if lock["locked"] and pid > 0:
            from .runner import _pid_alive

            if _pid_alive(pid):
                return {"status": "noop", "reason": "lock owner is still alive", "lock": lock}
            try:
                lock_path.unlink()
                return {"status": "cancelled_stale_lock", "lock": lock}
            except OSError as exc:
                return {"status": "failed", "error": str(exc), "lock": lock}
        return {"status": "noop", "reason": "lock has owner metadata or is not present", "lock": lock}
    if action == "resume":
        if not state and not prompt:
            return {"error": "invalid_argument", "detail": "No active goal to resume; provide prompt."}
        from .runner import goal_runner

        return await goal_runner(prompt or state.goal, mode=mode, dry_run=dry_run, resume=True)
    return {"error": "invalid_argument", "detail": "action must be one of: status, resume, cancel_stale"}


async def agent_adapters() -> dict[str, Any]:
    """List supported coding-agent CLI adapters and detection state."""
    adapters = {
        "claude": {"command": ["claude", "-p", "{prompt}"], "available": bool(shutil.which("claude"))},
        "gemini": {"command": ["gemini", "-p", "{prompt}"], "available": bool(shutil.which("gemini"))},
        "codex": {"command": ["codex", "exec", "{prompt}"], "available": bool(shutil.which("codex"))},
        "custom": {"env": "HARNESS_GOAL_AGENT_CMD", "available": bool(os.getenv("HARNESS_GOAL_AGENT_CMD"))},
    }
    return {"status": "completed", "adapters": adapters}


async def context_auditor(question: str = "", files: list[str] | None = None, context: str | None = None) -> dict[str, Any]:
    """Audit assembled context size, warning count, and likely usefulness without calling 9Router."""
    ctx, warnings = _assemble_context(files=files, context=context or question)
    size = len(ctx.encode("utf-8", errors="replace"))
    has_citations = ":1:" in ctx or any(f"`{f}`" in ctx for f in files or [])
    verdict = "lean"
    if size > 350_000:
        verdict = "too_large"
    elif files and not ctx:
        verdict = "missing"
    elif warnings:
        verdict = "review_warnings"
    return {
        "status": "completed",
        "verdict": verdict,
        "bytes": size,
        "warnings": warnings,
        "warnings_count": len(warnings),
        "files": files or [],
        "has_goal_context": "=== GOAL PROGRESS ===" in ctx,
        "has_line_context": has_citations,
    }


async def ask_codebase_health(question: str = "harness codebase health", files: list[str] | None = None, context: str | None = None) -> dict[str, Any]:
    """Dry-run the local ask_codebase context path to catch overlarge/weak context before 9Router."""
    workspace = resolve_workspace_for_files(files or []) if files else {
        "active_workspace": _get_active_workspace(),
        "resolved_workspace": _get_active_workspace(),
        "source": "active",
        "requested_files": 0,
        "matched_files": 0,
        "candidates_checked": 0,
        "switched": False,
        "warnings": [],
    }
    file_context = ""
    file_warnings: list[str] = []
    files_loaded = 0
    scope = (
        workspace_scope(str(workspace.get("resolved_workspace") or _get_active_workspace()))
        if workspace.get("switched")
        else nullcontext()
    )
    with scope:
        if files:
            file_context, file_warnings, files_loaded = read_workspace_files(files)
        audit = await context_auditor(question=question, files=files, context=context)
    advice = []
    warnings = list(workspace.get("warnings") or []) + file_warnings
    if audit["verdict"] == "too_large":
        advice.append("Narrow files or rely on ask_codebase auto-selection before 9Router.")
    if audit["warnings_count"] or warnings:
        advice.append("Review warnings; skipped files may remove needed evidence.")
    if files and files_loaded == 0:
        advice.append("No requested files loaded; check active/resolved workspace before calling 9Router.")
    if not advice:
        advice.append("Context path looks usable; 9Router timeout risk is mostly model/quota, not local context assembly.")
    return {
        "status": "completed",
        "workspace": {
            "active_workspace": workspace.get("active_workspace"),
            "resolved_workspace": workspace.get("resolved_workspace"),
            "source": workspace.get("source"),
            "matched_files": workspace.get("matched_files"),
            "requested_files": workspace.get("requested_files"),
            "switched": workspace.get("switched"),
        },
        "files_loaded": files_loaded,
        "warnings": warnings,
        "audit": audit,
        "file_context_bytes": len(file_context.encode("utf-8", errors="replace")),
        "advice": advice,
    }


async def patch_safety_check(patch: str, files: list[str] | None = None) -> dict[str, Any]:
    """Apply a patch in an isolated git worktree and run local tests; never mutates the main tree."""
    if not isinstance(patch, str) or not patch.strip():
        return {"error": "invalid_argument", "detail": "patch is required"}
    from .core import _apply_and_test_isolated

    ok, message, test_log = _apply_and_test_isolated(patch, files)
    return {"status": "completed", "safe": ok, "message": message, "test_log": test_log[-4000:]}


async def benchmark_runner(tasks: list[str] | None = None, mode: str = "safe", dry_run: bool = True) -> dict[str, Any]:
    """Run a tiny benchmark suite through goal_runner; dry-run by default."""
    from .runner import goal_runner

    mode = (mode or "safe").strip().lower()
    if mode not in {"safe", "max"}:
        return {"error": "invalid_argument", "detail": "mode must be one of: safe, max"}
    tasks = [str(t).strip() for t in (tasks or []) if str(t).strip()] or [
        "Audit context injection for one file",
        "Run production readiness smoke",
        "Check goal runner status",
    ]
    results = []
    started = time.time()
    for task in tasks[:50]:
        res = await goal_runner(task, mode=mode, dry_run=dry_run, max_iterations=1, final_prod_gate=False)
        results.append({"task": task, "status": res.get("status")})
    summary = {
        "tasks": len(results),
        "completed": sum(1 for r in results if r["status"] == "completed"),
        "blocked": sum(1 for r in results if str(r["status"]).startswith("blocked")),
        "duration_ms": int((time.time() - started) * 1000),
        "effective_mode": mode,
        "dry_run": dry_run,
        "rubric": RESPONSE_QUALITY_RUBRIC,
        "release_gate": "no correctness/safety regression, no open blockers, and weighted score should beat baseline before adopting a new workflow",
    }
    append_run_ledger({"tool": "benchmark_runner", "summary": summary, "results": results})
    return {"status": "completed", "summary": summary, "results": results}


def _load_install_manifest() -> dict[str, Any]:
    path = HARNESS_ROOT / INSTALL_MANIFEST_FILE
    data = _read_json_safe(path)
    if not data:
        return {"version": 0, "targets": {}, "modules": {}, "profiles": {}}
    for key in ("targets", "modules", "profiles"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    return data


async def install_manifest(action: str = "summary", profile: str = "standard", target: str | None = None) -> dict[str, Any]:
    """Inspect the static setup manifest and render a dry-run install/check plan."""
    manifest = _load_install_manifest()
    action = (action or "summary").strip().lower()
    profile = (profile or "standard").strip().lower()
    target = (target or "").strip().lower() or None
    profiles = manifest.get("profiles", {})
    targets = manifest.get("targets", {})
    modules = manifest.get("modules", {})
    manifest_path = HARNESS_ROOT / INSTALL_MANIFEST_FILE

    if action not in {"summary", "list", "plan", "check"}:
        return {"error": "invalid_argument", "detail": "action must be one of: summary, list, plan, check"}
    if target and target not in targets:
        return {"error": "invalid_argument", "detail": f"target must be one of: {', '.join(sorted(targets))}"}
    if profile not in profiles and action in {"plan", "check"}:
        return {"error": "invalid_argument", "detail": f"profile must be one of: {', '.join(sorted(profiles))}"}

    if action in {"summary", "list"}:
        return {
            "status": "completed",
            "manifest": _display_path(str(manifest_path)),
            "version": manifest.get("version"),
            "profiles": {
                key: {
                    "description": value.get("description", ""),
                    "modules": value.get("modules", []),
                }
                for key, value in sorted(profiles.items())
            },
            "targets": {
                key: {
                    "description": value.get("description", ""),
                    "modules": value.get("modules", []),
                    "required_files": value.get("required_files", []),
                }
                for key, value in sorted(targets.items())
            },
            "modules": modules,
            "tool_index_summary": {
                "tool_count": len(_tool_index()),
                "schema": "tool_index.v1",
                "source": "tools._EXPORTS + lifecycle.TOOL_PHASE",
            },
        }

    selected_modules = set(profiles.get(profile, {}).get("modules", []))
    selected_targets = {target: targets[target]} if target else targets
    operations = []
    missing_required_files = []
    for target_id, target_cfg in sorted(selected_targets.items()):
        target_modules = set(target_cfg.get("modules", []))
        effective_modules = sorted(selected_modules.intersection(target_modules))
        skipped_modules = sorted(selected_modules - target_modules)
        required_files = []
        for raw_path in target_cfg.get("required_files", []):
            path = _expand_user_path(str(raw_path))
            exists = path.exists()
            required_files.append({
                "path": str(raw_path),
                "display_path": _display_path(str(path)),
                "exists": exists,
            })
            if not exists:
                missing_required_files.append({"target": target_id, "path": str(raw_path)})
        operations.append({
            "target": target_id,
            "description": target_cfg.get("description", ""),
            "selected_modules": effective_modules,
            "skipped_modules": skipped_modules,
            "required_files": required_files,
            "installer": "python merge_settings.py plus harness-full-setup.bat for dependencies/startup task",
        })
    return {
        "status": "completed",
        "manifest": _display_path(str(manifest_path)),
        "profile": profile,
        "target": target or "all",
        "valid": not missing_required_files if action == "check" else True,
        "missing_required_files": missing_required_files,
        "operations": operations,
        "tool_index_summary": {
            "tool_count": len(_tool_index()),
            "known_phases": sorted({row.get("phase") for row in _tool_index()}),
            "llm_risk_tools": [row["name"] for row in _tool_index() if row.get("llm_risk")][:20],
        },
        "note": "Dry-run only; this tool never writes agent configs or changes harness.features.json.",
    }


def _extract_json_mcp_servers(path: Path, harness: str) -> list[dict[str, Any]]:
    data = _read_json_safe(path)
    servers = data.get("mcpServers") or data.get("servers") or {}
    if not isinstance(servers, dict):
        return []
    rows = []
    for name, cfg in sorted(servers.items()):
        if not isinstance(cfg, dict):
            continue
        env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
        args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
        command = str(cfg.get("command") or "")
        url = str(cfg.get("url") or cfg.get("endpoint") or "")
        transport = str(cfg.get("transport") or ("http" if url else "stdio"))
        rows.append({
            "name": str(name),
            "harness": harness,
            "source": _display_path(str(path)),
            "transport": transport,
            "command": command,
            "args": [str(arg) for arg in args],
            "url": url,
            "enabled": cfg.get("disabled") is not True and cfg.get("enabled") is not False,
            "env_keys": sorted(str(key) for key in env.keys()),
            "has_secrets": bool(env),
        })
    return rows


def _parse_toml_value(raw: str) -> Any:
    raw = raw.strip().rstrip(",")
    if raw.startswith('"') and raw.endswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw.strip('"')
    if raw.startswith("[") and raw.endswith("]"):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return [part.strip().strip('"') for part in raw.strip("[]").split(",") if part.strip()]
    if raw.lower() in {"true", "false"}:
        return raw.lower() == "true"
    return raw


def _codex_server_row(name: str, cfg: dict[str, Any], source: Path) -> dict[str, Any]:
    args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
    env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
    return {
        "name": str(name),
        "harness": "codex",
        "source": _display_path(str(source)),
        "transport": str(cfg.get("transport") or ("http" if cfg.get("url") else "stdio")),
        "command": str(cfg.get("command") or ""),
        "args": [str(arg) for arg in args],
        "url": str(cfg.get("url") or ""),
        "enabled": cfg.get("disabled") is not True,
        "env_keys": sorted(str(key) for key in env.keys()),
        "has_secrets": bool(env),
    }


def _extract_codex_mcp_servers(path: Path) -> list[dict[str, Any]]:
    text = _read_text_safe(path)
    if not text:
        return []
    try:
        import tomllib

        parsed = tomllib.loads(text)
        servers = parsed.get("mcp_servers") if isinstance(parsed, dict) else {}
        if isinstance(servers, dict):
            rows = [
                _codex_server_row(str(name), cfg, path)
                for name, cfg in sorted(servers.items())
                if isinstance(cfg, dict)
            ]
            if rows:
                return rows
    except Exception:
        pass
    rows = []
    pattern = re.compile(r'(?ms)^\s*\[mcp_servers\.(?:"([^"]+)"|([A-Za-z0-9_.-]+))\]\s*\n(.*?)(?=^\s*\[|\Z)')
    for match in pattern.finditer(text):
        name = match.group(1) or match.group(2) or ""
        body = match.group(3)
        cfg: dict[str, Any] = {}
        for line in body.splitlines():
            clean = line.split("#", 1)[0].strip()
            if "=" not in clean:
                continue
            key, value = clean.split("=", 1)
            cfg[key.strip()] = _parse_toml_value(value)
        rows.append(_codex_server_row(name, cfg, path))
    return rows


def _server_fingerprint(server: dict[str, Any]) -> str:
    payload = {
        "transport": server.get("transport"),
        "command": server.get("command"),
        "args": server.get("args", []),
        "url": server.get("url", ""),
        "enabled": server.get("enabled", True),
    }
    return json.dumps(payload, sort_keys=True)


def _all_mcp_servers() -> list[dict[str, Any]]:
    home = Path.home()
    candidates = [
        ("claude", home / ".claude" / "claude_mcp_config.json", "json"),
        ("gemini", home / ".gemini" / "config" / "mcp_config.json", "json"),
        ("antigravity", home / ".gemini" / "antigravity-ide" / "mcp_config.json", "json"),
        ("workspace", _root() / ".mcp.json", "json"),
        ("codex", home / ".codex" / "config.toml", "toml"),
    ]
    servers: list[dict[str, Any]] = []
    for harness, path, kind in candidates:
        if kind == "toml":
            servers.extend(_extract_codex_mcp_servers(path))
        else:
            servers.extend(_extract_json_mcp_servers(path, harness))
    return servers


def _antigravity_scratch_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity-ide" / "scratch" / "agent-harness"


def _first_mcp_server_arg(command_line: str) -> str:
    try:
        tokens = shlex.split(command_line, posix=(os.name != "nt"))
    except ValueError:
        tokens = re.findall(r'"[^"]+"|\'[^\']+\'|\S+', command_line)
    for idx, token in enumerate(tokens):
        clean = str(token).strip().strip('"').strip("'")
        prev = str(tokens[idx - 1]).strip() if idx > 0 else ""
        if re.search(r"(?i)^--?(note|comment|description|message|focus|label|name)$", prev):
            continue
        if clean.replace("\\", "/").lower().endswith("mcp_server.py"):
            return clean
    return ""


def _compare_path_text(value: str | Path) -> str:
    text = str(value).replace("\\", "/")
    return text.lower() if os.name == "nt" else text


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int, *, min_value: int = 0, max_value: int | None = None) -> int:
    value = _safe_int(os.getenv(name), default)
    value = max(min_value, value)
    if max_value is not None:
        value = min(value, max_value)
    return value


def _env_float(name: str, default: float, *, min_value: float = 0.0, max_value: float | None = None) -> float:
    value = _safe_float(os.getenv(name), default)
    value = max(min_value, value)
    if max_value is not None:
        value = min(value, max_value)
    return value


def _parse_process_ts(value: Any) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    match = re.search(r"/Date\((\d+)", text)
    if match:
        return int(match.group(1)) / 1000.0
    match = re.search(r"(\d{14})\.", text)
    if match:
        try:
            return time.mktime(time.strptime(match.group(1), "%Y%m%d%H%M%S"))
        except (OverflowError, ValueError):
            return 0.0
    iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return datetime.fromisoformat(iso_text).timestamp()
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        return time.mktime(time.strptime(text[:19], "%Y-%m-%d %H:%M:%S"))
    except (OverflowError, ValueError):
        pass
    return 0.0


def _classify_mcp_process(pid: Any, name: Any, command_line: str, executable: str = "", cwd: str = "") -> dict[str, Any]:
    expected_path = HARNESS_SERVER_FILE.resolve()
    normalized = command_line.replace("\\", "/").lower()
    executable_norm = _compare_path_text(executable)
    cwd_text = str(cwd or "")
    cwd_norm = _compare_path_text(cwd_text)
    first_mcp = _first_mcp_server_arg(command_line)
    has_mcp_server = bool(first_mcp)
    scratch_dir_norm = _compare_path_text(_antigravity_scratch_dir())
    scratch = executable_norm == scratch_dir_norm or executable_norm.startswith(scratch_dir_norm + "/")
    scratch = scratch or cwd_norm == scratch_dir_norm or cwd_norm.startswith(scratch_dir_norm + "/")
    current_repo = False
    relative_mcp = bool(first_mcp and not Path(first_mcp).is_absolute())
    if first_mcp:
        try:
            candidate = Path(first_mcp)
            if not candidate.is_absolute() and cwd_text:
                candidate = Path(cwd_text) / candidate
            candidate_norm = _compare_path_text(candidate.resolve())
            if candidate.resolve() == expected_path and (not relative_mcp or cwd_text):
                current_repo = True
        except (OSError, RuntimeError):
            candidate_norm = _compare_path_text(first_mcp)
            expected_norm = _compare_path_text(expected_path)
            current_repo = not relative_mcp and candidate_norm == expected_norm
        scratch = scratch or candidate_norm == scratch_dir_norm or candidate_norm.startswith(scratch_dir_norm + "/")
    ambiguous = has_mcp_server and not current_repo and not scratch
    ambiguous_reason = "relative_path_unknown_cwd" if ambiguous and relative_mcp and not cwd_text else ("unknown_mcp_server_path" if ambiguous else "")
    return {
        "pid": _safe_int(pid),
        "name": name,
        "scratch": scratch,
        "current_repo": current_repo,
        "ambiguous": ambiguous,
        "ambiguous_reason": ambiguous_reason,
        "cwd": _display_path(cwd_text) if cwd_text else "",
        "command": _redact_secret_text(_display_path(command_line)),
    }


def _live_pid_set() -> set[int]:
    if os.name == "nt":
        rc, out, _err = _run_cmd_safe(
            ["powershell", "-NoProfile", "-Command", "Get-Process | Select-Object -ExpandProperty Id"],
            cwd=str(HARNESS_ROOT),
            timeout=8,
        )
        if rc != 0:
            return set()
        return {_safe_int(line) for line in out.splitlines() if _safe_int(line)}
    pids: set[int] = set()
    proc = Path("/proc")
    if proc.exists():
        for path in proc.iterdir():
            if path.name.isdigit():
                pids.add(int(path.name))
        return pids
    rc, out, _err = _run_cmd_safe(["ps", "-eo", "pid="], cwd=str(HARNESS_ROOT), timeout=8)
    if rc != 0:
        return set()
    return {_safe_int(line) for line in out.splitlines() if _safe_int(line)}


def _mcp_process_dir() -> Path:
    try:
        return Path.home() / ".agent-harness" / MCP_PROCESS_DIR_NAME
    except RuntimeError:
        return HARNESS_ROOT / ".harness_cache" / MCP_PROCESS_DIR_NAME


def _mcp_heartbeat_file(pid: int | None = None) -> Path:
    return _mcp_process_dir() / f"{pid or os.getpid()}.json"


def _harness_runtime_mtime() -> float:
    """Latest mtime for files an already-running MCP process may have imported."""
    candidates = [
        HARNESS_SERVER_FILE,
        HARNESS_ROOT / "support_tools.py",
        HARNESS_ROOT / "runtime_flags.py",
        HARNESS_ROOT / "config.py",
    ]
    tools_dir = HARNESS_ROOT / "tools"
    try:
        candidates.extend(path for path in tools_dir.glob("*.py") if path.is_file())
    except OSError:
        pass
    latest = 0.0
    for path in candidates:
        try:
            latest = max(latest, path.stat().st_mtime)
        except OSError:
            continue
    return latest


def mcp_process_heartbeat(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Write a tiny per-process heartbeat so stale MCP processes are identifiable."""
    workspace = Path(root).expanduser().resolve() if root is not None else _root()
    payload = {
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "server_file": str(HARNESS_SERVER_FILE.resolve()),
        "workspace": str(workspace),
        "heartbeat_ts": time.time(),
        "started_marker": os.getenv("HARNESS_MCP_STARTED_MARKER", ""),
        "schema": "agent-harness.mcp-process-heartbeat.v1",
    }
    try:
        process_dir = _mcp_process_dir()
        process_dir.mkdir(parents=True, exist_ok=True)
        path = _mcp_heartbeat_file()
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        tmp.replace(path)
        return {"status": "completed", "heartbeat_file": _display_path(str(path)), "pid": os.getpid()}
    except OSError as exc:
        return {"status": "degraded", "error": f"{type(exc).__name__}: {exc}", "pid": os.getpid()}


def _read_mcp_heartbeats(live_pids: set[int] | None = None) -> dict[int, dict[str, Any]]:
    live_pids = live_pids or set()
    heartbeats: dict[int, dict[str, Any]] = {}
    try:
        process_dir = _mcp_process_dir()
        process_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return heartbeats
    for path in process_dir.glob("*.json"):
        pid = _safe_int(path.stem)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict) or not pid:
            continue
        if live_pids and pid not in live_pids:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        heartbeats[pid] = data
    return heartbeats


def _terminate_pid_tree(pid: int) -> tuple[bool, str]:
    if pid <= 0 or pid == os.getpid():
        return False, "refuse_current_or_invalid_pid"
    if os.name == "nt":
        rc, out, err = _run_cmd_safe(["taskkill", "/PID", str(pid), "/T", "/F"], cwd=str(HARNESS_ROOT), timeout=8)
        return rc == 0, (out or err).strip()[:500]
    try:
        os.kill(pid, 15)
        return True, "SIGTERM sent"
    except ProcessLookupError:
        return True, "already exited"
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _runtime_mcp_processes() -> dict[str, Any]:
    processes: list[dict[str, Any]] = []
    if os.name == "nt":
        ps = (
            "$needle = 'mcp_' + 'server.py'; "
            "Get-CimInstance Win32_Process | "
            "Where-Object { ($_.Name -in @('python.exe','pythonw.exe','cmd.exe','node.exe')) -and "
            "$_.CommandLine -and ($_.CommandLine -like \"*$needle*\") } | "
            "Select-Object ProcessId,ParentProcessId,Name,CommandLine,ExecutablePath,CreationDate | ConvertTo-Json -Compress"
        )
        rc, out, err = _run_cmd_safe(["powershell", "-NoProfile", "-Command", ps], cwd=str(HARNESS_ROOT), timeout=8)
        if rc != 0:
            return {"status": "error", "error": err or out, "processes": []}
        if out.strip():
            try:
                data = json.loads(out)
                rows = data if isinstance(data, list) else [data]
            except json.JSONDecodeError:
                rows = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                processes.append(_classify_mcp_process(
                    row.get("ProcessId"),
                    row.get("Name"),
                    str(row.get("CommandLine") or ""),
                    str(row.get("ExecutablePath") or ""),
                ))
                processes[-1]["parent_pid"] = _safe_int(row.get("ParentProcessId"))
                processes[-1]["created_ts"] = _parse_process_ts(row.get("CreationDate"))
    else:
        rc, out, err = _run_cmd_safe(["ps", "-eo", "pid=,etimes=,comm=,args="], cwd=str(HARNESS_ROOT), timeout=8)
        if rc != 0:
            return {"status": "error", "error": err or out, "processes": []}
        for line in out.splitlines():
            if "mcp_server.py" not in line:
                continue
            parts = line.strip().split(None, 3)
            if len(parts) < 4:
                continue
            cwd = ""
            try:
                cwd = os.readlink(f"/proc/{int(parts[0])}/cwd")
            except (OSError, ValueError, TypeError):
                cwd = ""
            processes.append(_classify_mcp_process(parts[0], parts[2], parts[3], cwd=cwd))
            try:
                stat = Path(f"/proc/{int(parts[0])}/stat").read_text(encoding="utf-8", errors="replace")
                ppid = stat.split()[3]
            except (OSError, ValueError, IndexError):
                ppid = ""
            processes[-1]["parent_pid"] = _safe_int(ppid)
            etimes = _safe_float(parts[1], 0.0)
            processes[-1]["created_ts"] = max(0.0, time.time() - etimes) if etimes else 0.0
    live_process_pids = {_safe_int(item.get("pid")) for item in processes if _safe_int(item.get("pid"))}
    heartbeats = _read_mcp_heartbeats(live_process_pids)
    expected_server = _compare_path_text(HARNESS_SERVER_FILE.resolve())
    target_workspace = _compare_path_text(_root())
    now = time.time()
    served_workspace_counts: dict[str, int] = {}
    for item in processes:
        pid = _safe_int(item.get("pid"))
        heartbeat = heartbeats.get(pid) or {}
        hb_server = _compare_path_text(heartbeat.get("server_file") or "")
        valid_hb = bool(
            heartbeat
            and hb_server == expected_server
            and _safe_int(heartbeat.get("pid"), pid) == pid
        )
        hb_workspace = _compare_path_text(heartbeat.get("workspace") or "") if valid_hb else ""
        if hb_workspace:
            served_workspace_counts[hb_workspace] = served_workspace_counts.get(hb_workspace, 0) + 1
        hb_ts = _safe_float(heartbeat.get("heartbeat_ts"), 0.0)
        hb_age = max(0.0, now - hb_ts) if hb_ts else None
        item["heartbeat_present"] = bool(heartbeat)
        item["heartbeat_valid"] = valid_hb
        item["heartbeat_workspace"] = _display_path(str(heartbeat.get("workspace") or "")) if heartbeat.get("workspace") else ""
        item["heartbeat_same_workspace"] = bool(valid_hb and hb_workspace == target_workspace)
        item["heartbeat_age_seconds"] = round(hb_age, 1) if hb_age is not None else None
    served_current_workspace_count = sum(1 for item in processes if item.get("heartbeat_same_workspace"))
    return {
        "status": "completed",
        "process_count": len(processes),
        "scratch_process_count": sum(1 for item in processes if item.get("scratch")),
        "current_repo_process_count": sum(1 for item in processes if item.get("current_repo")),
        "served_workspace_process_count": sum(served_workspace_counts.values()),
        "served_current_workspace_process_count": served_current_workspace_count,
        "ambiguous_process_count": sum(1 for item in processes if item.get("ambiguous")),
        "unresolved_relative_process_count": sum(1 for item in processes if item.get("ambiguous_reason") == "relative_path_unknown_cwd"),
        "processes": processes,
        "note": (
            "current_repo_process_count is the harness server install path; served_current_workspace_process_count is the repo/session actually served by heartbeat. "
            "Multiple MCP processes can be normal when several agent sessions are open. "
            "Scratch or ambiguous mcp_server.py processes are stale/suspicious and should be stopped/quarantined."
        ),
    }


def _mcp_janitor_plan(
    runtime: dict[str, Any],
    *,
    max_per_repo: int,
    stale_seconds: float,
    no_heartbeat_seconds: float,
    parent_dead_seconds: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    max_per_repo = max(1, min(int(max_per_repo), 24))
    stale_seconds = max(30.0, min(float(stale_seconds), 7200.0))
    no_heartbeat_seconds = max(30.0, min(float(no_heartbeat_seconds), 7200.0))
    parent_dead_seconds = max(5.0, min(float(parent_dead_seconds), 1800.0))

    now = time.time()
    live_pids = _live_pid_set()
    heartbeats = _read_mcp_heartbeats(live_pids)
    processes = [item for item in runtime.get("processes", []) if isinstance(item, dict)]
    current_pid = os.getpid()
    target_workspace = _compare_path_text(_root())
    expected_server = _compare_path_text(HARNESS_SERVER_FILE.resolve())
    runtime_mtime = _harness_runtime_mtime()
    current_repo_count = sum(1 for item in processes if item.get("current_repo"))
    foreign_workspace_stale_seconds = max(stale_seconds * 4, 1800.0)
    workspace_counts: dict[str, int] = {}
    unknown_workspace_count = 0
    hydrated: list[tuple[dict[str, Any], dict[str, Any], bool, str]] = []
    for item in processes:
        pid = _safe_int(item.get("pid"))
        heartbeat = heartbeats.get(pid) or {}
        hb_server = _compare_path_text(heartbeat.get("server_file") or "")
        valid_hb = bool(
            heartbeat
            and hb_server == expected_server
            and _safe_int(heartbeat.get("pid"), pid) == pid
        )
        hb_workspace = _compare_path_text(heartbeat.get("workspace") or "") if valid_hb else ""
        if valid_hb and hb_workspace:
            workspace_counts[hb_workspace] = workspace_counts.get(hb_workspace, 0) + 1
        elif item.get("current_repo"):
            unknown_workspace_count += 1
        hydrated.append((item, heartbeat, valid_hb, hb_workspace))

    candidates: list[dict[str, Any]] = []
    observed: list[dict[str, Any]] = []
    for item, heartbeat, valid_hb, hb_workspace in hydrated:
        pid = _safe_int(item.get("pid"))
        if not pid:
            continue
        created_ts = _safe_float(item.get("created_ts"), 0.0)
        age = max(0.0, now - created_ts) if created_ts else 0.0
        parent_pid = _safe_int(item.get("parent_pid"))
        parent_dead = bool(parent_pid and live_pids and parent_pid not in live_pids)
        hb_ts = _safe_float(heartbeat.get("heartbeat_ts"), 0.0)
        hb_age = max(0.0, now - hb_ts) if hb_ts else None
        same_workspace = bool(valid_hb and hb_workspace == target_workspace)
        workspace_process_count = workspace_counts.get(hb_workspace, 0) if valid_hb and hb_workspace else 0
        reasons: list[str] = []
        if pid == current_pid:
            observed.append({**item, "janitor": "current_process", "heartbeat_age_seconds": hb_age})
            continue
        if item.get("scratch") and age >= parent_dead_seconds:
            reasons.append("legacy_antigravity_scratch_process")
        proven_parent_dead_owner = bool(
            item.get("scratch")
            or same_workspace
            or (item.get("current_repo") and valid_hb and hb_workspace)
        )
        if parent_dead and age >= parent_dead_seconds and proven_parent_dead_owner:
            reasons.append("parent_process_dead")
        if (
            same_workspace
            and hb_age is not None
            and hb_age >= stale_seconds
            and workspace_process_count > max_per_repo
        ):
            reasons.append("heartbeat_stale_over_workspace_cap")
        if (
            same_workspace
            and item.get("current_repo")
            and hb_age is not None
            and hb_age >= stale_seconds
            and runtime_mtime
            and created_ts
            and created_ts < runtime_mtime
        ):
            reasons.append("outdated_stale_mcp_process")
        if (
            item.get("current_repo")
            and not valid_hb
            and unknown_workspace_count > max_per_repo
            and age >= no_heartbeat_seconds
        ):
            reasons.append("no_heartbeat_over_unknown_process_cap")
        if (
            item.get("current_repo")
            and valid_hb
            and hb_workspace
            and not same_workspace
            and hb_age is not None
            and hb_age >= foreign_workspace_stale_seconds
            and current_repo_count > max_per_repo
        ):
            reasons.append("foreign_workspace_heartbeat_stale_over_harness_cap")
        plan_item = {
            **item,
            "age_seconds": round(age, 1) if age else None,
            "parent_dead": parent_dead,
            "heartbeat_present": bool(heartbeat),
            "heartbeat_valid": valid_hb,
            "heartbeat_same_workspace": same_workspace,
            "heartbeat_workspace": _display_path(str(heartbeat.get("workspace") or "")) if heartbeat.get("workspace") else "",
            "workspace_process_count": workspace_process_count or None,
            "heartbeat_age_seconds": round(hb_age, 1) if hb_age is not None else None,
            "janitor_reasons": reasons,
        }
        observed.append(plan_item)
        if reasons:
            candidates.append(plan_item)
    hard_candidates = [
        item for item in candidates
        if any(reason in item.get("janitor_reasons", []) for reason in ("legacy_antigravity_scratch_process", "parent_process_dead", "outdated_stale_mcp_process"))
    ]
    hard_same_workspace = sum(1 for item in hard_candidates if item.get("heartbeat_same_workspace"))
    hard_unknown_workspace = sum(1 for item in hard_candidates if not item.get("heartbeat_valid") and item.get("current_repo"))
    workspace_over_cap = max(0, workspace_counts.get(target_workspace, 0) - hard_same_workspace - max_per_repo)
    unknown_over_cap = max(0, unknown_workspace_count - hard_unknown_workspace - max_per_repo)
    stale_hb_candidates = [
        item for item in candidates
        if "heartbeat_stale_over_workspace_cap" in item.get("janitor_reasons", [])
        and item not in hard_candidates
    ]
    stale_hb_candidates.sort(key=lambda item: _safe_float(item.get("heartbeat_age_seconds"), 0.0), reverse=True)
    no_hb_candidates = [
        item for item in candidates
        if "no_heartbeat_over_unknown_process_cap" in item.get("janitor_reasons", [])
        and item not in hard_candidates
    ]
    no_hb_candidates.sort(key=lambda item: _safe_float(item.get("created_ts"), 0.0))
    foreign_stale_candidates = [
        item for item in candidates
        if "foreign_workspace_heartbeat_stale_over_harness_cap" in item.get("janitor_reasons", [])
        and item not in hard_candidates
    ]
    foreign_stale_candidates.sort(key=lambda item: _safe_float(item.get("heartbeat_age_seconds"), 0.0), reverse=True)
    hard_current_repo = sum(1 for item in hard_candidates if item.get("current_repo"))
    foreign_over_cap = max(0, current_repo_count - hard_current_repo - max_per_repo)
    selected = (
        hard_candidates
        + stale_hb_candidates[:workspace_over_cap]
        + no_hb_candidates[:unknown_over_cap]
        + foreign_stale_candidates[:foreign_over_cap]
    )
    return selected, observed


def mcp_process_janitor(
    dry_run: bool = True,
    root: str | os.PathLike[str] | None = None,
    max_per_repo: int | None = None,
    stale_seconds: float | None = None,
    no_heartbeat_seconds: float | None = None,
    parent_dead_seconds: float | None = None,
    kill_scope: str = "all",
) -> dict[str, Any]:
    """Detect and optionally stop stale duplicate mcp_server.py processes."""
    workspace_token = workspace_scope(Path(root).expanduser().resolve()) if root is not None else nullcontext()
    with workspace_token:
        mcp_process_heartbeat(root=root)
        runtime = _runtime_mcp_processes()
        if runtime.get("status") != "completed":
            return {"status": "degraded", "error": runtime.get("error"), "runtime": runtime, "killed": []}
        max_count = max_per_repo if max_per_repo is not None else _env_int("HARNESS_MCP_MAX_PROCESSES_PER_REPO", 3, min_value=1, max_value=24)
        stale = stale_seconds if stale_seconds is not None else _env_float("HARNESS_MCP_PROCESS_STALE_SECONDS", 300.0, min_value=30.0, max_value=7200.0)
        no_hb = no_heartbeat_seconds if no_heartbeat_seconds is not None else _env_float("HARNESS_MCP_NO_HEARTBEAT_SECONDS", 180.0, min_value=30.0, max_value=7200.0)
        parent_dead = parent_dead_seconds if parent_dead_seconds is not None else _env_float("HARNESS_MCP_PARENT_DEAD_SECONDS", 30.0, min_value=5.0, max_value=1800.0)
        max_count = max(1, min(int(max_count), 24))
        stale = max(30.0, min(float(stale), 7200.0))
        no_hb = max(30.0, min(float(no_hb), 7200.0))
        parent_dead = max(5.0, min(float(parent_dead), 1800.0))
        candidates, observed = _mcp_janitor_plan(
            runtime,
            max_per_repo=int(max_count),
            stale_seconds=float(stale),
            no_heartbeat_seconds=float(no_hb),
            parent_dead_seconds=float(parent_dead),
        )
        normalized_kill_scope = str(kill_scope or "all").strip().lower()
        if normalized_kill_scope not in {"all", "current_workspace", "current_install"}:
            normalized_kill_scope = "all"

        def _allowed_by_kill_scope(item: dict[str, Any]) -> bool:
            if normalized_kill_scope == "all":
                return True
            reasons = set(item.get("janitor_reasons") or [])
            if normalized_kill_scope == "current_install":
                if item.get("current_repo") and "foreign_workspace_heartbeat_stale_over_harness_cap" in reasons:
                    return True
                if item.get("current_repo") and "no_heartbeat_over_unknown_process_cap" in reasons:
                    return True
            if item.get("scratch") and "legacy_antigravity_scratch_process" in reasons:
                return True
            if item.get("heartbeat_same_workspace") and reasons & {
                "parent_process_dead",
                "heartbeat_stale_over_workspace_cap",
                "outdated_stale_mcp_process",
            }:
                return True
            return False

        killed: list[dict[str, Any]] = []
        skipped_by_scope: list[dict[str, Any]] = []
        for item in candidates:
            pid = _safe_int(item.get("pid"))
            if dry_run:
                killed.append({"pid": pid, "dry_run": True, "reasons": item.get("janitor_reasons", [])})
                continue
            if not _allowed_by_kill_scope(item):
                skipped_by_scope.append({
                    "pid": pid,
                    "kill_scope": normalized_kill_scope,
                    "reasons": item.get("janitor_reasons", []),
                    "heartbeat_workspace": item.get("heartbeat_workspace"),
                })
                continue
            ok, detail = _terminate_pid_tree(pid)
            killed.append({
                "pid": pid,
                "ok": ok,
                "detail": detail,
                "reasons": item.get("janitor_reasons", []),
            })
            if ok:
                try:
                    _mcp_heartbeat_file(pid).unlink()
                except OSError:
                    pass
        return {
            "status": "completed",
            "dry_run": dry_run,
            "kill_scope": normalized_kill_scope,
            "config": {
                "max_per_repo": int(max_count),
                "stale_seconds": float(stale),
                "no_heartbeat_seconds": float(no_hb),
                "parent_dead_seconds": float(parent_dead),
            },
            "candidate_count": len(candidates),
            "killed": killed,
            "skipped_by_scope": skipped_by_scope,
            "runtime": {
                **runtime,
                "processes": observed,
                "served_workspace_process_count": sum(1 for item in observed if item.get("heartbeat_valid")),
                "served_current_workspace_process_count": sum(1 for item in observed if item.get("heartbeat_same_workspace")),
                "outdated_stale_process_count": sum(
                    1 for item in observed
                    if "outdated_stale_mcp_process" in item.get("janitor_reasons", [])
                ),
            },
        }


def _antigravity_runtime_record() -> dict[str, Any]:
    scratch = _antigravity_scratch_dir()
    runtime = _runtime_mcp_processes()
    scratch_present = scratch.exists() or scratch.is_symlink()
    issues: list[str] = []
    advisory_issues: set[str] = set()
    if runtime.get("status") != "completed":
        issues.append(f"Antigravity runtime MCP process scan failed: {runtime.get('error') or 'unknown error'}")
    if scratch_present:
        issues.append(
            "Antigravity legacy scratch agent-harness directory exists; run python merge_settings.py to quarantine it"
        )
    if int(runtime.get("scratch_process_count") or 0) > 0:
        issues.append(
            "Antigravity is running stale scratch MCP process(es); stop the hanging run/restart Antigravity so it respawns from repo mcp_server.py"
        )
    ambiguous_count = int(runtime.get("ambiguous_process_count") or 0)
    if ambiguous_count > 0:
        unresolved_relative = int(runtime.get("unresolved_relative_process_count") or 0)
        issue = (
            f"{ambiguous_count} mcp_server.py process(es) could not be resolved to the current repo or known Antigravity scratch path; "
            "stop/restart the owning agent session before trusting Antigravity MCP runtime"
        )
        issues.append(issue)
        if ambiguous_count == unresolved_relative and not scratch_present and int(runtime.get("scratch_process_count") or 0) == 0:
            advisory_issues.add(issue)
    repo_process_count = int(runtime.get("current_repo_process_count") or 0)
    if repo_process_count > 3:
        issue = (
            f"{repo_process_count} current-repo MCP server processes are alive; this is expected only with many open agent sessions, "
            "otherwise restart stale sessions or kill only mcp_server.py processes"
        )
        issues.append(issue)
        advisory_issues.add(issue)
    status = "ok"
    if issues:
        status = "warning" if all(issue in advisory_issues for issue in issues) else "error"
    return {
        "target": "antigravity-runtime-cache",
        "rules_file": _display_path(str(Path.home() / ".gemini" / "GEMINI.md")),
        "rules_ok": True,
        "mcp_ok": (
            runtime.get("status") == "completed"
            and runtime.get("scratch_process_count") == 0
            and (
                runtime.get("ambiguous_process_count") == 0
                or (
                    runtime.get("ambiguous_process_count") == runtime.get("unresolved_relative_process_count")
                    and not scratch_present
                )
            )
            and not scratch_present
        ),
        "server": {},
        "status": status,
        "scratch_dir": _display_path(str(scratch)),
        "scratch_dir_exists": scratch_present,
        "runtime_mcp_processes": _redact_value(runtime),
        "issues": issues,
    }


async def mcp_inventory(fragmented_only: bool = False) -> dict[str, Any]:
    """Inventory MCP server config across Claude, Codex, Gemini, Antigravity, and workspace config."""
    servers = _all_mcp_servers()
    tool_index = _tool_index()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for server in servers:
        grouped.setdefault(str(server.get("name", "")), []).append(server)
    fragmentation = []
    for name, rows in sorted(grouped.items()):
        if len(rows) < 2:
            continue
        fingerprints = {_server_fingerprint(row) for row in rows}
        fragmentation.append({
            "name": name,
            "harnesses": sorted(str(row.get("harness")) for row in rows),
            "harness_count": len(rows),
            "consistent": len(fingerprints) == 1,
        })
    visible_servers = [
        server for server in servers
        if not fragmented_only or len(grouped.get(str(server.get("name", "")), [])) > 1
    ]
    return {
        "status": "completed",
        "schema_version": "agent-harness.mcp-inventory.v1",
        "aggregates": {
            "server_count": len(servers),
            "harness_count": len({str(server.get("harness")) for server in servers}),
            "duplicate_server_count": len(fragmentation),
            "inconsistent_server_count": sum(1 for item in fragmentation if not item["consistent"]),
            "servers_with_secret_env": sum(1 for server in servers if server.get("has_secrets")),
        },
        "fragmentation": fragmentation,
        "servers": _redact_value(visible_servers),
        "tool_index": {
            "schema": "tool_index.v1",
            "tool_count": len(tool_index),
            "phases": sorted({str(row.get("phase")) for row in tool_index}),
            "llm_risk_tools": [row["name"] for row in tool_index if row.get("llm_risk")][:30],
            "sample": tool_index[:20],
        },
        "runtime_mcp_processes": _redact_value(_runtime_mcp_processes()),
        "note": "Secret values are never returned; only env key names are listed.",
    }


def _path_mentions_current_server(values: list[str]) -> bool:
    expected = HARNESS_SERVER_FILE.resolve()
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        candidate_texts = [text]
        embedded = _first_mcp_server_arg(text)
        if embedded and embedded not in candidate_texts:
            candidate_texts.append(embedded)
        for candidate_text in candidate_texts:
            candidate = _expand_user_path(str(candidate_text).strip().strip('"').strip("'"))
            if candidate.name.lower() != "mcp_server.py":
                continue
            candidates = [candidate]
            if not candidate.is_absolute():
                candidates.append(HARNESS_ROOT / candidate)
            for candidate_path in candidates:
                try:
                    if candidate_path.resolve(strict=False) == expected:
                        return True
                except (OSError, RuntimeError):
                    pass
    return False


def _agent_harness_server(harness: str) -> dict[str, Any] | None:
    for server in _all_mcp_servers():
        if server.get("harness") == harness and server.get("name") == "agent-harness":
            return server
    return None


def _hook_commands(settings: dict[str, Any], event: str) -> list[str]:
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    entries = hooks.get(event) if isinstance(hooks.get(event), list) else []
    commands: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for hook in entry.get("hooks", []):
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                commands.append(hook["command"])
    return commands


def _hook_specs(settings: dict[str, Any], event: str) -> list[dict[str, Any]]:
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    entries = hooks.get(event) if isinstance(hooks.get(event), list) else []
    specs: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for hook in entry.get("hooks", []):
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                specs.append(hook)
    return specs


PROACTIVE_AUDIT_PROMPT = "đã kiểm tra bảo mật đầy đủ hết chưa, harness/git/CI đã chạy chưa"
PROACTIVE_RULE_MARKERS = (
    "đã kiểm tra chưa",
    "bảo mật đầy đủ chưa",
    "harness/git/CI đã chạy chưa",
    "secret_scanner",
    "ci_pipeline_validator",
    "adapter_parity_doctor",
)
PROACTIVE_AUDIT_REQUIRED_TOOLS = {
    "secret_scanner",
    "env_parity_checker",
    "config_security_audit",
    "ci_pipeline_validator",
    "provenance_checker",
    "harness_doctor",
    "adapter_parity_doctor",
    "auto_trigger",
}


def _command_available(command: str) -> bool:
    return bool(shutil.which(command))


def _claude_process_reload_status(home: Path) -> dict[str, Any]:
    watched_files = [
        home / ".claude" / "settings.json",
        home / ".claude" / "CLAUDE.md",
        home / ".claude" / "claude_mcp_config.json",
        home / ".claude" / ".harness_rules_version",
    ]
    latest_mtime = 0.0
    latest_file = ""
    for path in watched_files:
        try:
            if path.exists():
                mtime = path.stat().st_mtime
                if mtime > latest_mtime:
                    latest_mtime = mtime
                    latest_file = _display_path(str(path))
        except OSError:
            continue
    processes: list[dict[str, Any]] = []
    restart_recommended = False
    if os.name == "nt":
        ps = (
            "Get-Process claude -ErrorAction SilentlyContinue | "
            "Select-Object Id,StartTime | ConvertTo-Json -Compress"
        )
        rc, out, _err = _run_cmd_safe(["powershell", "-NoProfile", "-Command", ps], cwd=str(HARNESS_ROOT), timeout=8)
        if rc == 0 and out.strip():
            try:
                data = json.loads(out)
                rows = data if isinstance(data, list) else [data]
            except json.JSONDecodeError:
                rows = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                start_raw = str(row.get("StartTime") or "")
                start_ts = 0.0
                match = re.search(r"/Date\((\d+)", start_raw)
                if match:
                    start_ts = int(match.group(1)) / 1000.0
                stale = bool(latest_mtime and start_ts and start_ts < latest_mtime)
                restart_recommended = restart_recommended or stale
                processes.append({
                    "pid": row.get("Id"),
                    "start_time": start_raw,
                    "started_before_latest_harness_config": stale,
                })
    return {
        "processes": processes,
        "latest_config_file": latest_file,
        "latest_config_mtime": latest_mtime,
        "restart_recommended": restart_recommended,
        "note": "Restart Claude Code/new session when a claude process started before the latest hook/rule/MCP config.",
    }


def _claude_hook_status(home: Path) -> dict[str, Any]:
    settings_path = home / ".claude" / "settings.json"
    settings = _read_json_safe(settings_path)
    prompt_commands = _hook_commands(settings, "UserPromptSubmit")
    prompt_specs = _hook_specs(settings, "UserPromptSubmit")
    post_commands = _hook_commands(settings, "PostToolUse")
    expected_hook = str(HARNESS_ROOT / "harness_hook.py").replace("\\", "/")

    def hook_command_text(command: object) -> str:
        text = str(command or "")
        match = re.search(r"(?i)-EncodedCommand\s+([A-Za-z0-9+/=]+)", text)
        if match:
            encoded = match.group(1)
            if len(encoded) > 65_536:
                return text + "\n[decoded EncodedCommand omitted: payload too large]"
            try:
                decoded = base64.b64decode(encoded).decode("utf-16le", errors="replace")
                text += "\n" + decoded
            except Exception:
                pass
        return text

    prompt_ok = any(
        "harness_hook.py" in hook_command_text(cmd)
        and expected_hook in hook_command_text(cmd).replace("\\", "/")
        for cmd in prompt_commands
    )
    prompt_unsuppressed_ok = any(
        "harness_hook.py" in hook_command_text(spec.get("command"))
        and expected_hook in hook_command_text(spec.get("command")).replace("\\", "/")
        and spec.get("suppressOutput") is False
        for spec in prompt_specs
    )
    post_lesson_ok = any(
        "harness_hook.py" in hook_command_text(cmd)
        and expected_hook in hook_command_text(cmd).replace("\\", "/")
        for cmd in post_commands
    )
    post_profile_ok = any("runtime profile" in hook_command_text(cmd).lower() and "mode theo profile" in hook_command_text(cmd).lower() for cmd in post_commands)
    post_reminder_unsuppressed_ok = any(
        "runtime profile" in hook_command_text(spec.get("command")).lower()
        and "mode theo profile" in hook_command_text(spec.get("command")).lower()
        and spec.get("suppressOutput") is False
        for spec in _hook_specs(settings, "PostToolUse")
    )
    active_profile = "unknown"
    context_probe_ok = False
    context_probe_excerpt = ""
    audit_probe_ok = False
    audit_probe_excerpt = ""
    try:
        from runtime_flags import load_feature_flags
        import harness_hook

        flags = load_feature_flags(HARNESS_ROOT)
        active_profile = str(flags.get("profile") or "standard")
        context_probe = harness_hook._runtime_profile_context(HARNESS_ROOT)
        context_probe_ok = f"profile: {active_profile}" in context_probe and "Profile in harness.features.json wins" in context_probe
        context_probe_excerpt = context_probe[:600]
        audit_context, audit_preflight = harness_hook._summarize_preflight(HARNESS_ROOT, PROACTIVE_AUDIT_PROMPT)
        required_tools = {
            str(item.get("tool"))
            for item in audit_preflight.get("run_now", [])
            if isinstance(item, dict) and item.get("required") and not item.get("blocked_by_profile")
        }
        audit_probe_ok = PROACTIVE_AUDIT_REQUIRED_TOOLS <= required_tools and "none selected" not in audit_context
        audit_probe_excerpt = audit_context[:900]
    except Exception as exc:
        context_probe_excerpt = f"{type(exc).__name__}: {exc}"
        audit_probe_excerpt = f"{type(exc).__name__}: {exc}"
    issues = []
    if not settings_path.exists():
        issues.append("Claude settings.json missing; prompt profile hook cannot run")
    if not prompt_ok:
        issues.append("Claude UserPromptSubmit hook missing/stale; profile snapshot may not be injected")
    if not prompt_unsuppressed_ok:
        issues.append("Claude UserPromptSubmit hook suppresses output; additionalContext may be hidden from Claude")
    if not post_lesson_ok:
        issues.append("Claude PostToolUse harness_hook missing/stale; edit profile reminder/lesson hook may not run")
    if not post_profile_ok:
        issues.append("Claude PostToolUse reminder missing profile-aware wording")
    if not post_reminder_unsuppressed_ok:
        issues.append("Claude PostToolUse panel reminder suppresses output; post-edit auto_trigger reminder may be hidden from Claude")
    if not context_probe_ok:
        issues.append("Claude profile hook context probe failed; runtime profile may not be visible to hooks")
    if not audit_probe_ok:
        issues.append("Claude audit/status prompt probe failed; proactive harness checks may not be injected")
    return {
        "settings_file": _display_path(str(settings_path)),
        "active_profile": active_profile,
        "prompt_profile_hook_ok": prompt_ok,
        "prompt_additional_context_ok": prompt_unsuppressed_ok,
        "post_edit_hook_ok": post_lesson_ok,
        "post_edit_profile_reminder_ok": post_profile_ok,
        "post_edit_profile_reminder_visible_ok": post_reminder_unsuppressed_ok,
        "context_probe_ok": context_probe_ok,
        "context_probe_excerpt": context_probe_excerpt,
        "audit_probe_ok": audit_probe_ok,
        "audit_probe_excerpt": audit_probe_excerpt,
        "python": _display_path(sys.executable),
        "reload_status": _claude_process_reload_status(home),
        "issues": issues,
    }


def _adapter_record(target: str, rules_path: Path, markers: list[str], mcp_harness: str) -> dict[str, Any]:
    text = _read_text_safe(rules_path)
    server = _agent_harness_server(mcp_harness)
    rule_ok = rules_path.exists() and all(marker in text for marker in markers)
    proactive_rules_ok = rules_path.exists() and all(marker in text for marker in PROACTIVE_RULE_MARKERS)
    server_values = []
    if server:
        server_values.extend([str(server.get("command") or ""), str(server.get("url") or "")])
        server_values.extend(str(arg) for arg in server.get("args", []))
    mcp_ok = bool(server and server.get("enabled") and _path_mentions_current_server(server_values))
    issues = []
    if not rules_path.exists():
        issues.append("rules file missing")
    elif not rule_ok:
        issues.append("rules marker/profile policy missing or stale")
    elif not proactive_rules_ok:
        issues.append("proactive audit/status rule missing or stale; agent may wait for explicit harness reminders")
    if not server:
        issues.append("agent-harness MCP server missing")
    elif not mcp_ok:
        issues.append("MCP server disabled or points at a different mcp_server.py")
    hook_status = _claude_hook_status(Path.home()) if target == "claude" else None
    advisory_issues: set[str] = set()
    if hook_status:
        issues.extend(hook_status.get("issues", []))
        reload_status = hook_status.get("reload_status") if isinstance(hook_status.get("reload_status"), dict) else {}
        if reload_status.get("restart_recommended"):
            restart_issue = "Claude process is older than current harness config; restart Claude Code/new session to reload hooks/rules"
            issues.append(restart_issue)
            advisory_issues.add(restart_issue)
    cli_name = {"claude": "claude", "codex": "codex", "gemini": "gemini", "antigravity": ""}.get(target, "")
    cli_available = _command_available(cli_name) if cli_name else None
    cli_note = ""
    if target == "gemini" and cli_available is False:
        cli_note = "Gemini CLI not found on PATH; MCP config may work in IDE, but goal_runner cannot drive Gemini directly."
        issues.append(cli_note)
        advisory_issues.add(cli_note)
    status = "ok"
    if issues:
        status = "warning" if all(issue in advisory_issues for issue in issues) else "error"
    return {
        "target": target,
        "rules_file": _display_path(str(rules_path)),
        "rules_ok": rule_ok,
        "proactive_rules_ok": proactive_rules_ok,
        "mcp_ok": mcp_ok,
        "cli_available": cli_available,
        "cli_note": cli_note,
        "hooks": hook_status,
        "server": _redact_value(server or {}),
        "status": status,
        "issues": issues,
    }


async def adapter_parity_doctor() -> dict[str, Any]:
    """Check cross-agent rules/MCP parity for Claude, Codex, Gemini, and Antigravity."""
    home = Path.home()
    records = [
        _adapter_record("claude", home / ".claude" / "CLAUDE.md", ["agent-harness-managed", "Runtime Profile Policy"], "claude"),
        _adapter_record("codex", home / ".codex" / "AGENTS.md", ["agent-harness-runtime-profile-policy", "Runtime Profile Policy"], "codex"),
        _adapter_record("gemini", home / ".gemini" / "GEMINI.md", ["agent-harness", "Runtime Profile Policy"], "gemini"),
        _adapter_record("antigravity", home / ".gemini" / "GEMINI.md", ["agent-harness", "Runtime Profile Policy"], "antigravity"),
        _antigravity_runtime_record(),
    ]
    missing_user_agents = not (home / "AGENTS.md").exists()
    if missing_user_agents:
        records.append({
            "target": "generic-user-agents",
            "rules_file": _display_path(str(home / "AGENTS.md")),
            "rules_ok": False,
            "mcp_ok": None,
            "server": {},
            "status": "warning",
            "issues": ["~/AGENTS.md missing; Codex fallback/user-level generic agents may miss shared policy"],
        })
    return {
        "status": "completed",
        "ready": all(record["status"] in {"ok", "warning"} for record in records if record["target"] != "generic-user-agents"),
        "current_server": _display_path(str(HARNESS_SERVER_FILE)),
        "records": records,
        "summary": {
            "ok": sum(1 for record in records if record["status"] == "ok"),
            "warnings": sum(1 for record in records if record["status"] == "warning"),
            "errors": sum(1 for record in records if record["status"] == "error"),
        },
    }


def _scan_skill_budgets(root: Path, label: str, limit: int = 200) -> list[dict[str, Any]]:
    if not root.exists():
        return []
    rows = []
    try:
        skill_files = sorted(root.glob("*/SKILL.md"))[:limit]
    except OSError:
        return []
    for path in skill_files:
        rows.append(_file_budget(path, f"{label}:{path.parent.name}", "skill"))
    return rows


def _mcp_tool_count() -> int:
    text = _read_text_safe(HARNESS_SERVER_FILE, max_bytes=3_000_000)
    return len(set(re.findall(r'name="([A-Za-z0-9_]+)"', text)))


def _auto_watch_status() -> dict[str, Any]:
    pid_path = _root() / ".harness_auto_watch.pid"
    log_path = _root() / ".harness_auto_watch.log"
    pid = None
    alive = False
    if pid_path.exists():
        try:
            raw_pid = pid_path.read_text(encoding="utf-8", errors="replace").strip()
            if raw_pid.startswith("{"):
                pid = int((json.loads(raw_pid) or {}).get("pid", 0))
            else:
                pid = int(raw_pid.split()[0])
        except (OSError, ValueError, IndexError, json.JSONDecodeError, TypeError):
            pid = None
    if pid:
        if os.name == "nt":
            rc, out, _err = _run_cmd_safe(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], cwd=str(_root()), timeout=5)
            alive = rc == 0 and str(pid) in out
        else:
            alive = Path(f"/proc/{pid}").exists()
    global_pid = None
    global_alive = False
    registry_count = 0
    global_pid_file = ""
    registry_file = ""
    try:
        from .watch_registry import GLOBAL_PID_FILE, REGISTRY_FILE, global_pid_active, list_repos, read_global_pid
        registry_file = _display_path(str(REGISTRY_FILE))
        global_pid_file = _display_path(str(GLOBAL_PID_FILE))
        registry_count = len(list_repos())
        data = read_global_pid()
        if data:
            global_pid = int(data.get("pid", 0))
            global_alive = global_pid_active(data)
    except Exception:
        pass
    return {
        "pid": pid,
        "alive": alive,
        "pid_file": _display_path(str(pid_path)),
        "log_file": _display_path(str(log_path)),
        "log_exists": log_path.exists(),
        "global_pid": global_pid,
        "global_alive": global_alive,
        "global_pid_file": global_pid_file,
        "global_registry_file": registry_file,
        "global_registry_repos": registry_count,
    }


def _feature_snapshot() -> dict[str, Any]:
    from runtime_flags import control_file_paths, load_feature_flags

    paths = control_file_paths(_root())
    data = load_feature_flags(_root())
    active_path = next((path for path in paths if path.exists()), paths[0] if paths else (_root() / "harness.features.json"))
    return {
        "path": _display_path(str(active_path)),
        "exists": active_path.exists(),
        "candidate_paths": [_display_path(str(path)) for path in paths],
        "profile": data.get("profile"),
        "llm_enabled": bool((data.get("llm") or {}).get("enabled")) if isinstance(data.get("llm"), dict) else None,
        "auto_watch_enabled": bool((data.get("auto_watch") or {}).get("enabled")) if isinstance(data.get("auto_watch"), dict) else None,
        "auto_watch_llm": bool((data.get("auto_watch") or {}).get("llm")) if isinstance(data.get("auto_watch"), dict) else None,
        "auto_pilot_enabled": bool((data.get("auto_pilot") or {}).get("enabled")) if isinstance(data.get("auto_pilot"), dict) else None,
        "auto_pilot_llm": bool((data.get("auto_pilot") or {}).get("llm")) if isinstance(data.get("auto_pilot"), dict) else None,
        "finops_enabled": bool((data.get("finops") or {}).get("enabled")) if isinstance(data.get("finops"), dict) else None,
        "lessons_enabled": bool((data.get("lessons") or {}).get("enabled")) if isinstance(data.get("lessons"), dict) else None,
    }


def _sqlite_row_count(path: Path, table: str) -> int | None:
    if not path.exists():
        return None
    try:
        with sqlite3.connect(str(path), timeout=1.0) as conn:
            row = conn.execute(f"select count(*) from {table}").fetchone()
            return int(row[0]) if row else 0
    except sqlite3.Error:
        return None


async def context_budget(include_home: bool = True, verbose: bool = False) -> dict[str, Any]:
    """Estimate static context/tool overhead and summarize runtime status without calling 9Router."""
    home = Path.home()
    workspace = _root()
    files = [
        _file_budget(workspace / "AGENTS.md", "workspace:AGENTS.md", "rules"),
        _file_budget(workspace / ".Codex" / "index.md", "workspace:.Codex/index.md", "memory"),
        _file_budget(workspace / ".Codex" / "decisions.md", "workspace:.Codex/decisions.md", "memory"),
        _file_budget(HARNESS_ROOT / "README.md", "harness:README.md", "docs"),
        _file_budget(HARNESS_ROOT / "harness.install.json", "harness:install-manifest", "manifest"),
    ]
    if include_home:
        files.extend([
            _file_budget(home / ".claude" / "CLAUDE.md", "claude:CLAUDE.md", "rules"),
            _file_budget(home / ".gemini" / "GEMINI.md", "gemini:GEMINI.md", "rules"),
            _file_budget(home / ".codex" / "AGENTS.md", "codex:AGENTS.md", "rules"),
            _file_budget(home / "AGENTS.md", "home:AGENTS.md", "rules"),
        ])
        files.extend(_scan_skill_budgets(home / ".claude" / "skills", "claude-skill"))
        files.extend(_scan_skill_budgets(home / ".codex" / "skills", "codex-skill"))
        files.extend(_scan_skill_budgets(home / ".agents" / "skills", "agents-skill"))
    mcp_tools = _mcp_tool_count()
    mcp_tool_tokens = mcp_tools * 500
    existing_files = [item for item in files if item["exists"]]
    seen_hashes: dict[tuple[str, str], str] = {}
    unique_files: list[dict[str, Any]] = []
    duplicate_static_files: list[dict[str, Any]] = []
    for item in existing_files:
        content_hash = str(item.get("content_hash") or "")
        dedupe_key = (str(item.get("category") or ""), content_hash)
        if content_hash and dedupe_key in seen_hashes:
            duplicate_static_files.append({
                "label": item["label"],
                "duplicate_of": seen_hashes[dedupe_key],
                "estimated_tokens": item["estimated_tokens"],
            })
            continue
        if content_hash:
            seen_hashes[dedupe_key] = str(item["label"])
        unique_files.append(item)
    component_tokens = sum(int(item["estimated_tokens"]) for item in unique_files)
    total_tokens = component_tokens + mcp_tool_tokens
    heavy_files = sorted(
        [item for item in unique_files if int(item["estimated_tokens"]) > 2_000 or int(item["lines"]) > 250],
        key=lambda item: int(item["estimated_tokens"]),
        reverse=True,
    )[:20]
    issues = []
    if mcp_tools > 80:
        issues.append("MCP tool schema overhead is high; prefer static bundled tools over adding more MCP servers.")
    for item in heavy_files[:5]:
        issues.append(f"{item['label']} is heavy (~{item['estimated_tokens']} tokens, {item['lines']} lines).")
    if duplicate_static_files:
        issues.append(f"Deduped {len(duplicate_static_files)} duplicate static context file(s) by content hash.")
    profile = _feature_snapshot()
    try:
        from agents import get_finops_db_path
        finops_db = Path(get_finops_db_path())
    except Exception:
        finops_db = workspace / ".harness_finops.db"
    status_bits = {
        "profile": profile,
        "auto_watch": _auto_watch_status(),
        "finops": {
            "db": _display_path(str(finops_db)),
            "storage": "trusted_per_workspace_hash",
            "exists": finops_db.exists(),
            "runs_count": _sqlite_row_count(finops_db, "runs"),
        },
        "lessons": {
            "local_file": _display_path(str(workspace / ".harness_lessons.jsonl")),
            "local_exists": (workspace / ".harness_lessons.jsonl").exists(),
            "global_file": _display_path(get_global_lessons_path()),
            "global_exists": Path(get_global_lessons_path()).exists(),
        },
    }
    payload = {
        "status": "completed",
        "schema_version": "agent-harness.context-budget.v1",
        "summary": {
            "estimated_static_tokens": total_tokens,
            "component_tokens": component_tokens,
            "mcp_tool_count": mcp_tools,
            "mcp_tool_estimated_tokens": mcp_tool_tokens,
            "files_counted": len(existing_files),
            "unique_files_counted": len(unique_files),
            "duplicate_files_deduped": len(duplicate_static_files),
            "issues_count": len(issues),
        },
        "breakdown": {
            "by_category": {},
            "mcp_tools": {"count": mcp_tools, "estimated_tokens": mcp_tool_tokens},
        },
        "heavy_files": heavy_files,
        "issues": issues,
        "runtime_status": status_bits,
        "note": "Estimates are approximate: prose words*1.3, code chars/4, MCP tool schemas ~500 tokens/tool.",
    }
    by_category: dict[str, dict[str, int]] = payload["breakdown"]["by_category"]
    for item in unique_files:
        cat = str(item["category"])
        bucket = by_category.setdefault(cat, {"files": 0, "estimated_tokens": 0})
        bucket["files"] += 1
        bucket["estimated_tokens"] += int(item["estimated_tokens"])
    if verbose:
        payload["files"] = existing_files
        payload["duplicate_static_files"] = duplicate_static_files
    return payload


def _quick_mcp_heartbeat_summary() -> dict[str, Any]:
    try:
        live_pids = _live_pid_set()
        heartbeats = _read_mcp_heartbeats(live_pids)
    except Exception as exc:
        return {"status": "degraded", "error": f"{type(exc).__name__}: {exc}"}
    workspace = str(_root().resolve())
    current = [
        data for data in heartbeats.values()
        if str(data.get("workspace") or "") == workspace
    ]
    return {
        "status": "completed",
        "heartbeat_count": len(heartbeats),
        "current_workspace_heartbeat_count": len(current),
        "live_pid_sample": sorted(pid for _, pid in zip(range(20), live_pids)),
        "note": "Quick heartbeat-only summary; use mcp_process_janitor for a full stale-process scan.",
    }


async def harness_doctor() -> dict[str, Any]:
    """Self-check harness install/runtime readiness."""
    rc, head, git_err = _run_cmd_safe(["git", "rev-parse", "--short", "HEAD"], cwd=str(_root()), timeout=5)
    fast_timeout = _env_float("HARNESS_DOCTOR_FAST_CHECK_TIMEOUT", 3.0, min_value=1.0, max_value=15.0)
    parity_timeout = _env_float("HARNESS_DOCTOR_PARITY_TIMEOUT", 25.0, min_value=3.0, max_value=60.0)
    janitor_timeout = _env_float("HARNESS_DOCTOR_JANITOR_TIMEOUT", 15.0, min_value=3.0, max_value=60.0)
    started = time.monotonic()
    try:
        adapters = await agent_adapters()
        adapters.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
    except Exception as exc:
        adapters = {
            "status": "degraded",
            "error": f"{type(exc).__name__}: {exc}",
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    adapters_map = adapters.get("adapters") if isinstance(adapters.get("adapters"), dict) else {}
    parity_summary = {
        "status": "deferred",
        "reason": "harness_doctor no longer nests adapter_parity_doctor by default; call adapter_parity_doctor separately for full cross-agent parity.",
        "deep_check_timeout_seconds": parity_timeout,
    }
    janitor = _quick_mcp_heartbeat_summary()
    checks = {
        "workspace": _display_path(str(_root())),
        "git": {"ok": rc == 0, "head": head.strip(), "error": git_err},
        "llm_env": bool(os.getenv("ROUTER_BASE_URL") and os.getenv("ROUTER_API_KEY")),
        "rules_version": _rules_version(),
        "goal_state": bool(load_goal_state()),
        "runner_lock": _lock_status(),
        "agent_adapters": adapters_map,
        "agent_adapters_status": {
            "status": adapters.get("status"),
            "error": adapters.get("error"),
            "duration_ms": adapters.get("duration_ms"),
        },
        "adapter_parity": parity_summary,
        "adapter_parity_status": {
            "status": "deferred",
            "ready": None,
            "error": None,
            "duration_ms": 0,
        },
        "runtime_profile": _feature_snapshot(),
        "auto_watch": _auto_watch_status(),
        "mcp_process_janitor": {
            "status": janitor.get("status"),
            "error": janitor.get("error"),
            "candidate_count": None,
            "runtime_process_count": None,
            "current_repo_process_count": None,
            "served_current_workspace_process_count": janitor.get("current_workspace_heartbeat_count"),
            "outdated_stale_process_count": None,
            "dry_run": True,
            "config": None,
            "duration_ms": None,
            "quick_summary": janitor,
            "deep_check_timeout_seconds": janitor_timeout,
        },
        "orchestrator_recent": _read_orchestrator(3),
    }
    problems = []
    if not checks["git"]["ok"]:
        problems.append("workspace is not a git repo")
    if not checks["llm_env"]:
        problems.append("9Router env is missing; LLM tools will degrade/fail")
    if not any(v.get("available") for v in checks["agent_adapters"].values() if isinstance(v, dict)):
        problems.append("no agent CLI adapter detected; goal_runner needs HARNESS_GOAL_AGENT_CMD or claude/gemini/codex")
    for label, payload in (("agent_adapters", adapters), ("mcp_heartbeat_summary", janitor)):
        if payload.get("status") == "degraded":
            problems.append(f"{label} degraded: {payload.get('error') or 'unknown error'}")
    if int((checks.get("mcp_process_janitor") or {}).get("candidate_count") or 0) > 0:
        problems.append("stale duplicate MCP process candidates detected; auto janitor should clean them on MCP startup/call")
    return {
        "status": "completed",
        "ready": not problems,
        "checks": checks,
        "problems": problems,
        "timeouts": {
            "fast_check_seconds": fast_timeout,
            "adapter_parity_seconds": parity_timeout,
            "mcp_process_janitor_seconds": janitor_timeout,
        },
        "note": "Fast doctor only. Run adapter_parity_doctor and mcp_process_janitor separately for deeper checks; they are intentionally not nested here to avoid MCP client timeouts.",
    }


def _rules_version() -> dict[str, Any]:
    try:
        import merge_settings

        return {"current": merge_settings.RULES_VERSION, "installed": merge_settings.installed_rules_version()}
    except Exception as exc:
        return {"error": str(exc)}

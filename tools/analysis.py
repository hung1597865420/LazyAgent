"""
tools/analysis.py — Codebase semantic search, schema drift, telemetry debugging, and static code profiling.
Ported from support_tools.py.
"""
import asyncio
import ast
import ipaddress
import json
import logging
import math
import os
import re
import socket
import statistics
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, urlunparse

import httpx

from config import WORKSPACE_ROOT
from runtime_flags import bool_flag
from agents import AgentRole
from .fix import suggest_fix

_log = logging.getLogger("harness.analysis")
_LLM_REDACTIONS = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY|SECRET KEY)-----[\s\S]*?-----END [A-Z0-9 ]*(?:PRIVATE KEY|SECRET KEY)-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"(?i)(Authorization\s*[:=]\s*(?:Bearer|Basic)\s+)[A-Za-z0-9_\-.=:+/]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@]+(@)"), r"\1[REDACTED]\2"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"), "[REDACTED_JWT]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_ACCESS_KEY]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bsk_live_[A-Za-z0-9]{16,}\b"), "sk_live_[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "sk-[REDACTED]"),
    (re.compile(r"(?i)(\b(?:password|passwd|pwd|api[_-]?key|secret[_-]?key|token|auth[_-]?token)\b\s*[:=]\s*)(['\"])[^'\"\r\n]{1,1000}\2"), r"\1\2[REDACTED]\2"),
    (re.compile(r"(?i)(\b(?:password|passwd|pwd|api[_-]?key|secret[_-]?key|token|auth[_-]?token)\b\s*[:=]\s*['\"]?)[^'\"\s#]+"), r"\1[REDACTED]"),
)


def _redact_for_llm(text: str) -> str:
    redacted = str(text or "")
    for pattern, repl in _LLM_REDACTIONS:
        redacted = pattern.sub(repl, redacted)
    return redacted


def _optional_llm_enabled() -> bool:
    return bool_flag("HARNESS_STATIC_LLM", False, root=WORKSPACE_ROOT)


def _schema_baseline_shape_ok(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    for file_path, file_models in data.items():
        if not isinstance(file_path, str) or not isinstance(file_models, dict):
            return False
        for class_name, fields in file_models.items():
            if not isinstance(class_name, str) or not isinstance(fields, list):
                return False
            for field in fields:
                if not isinstance(field, dict) or not isinstance(field.get("name"), str) or not isinstance(field.get("type"), str):
                    return False
    return True


async def schema_drift(baseline_schema: Optional[str] = None) -> dict:
    """Quét các Pydantic models và so sánh với baseline để phát hiện drift."""
    warnings = []
    root = Path(WORKSPACE_ROOT).resolve()
    
    py_files = []
    skip_dirs = {".git", "node_modules", ".harness_worktree", ".gemini", ".claude"}
    for r_dir, dirs_in_dir, files_in_dir in os.walk(WORKSPACE_ROOT):
        dirs_in_dir[:] = [d for d in dirs_in_dir if d not in skip_dirs and not d.startswith(".harness_")]
        if set(Path(r_dir).parts) & skip_dirs:
            continue
        for f in files_in_dir:
            if f.endswith(".py"):
                try:
                    resolved = (Path(r_dir) / f).resolve()
                except OSError:
                    continue
                if root == resolved or root in resolved.parents:
                    py_files.append(str(resolved))
                
    current_schema = {}
    
    for py_file in py_files:
        rel_path = os.path.relpath(py_file, WORKSPACE_ROOT)
        try:
            with open(py_file, "r", encoding="utf-8", errors="ignore") as f:
                tree = ast.parse(f.read())
        except Exception:
            continue
            
        file_models = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                is_model = False
                for base in node.bases:
                    if isinstance(base, ast.Name) and base.id == "BaseModel":
                        is_model = True
                    elif isinstance(base, ast.Attribute) and base.attr == "BaseModel":
                        is_model = True
                        
                if is_model:
                    fields = []
                    for item in node.body:
                        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                            f_name = item.target.id
                            try:
                                f_type = ast.unparse(item.annotation)
                            except Exception:
                                f_type = "unknown"
                            fields.append({"name": f_name, "type": f_type})
                    if fields:
                        file_models[node.name] = fields
                        
        if file_models:
            current_schema[rel_path] = file_models
            
    baseline = {}
    baseline_path = root / ".harness_schema_baseline.json"
    baseline_file = str(baseline_path)
    try:
        resolved_baseline = baseline_path.resolve()
    except OSError:
        resolved_baseline = None
    baseline_path_ok = bool(resolved_baseline and (root == resolved_baseline or root in resolved_baseline.parents))
    
    if baseline_schema:
        try:
            loaded_baseline = json.loads(baseline_schema)
            if _schema_baseline_shape_ok(loaded_baseline):
                baseline = loaded_baseline
            else:
                warnings.append("baseline_schema shape không hợp lệ, bỏ qua baseline_schema")
        except Exception:
            warnings.append("Không thể parse baseline_schema từ input, dùng baseline file thay thế")
            
    if not baseline and baseline_path_ok and resolved_baseline and resolved_baseline.is_file():
        try:
            with resolved_baseline.open("r", encoding="utf-8") as f:
                loaded_baseline = json.load(f)
            if _schema_baseline_shape_ok(loaded_baseline):
                baseline = loaded_baseline
            else:
                warnings.append("Baseline file .harness_schema_baseline.json shape không hợp lệ, bỏ qua")
        except Exception:
            warnings.append("Lỗi đọc file baseline .harness_schema_baseline.json")
    elif not baseline and (baseline_path.exists() or baseline_path.is_symlink()):
        warnings.append("Bỏ qua baseline symlink/path nằm ngoài WORKSPACE_ROOT")
            
    drift = {
        "added": {},
        "removed": {},
        "changed": {}
    }
    
    for file_path, file_models in current_schema.items():
        if file_path not in baseline:
            drift["added"][file_path] = file_models
        else:
            added_classes = {}
            removed_classes = {}
            changed_classes = {}
            
            curr_classes = file_models
            base_classes = baseline[file_path]
            
            for cls_name, cls_fields in curr_classes.items():
                if cls_name not in base_classes:
                    added_classes[cls_name] = cls_fields
                else:
                    curr_fields_map = {f["name"]: f["type"] for f in cls_fields}
                    base_fields_map = {f["name"]: f["type"] for f in base_classes[cls_name]}
                    
                    fields_drift = {"added": [], "removed": [], "changed": []}
                    for f_name, f_type in curr_fields_map.items():
                        if f_name not in base_fields_map:
                            fields_drift["added"].append({"name": f_name, "type": f_type})
                        elif base_fields_map[f_name] != f_type:
                            fields_drift["changed"].append({
                                "name": f_name,
                                "old_type": base_fields_map[f_name],
                                "new_type": f_type
                            })
                    for f_name, f_type in base_fields_map.items():
                        if f_name not in curr_fields_map:
                            fields_drift["removed"].append({"name": f_name, "type": f_type})
                            
                    if fields_drift["added"] or fields_drift["removed"] or fields_drift["changed"]:
                        changed_classes[cls_name] = fields_drift
                        
            for cls_name, cls_fields in base_classes.items():
                if cls_name not in curr_classes:
                    removed_classes[cls_name] = cls_fields
                    
            if added_classes or removed_classes or changed_classes:
                drift["changed"][file_path] = {
                    "added_classes": added_classes,
                    "removed_classes": removed_classes,
                    "changed_classes": changed_classes
                }
                
    for file_path, file_models in baseline.items():
        if file_path not in current_schema:
            drift["removed"][file_path] = file_models
            
    if not baseline_path.exists() and not baseline_path.is_symlink():
        try:
            base_dir = os.path.dirname(baseline_file)
            fd, tmp_path = tempfile.mkstemp(prefix=".harness_schema_baseline.", suffix=".tmp", dir=base_dir, text=True)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(current_schema, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, baseline_file)
            warnings.append("Đã tự tạo file baseline mới tại .harness_schema_baseline.json")
        except Exception:
            try:
                if "tmp_path" in locals() and os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except Exception:
                pass
            pass
            
    has_drift = bool(drift["added"] or drift["removed"] or drift["changed"])
    return {
        "drift_detected": has_drift,
        "drift": drift,
        "current_schema": current_schema,
        "warnings": warnings
    }


async def telemetry_debugger(log_content: str, allowed_files: list[str] | None = None) -> dict:
    """Chẩn đoán lỗi từ log telemetry (ví dụ: stack trace)."""
    warnings = []
    if not isinstance(log_content, str) or not log_content.strip():
        return {
            "files_analyzed": [],
            "fix_result": {"root_cause": "", "patch": "", "warnings": []},
            "warnings": ["log_content phải là string không rỗng"],
        }
    root = Path(WORKSPACE_ROOT).resolve()
    allowed: set[str] = set()
    for raw in allowed_files or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            resolved = (root / raw).resolve()
        except OSError:
            continue
        if root == resolved or root in resolved.parents:
            allowed.add(os.path.relpath(resolved, root))

    matches = re.findall(r"file\s+\"([^\"]+\.py)\",\s+line\s+(\d+)", log_content, flags=re.IGNORECASE)
    target_files = []
    for fpath, line in matches:
        try:
            resolved = Path(fpath)
            if not resolved.is_absolute():
                resolved = root / resolved
            resolved = resolved.resolve()
        except OSError:
            continue
        rel_p = os.path.relpath(resolved, root)
        if rel_p in allowed and os.path.exists(os.path.join(WORKSPACE_ROOT, rel_p)):
            target_files.append(rel_p)
            
    target_files = list(set(target_files))
    if matches and not target_files:
        warnings.append("telemetry_debugger ignored log file paths because allowed_files was not provided or did not match.")
                
    _log.debug("[Harness Telemetry Debugger] Phát hiện %d file liên quan", len(target_files))
    redacted_log = _redact_for_llm(log_content)[:50_000]
    fix_res = await suggest_fix(
        error=f"Lỗi telemetry phát hiện crash:\n{redacted_log}",
        files=target_files if target_files else None
    )
    
    if not isinstance(fix_res, dict):
        fix_res = {}
    fix_res["root_cause"] = str(fix_res.get("root_cause") or "")
    fix_res["patch"] = str(fix_res.get("patch") or "")
    raw_w = fix_res.get("warnings", [])
    fix_res["warnings"] = [w for w in raw_w if isinstance(w, str)] if isinstance(raw_w, list) else []

    return {
        "files_analyzed": target_files,
        "fix_result": fix_res,
        "warnings": warnings
    }


async def semantic_search(query: str, top_k: int = 5) -> dict:
    """Tìm kiếm file/hàm/class trong codebase (polyglot, 158 ngôn ngữ) dựa trên FTS5 + tree-sitter."""
    from .codebase_index import get_index
    idx = get_index()
    try:
        top_k = max(1, min(100, int(top_k)))
    except (TypeError, ValueError):
        return {"error": "top_k phải là số nguyên", "warnings": []}
    results = idx.search(query, top_k=top_k)
    return {"query": query, "results": results, "warnings": []}


async def dead_code_scanner() -> dict:
    """Quét codebase polyglot để phát hiện mã nguồn chết (dead code) — hàm/class không được gọi từ bất cứ đâu."""
    from .codebase_index import get_index
    idx = get_index()
    raw_dead = idx.find_dead_code()
    filtered_out = 0
    dead: list[dict] = []
    for item in raw_dead:
        path = str(item.get("path") or item.get("file") or "").replace("\\", "/").lower()
        symbol = str(item.get("symbol") or "")
        suffix = symbol.rsplit(".", 1)[-1]
        if path.endswith((".md", ".rst", ".txt", ".adoc")):
            filtered_out += 1
            continue
        if "." in symbol and suffix.startswith("_"):
            filtered_out += 1
            continue
        dead.append(item)

    # LLM đánh giá impact và priority cho từng dead symbol
    llm_analysis: dict = {}
    if dead:
        from .core import _llm_analyze, _parse_json_object
        dead_ctx = "\n".join(
            f"- {s.get('symbol', '?')} ({s.get('kind', '?')}) tại {s.get('file', '?')}:{s.get('line', '?')}"
            for s in dead[:40]
        )
        prompt = (
            "Bạn là code quality expert. Phân tích danh sách dead code (symbols không có caller nào).\n"
            "Với mỗi symbol, đánh giá:\n"
            "1. SAFE_TO_DELETE: Rõ ràng là dead, không có side-effect khi xóa\n"
            "2. VERIFY_FIRST: Có thể được gọi qua reflection/dynamic dispatch/plugin/entry-point — cần kiểm tra\n"
            "3. KEEP: Có lý do chính đáng (public API, __all__, abstract method, test fixture)\n\n"
            f"Dead symbols:\n{dead_ctx}\n\n"
            "Trả về JSON:\n"
            "{\n"
            '  "analysis": [{"symbol": "...", "verdict": "SAFE_TO_DELETE|VERIFY_FIRST|KEEP", "reason": "..."}],\n'
            '  "safe_to_delete_count": 0,\n'
            '  "verify_first_count": 0,\n'
            '  "summary": "..."\n'
            "}"
        )
        if _optional_llm_enabled():
            try:
                raw = await asyncio.wait_for(_llm_analyze(prompt, role=AgentRole.SCANNER), timeout=30)
                llm_analysis = _parse_json_object(raw) or {}
            except Exception as _e:
                llm_analysis = {"warning": f"LLM analysis bỏ qua: {_e}"}
        else:
            llm_analysis = {"summary": "Static scan only. Set HARNESS_STATIC_LLM=1 to add LLM impact analysis."}

    return {
        "dead_symbols": dead,
        "dead_symbols_count": len(dead),
        "llm_analysis": llm_analysis,
        "warnings": [f"Filtered {filtered_out} doc/nested-helper false positives."] if filtered_out else [],
    }


async def index_codebase(force: bool = False) -> dict:
    """Build/rebuild persistent codebase index (tree-sitter polyglot, 158 ngôn ngữ, SQLite FTS5).

    Tự động chạy khi semantic_search/dead_code_scanner/ask_codebase được gọi lần đầu.
    Gọi với force=True để rebuild khi thêm nhiều file mới hoặc sau refactor lớn.
    """
    from .codebase_index import get_index
    idx = get_index()
    return idx.build(force=bool(force))


def profiler(code: str, iterations: int = 1) -> dict:
    """Chạy phân tích hiệu năng (profiling) một đoạn code Python sử dụng cProfile và tracemalloc."""
    return {
        "error": "profiler(code) disabled: executing arbitrary Python in the harness process is unsafe.",
        "warnings": [
            "Use run_in_sandbox with explicit HARNESS_ALLOW_RUN_IN_SANDBOX=1 for trusted local debug, or add an allowlisted benchmark command."
        ],
    }


# ── Shared helpers for new analysis tools ─────────────────────────────────────

_TEXT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml", ".ini",
    ".env", ".example", ".cfg", ".conf", ".sh", ".bash", ".zsh", ".md", ".txt",
    ".sql", ".html", ".css", ".scss", ".less", ".properties", ".java", ".go",
    ".rs", ".c", ".cpp", ".h", ".cs", ".rb", ".php",
}
_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".harness", ".harness_worktree", ".harness_sandbox",
    ".harness_cache", ".gemini", ".claude",
}
_SKIP_FILENAMES = {".env", ".env.local", ".env.prod", ".env.production", ".env.staging"}
_MAX_SCAN_FILES = 2000


def _is_env_file(name: str) -> bool:
    return name.startswith(".env") or name in _SKIP_FILENAMES


def _iter_candidate_files(
    paths: list[str] | None = None,
    exts: set[str] | None = None,
    skip_env: bool = False,
) -> list[Path]:
    root = Path(WORKSPACE_ROOT).resolve()
    exts = exts or _TEXT_EXTS
    collected: list[Path] = []
    seen_collect: set[str] = set()
    truncated = False

    def _add_candidate(path: Path) -> None:
        nonlocal truncated
        if len(collected) >= _MAX_SCAN_FILES:
            truncated = True
            return
        key = str(path)
        if key in seen_collect:
            return
        seen_collect.add(key)
        collected.append(path)

    def _resolve_within_root(path: Path) -> Path | None:
        try:
            resolved = path.resolve()
        except Exception:
            return None
        if root != resolved and root not in resolved.parents:
            return None
        return resolved

    def _skip_path(path: Path) -> bool:
        return any(part in _SKIP_DIRS or part.startswith(".harness_") for part in path.parts)

    def _walk_files(base: Path):
        def _onerror(_err: OSError) -> None:
            return None

        for dirpath, dirnames, filenames in os.walk(base, topdown=True, onerror=_onerror):
            dir_path = Path(dirpath)
            if _skip_path(dir_path):
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".harness_")]
            for filename in filenames:
                yield dir_path / filename

    def _safe_add(p: Path) -> None:
        nonlocal truncated
        try:
            if len(collected) >= _MAX_SCAN_FILES:
                truncated = True
                return
            resolved = _resolve_within_root(p)
            if resolved is None:
                return
            if resolved.is_file():
                if skip_env and _is_env_file(resolved.name):
                    return
                if resolved.suffix.lower() in exts or (not skip_env and resolved.name.startswith(".env")):
                    _add_candidate(resolved)
            elif resolved.is_dir():
                for child in _walk_files(resolved):
                    if len(collected) >= _MAX_SCAN_FILES:
                        truncated = True
                        break
                    resolved_child = _resolve_within_root(child)
                    if resolved_child is None:
                        continue
                    if resolved_child.is_file():
                        if skip_env and (_is_env_file(child.name) or _is_env_file(resolved_child.name)):
                            continue
                        if child.suffix.lower() in exts or (not skip_env and child.name.startswith(".env")):
                            _add_candidate(resolved_child)
        except Exception:
            pass

    if paths:
        for p in paths:
            if p and isinstance(p, str):
                _safe_add(root / p)
    else:
        for child in _walk_files(root):
            if len(collected) >= _MAX_SCAN_FILES:
                truncated = True
                break
            resolved_child = _resolve_within_root(child)
            if resolved_child is None:
                continue
            if resolved_child.is_file():
                if skip_env and (_is_env_file(child.name) or _is_env_file(resolved_child.name)):
                    continue
                if child.suffix.lower() in exts or (not skip_env and child.name.startswith(".env")):
                    _add_candidate(resolved_child)

    _iter_candidate_files.last_truncated = truncated
    return collected[:_MAX_SCAN_FILES]


def _read_text(path: Path, limit: int = 300_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except Exception:
        return ""


def _relpath(path: Path) -> str:
    try:
        return os.path.relpath(str(path), WORKSPACE_ROOT)
    except Exception:
        return str(path)


def _shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    freq = Counter(s)
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in freq.values())


def _severity_rank(sev: str) -> int:
    return {"critical": 4, "high": 3, "medium": 2, "low": 1}.get((sev or "").lower(), 0)


def _parse_env_keys(path: Path) -> tuple[set[str], list[str]]:
    warnings: list[str] = []
    if not path.is_file():
        return set(), [f"{_relpath(path)}: file không tồn tại"]
    keys: set[str] = set()
    try:
        for idx, line in enumerate(path.read_text(encoding="utf-8-sig", errors="replace").splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[7:].strip()
            if "=" not in stripped:
                continue
            key = stripped.split("=", 1)[0].strip()
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                keys.add(key)
            else:
                warnings.append(f"{_relpath(path)}:{idx}: key không hợp lệ '{key}'")
    except Exception as e:
        warnings.append(f"{_relpath(path)}: lỗi đọc file — {e}")
    return keys, warnings


# ── AST visitors ──────────────────────────────────────────────────────────────

class _StringLiteralCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.items: list[tuple[int, str]] = []

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            self.items.append((getattr(node, "lineno", 1), node.value))
        self.generic_visit(node)


class _ComplexityVisitor(ast.NodeVisitor):
    def __init__(self, rel_path: str) -> None:
        self.rel_path = rel_path
        self._stack: list[str] = []
        self.results: list[dict] = []

    def _complexity(self, node: ast.AST) -> int:
        score = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith)):
                score += 1
            elif isinstance(child, ast.BoolOp):
                score += max(1, len(child.values) - 1)
            elif isinstance(child, ast.IfExp):
                score += 1
            elif isinstance(child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                score += len(getattr(child, "generators", []))
            elif isinstance(child, ast.comprehension):
                score += len(child.ifs)
        return score

    def _record(self, node: ast.AST, name: str, kind: str) -> None:
        qualname = ".".join(self._stack + [name]) if self._stack else name
        self.results.append({
            "file": self.rel_path,
            "name": qualname,
            "kind": kind,
            "line": getattr(node, "lineno", 1),
            "complexity": self._complexity(node),
        })

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._record(node, node.name, "function")
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._record(node, node.name, "async_function")
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()


# ── Secret patterns ───────────────────────────────────────────────────────────

_SECRET_PATTERNS: list[tuple[str, str, str]] = [
    ("private_key",           r"-----BEGIN(?: [A-Z]+)? PRIVATE KEY-----",                          "critical"),
    ("aws_access_key",        r"\bAKIA[0-9A-Z]{16}\b",                                             "high"),
    ("github_token",          r"\bgh[pousr]_[A-Za-z0-9]{20,}\b",                                   "high"),
    ("slack_token",           r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",                                 "high"),
    ("stripe_live_key",       r"\bsk_live_[A-Za-z0-9]{16,}\b",                                     "high"),
    ("generic_api_key",       r"(?i)\b(api[_-]?key|access[_-]?key|secret[_-]?key)\b\s*[:=]\s*['\"][^'\"]{8,}['\"]", "medium"),
    ("token_assignment",      r"(?i)\b(token|auth[_-]?token|bearer)\b\s*[:=]\s*['\"][^'\"]{8,}['\"]",               "medium"),
    ("password_assignment",   r"(?i)\b(password|passwd|pwd|db_password)\b\s*[:=]\s*['\"][^'\"]{3,}['\"]",            "high"),
    ("authorization_header",  r"(?i)\bAuthorization\b['\"]?\s*[:=]\s*['\"](?:Bearer|Basic)\s+[A-Za-z0-9_\-\.=:+/]{8,}['\"]", "high"),
]

_ALLOWLIST_MARKERS = (
    "# pragma: allowlist secret",
)
_TEST_SECRET_MARKER = "# pragma: test-secret"
_TEST_PATH_PARTS = {"test", "tests", "fixture", "fixtures"}


def _is_test_secret_path(path: str) -> bool:
    normalized = str(path or "").replace("\\", "/").lower()
    parts = set(normalized.split("/"))
    name = normalized.rsplit("/", 1)[-1]
    return bool(parts & _TEST_PATH_PARTS) or name.startswith("test_") or name.endswith(("_test.py", "test.py"))


def _secret_allowlisted(lines: list[str], lineno: int, *, window: int = 2, rel_path: str = "") -> bool:
    try:
        idx = max(0, int(lineno) - 1)
    except (TypeError, ValueError):
        return False
    line = lines[idx] if idx < len(lines) else ""
    start = max(1, int(lineno) - window)
    end = min(len(lines), int(lineno) + window)
    nearby = "\n".join(lines[start - 1:end])
    if any(marker in line for marker in _ALLOWLIST_MARKERS):
        return True
    return _TEST_SECRET_MARKER in nearby and _is_test_secret_path(rel_path)


def _redact_secret_snippet(snippet: str) -> str:
    text = str(snippet or "")[:240]
    if re.search(r"-----BEGIN(?: [A-Z]+)? PRIVATE KEY-----", text.replace("\\n", "\n")):
        # pragma: allowlist secret - redacted scanner output marker.
        return "-----BEGIN PRIVATE KEY-----<redacted>"
    env_match = re.match(r"^(\s*(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*)(.*)$", text)
    if env_match:
        comment = ""
        value = env_match.group(2).split("\\n", 1)[0].split("\n", 1)[0]
        if " #" in value:
            comment = " #" + value.split(" #", 1)[1][:60]
        return (env_match.group(1) + "<redacted>" + comment)[:180]
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9_\-\.=:+/]{8,}", r"\1<redacted>", text)
    text = re.sub(r"\bsk_live_[A-Za-z0-9]{8,}\b", "sk_live_<redacted>", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_\-]{12,}\b", "sk-<redacted>", text)
    text = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "AKIA<redacted>", text)
    text = re.sub(r"\bgh[pousr]_[A-Za-z0-9]{12,}\b", "gh_<redacted>", text)
    text = re.sub(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "xox-<redacted>", text)
    text = re.sub(
        r"(?i)(\b(?:api[_-]?key|access[_-]?key|secret[_-]?key|token|auth[_-]?token|password|passwd|pwd|db_password)\b\s*[:=]\s*['\"]?)([^'\"\s#]{3,})",
        r"\1<redacted>",
        text,
    )
    return text[:180]


# ── 5 New tools ───────────────────────────────────────────────────────────────

async def secret_scanner(paths: list[str] | None = None) -> dict:
    """Scan source files for hardcoded secrets via regex + Shannon entropy on string literals."""
    findings: list[dict] = []
    warnings: list[str] = []

    files = _iter_candidate_files(paths, skip_env=False)
    if getattr(_iter_candidate_files, "last_truncated", False):
        warnings.append(f"Quá nhiều file, chỉ quét tối đa {_MAX_SCAN_FILES} file.")
    if not files:
        return {"findings": [], "findings_count": 0, "scanned_files": 0, "warnings": warnings}

    files = sorted(files)  # deterministic order before quota cut

    for path in files:
        content = _read_text(path, limit=2_000_000)
        if not content:
            continue
        rel = _relpath(path)
        lines = content.splitlines()

        for idx, line in enumerate(lines, start=1):
            if _secret_allowlisted(lines, idx, window=1, rel_path=rel):
                continue
            for secret_type, pattern, severity in _SECRET_PATTERNS:
                if re.search(pattern, line):
                    findings.append({
                        "file": rel, "line": idx, "type": secret_type,
                        "severity": severity, "snippet": _redact_secret_snippet(line.strip()),
                    })

        # Full-content scan with DOTALL to catch secrets in triple-quoted/multiline strings.
        for secret_type, pattern, severity in _SECRET_PATTERNS:
            try:
                for m in re.finditer(pattern, content, re.DOTALL | re.MULTILINE):
                    lineno = content.count("\n", 0, m.start()) + 1
                    snippet = content[m.start():m.start() + 120].replace("\n", "\\n")
                    if _secret_allowlisted(lines, lineno, window=2, rel_path=rel):
                        continue
                    findings.append({
                        "file": rel, "line": lineno, "type": secret_type,
                        "severity": severity, "snippet": _redact_secret_snippet(snippet), "multiline": True,
                    })
            except re.error as exc:
                warnings.append(f"Pattern '{secret_type}' lỗi khi multiline scan: {exc}")

        if path.suffix.lower() == ".py":
            try:
                tree = ast.parse(content)
                collector = _StringLiteralCollector()
                collector.visit(tree)
                for lineno, value in collector.items:
                    if _secret_allowlisted(lines, lineno, window=2, rel_path=rel):
                        continue
                    candidate = value.replace("\n", "").strip()
                    if len(candidate) < 24:
                        continue
                    lowered_candidate = candidate.lower()
                    if (
                        "/" in candidate
                        or "\\" in candidate
                        or re.fullmatch(r"abcdefghijklmnopqrstuvwxyz(?:[0-9]+)?", lowered_candidate)
                    ):
                        continue
                    if not re.fullmatch(r"[A-Za-z0-9_\-=/+.]+", candidate):
                        continue
                    if any(x in lowered_candidate for x in ("example", "dummy", "sample", "test", "localhost", "changeme")):
                        continue
                    entropy = _shannon_entropy(candidate)
                    if entropy >= 4.2:
                        findings.append({
                            "file": rel, "line": lineno,
                            "type": "high_entropy_string",
                            "severity": "medium" if entropy < 4.8 else "high",
                            "snippet": _redact_secret_snippet(candidate[:80]),
                            "entropy": round(entropy, 2),
                        })
            except Exception as e:
                warnings.append(f"{rel}: AST parse error — {e}")

    dedup: dict[tuple, dict] = {}
    for f in findings:
        key = (f["file"], f["line"], f["type"], f.get("snippet", "")[:40])
        prev = dedup.get(key)
        if prev is None or _severity_rank(f["severity"]) > _severity_rank(prev["severity"]):
            dedup[key] = f

    final = sorted(dedup.values(), key=lambda x: (-_severity_rank(x.get("severity", "low")), x["file"], x["line"]))

    # LLM triage false positives và đánh giá severity thực tế
    llm_triage: dict = {}
    if final:
        from .core import _llm_analyze, _parse_json_object
        triage_ctx = "\n".join(
            f"[{i+1}] {f['file']}:{f['line']} type={f['type']} severity={f['severity']} snippet={f.get('snippet','')[:80]}"
            for i, f in enumerate(final[:30])
        )
        triage_prompt = (
            "Bạn là security expert. Xem xét danh sách potential secrets tìm được bằng regex/entropy scan.\n"
            "Với mỗi finding, đánh giá:\n"
            "1. FALSE_POSITIVE: Có phải placeholder/example/test value không? (vd: 'your-api-key-here', 'changeme', value quá ngắn)\n"
            "2. REAL_SECRET: Có format của secret thực? (key dài 32+ chars, token JWT, password thực)\n"
            "3. UNCERTAIN: Không thể xác định chắc\n\n"
            f"Findings:\n{triage_ctx}\n\n"
            "Trả về JSON:\n"
            "{\n"
            '  "triage": [{"index": 1, "verdict": "FALSE_POSITIVE|REAL_SECRET|UNCERTAIN", "reason": "..."}],\n'
            '  "false_positive_count": 0,\n'
            '  "real_secret_count": 0,\n'
            '  "summary": "..."\n'
            "}"
        )
        if _optional_llm_enabled():
            try:
                raw = await asyncio.wait_for(_llm_analyze(triage_prompt, role=AgentRole.SECURITY), timeout=30)
                llm_triage = _parse_json_object(raw) or {}
            except Exception as _e:
                llm_triage = {"warning": f"LLM triage bỏ qua: {_e}"}
        else:
            llm_triage = {"summary": "Static scan only. Set HARNESS_STATIC_LLM=1 to add LLM secret triage."}

    return {
        "findings": final[:200],
        "findings_count": len(final),
        "scanned_files": len(files),
        "llm_triage": llm_triage,
        "warnings": warnings,
    }


async def changelog_generator(since: str = "HEAD~10", until: str = "HEAD", format: str = "markdown") -> dict:
    """Generate changelog from git log, grouped by conventional-commit type."""
    warnings: list[str] = []
    if not isinstance(format, str):
        return {"error": "format phải là string ('markdown' hoặc 'text')", "warnings": warnings}
    fmt = format.strip().lower() or "markdown"
    if fmt not in {"markdown", "text"}:
        return {"error": "format chỉ hỗ trợ 'markdown' hoặc 'text'", "warnings": warnings}

    try:
        r = subprocess.run(
            ["git", "log", f"{since}..{until}", "--pretty=format:%H%x1f%s%x1f%an%x1f%ad", "--date=short", "--no-merges"],
            cwd=WORKSPACE_ROOT, capture_output=True, text=True, timeout=20,
        )
    except FileNotFoundError:
        return {"error": "git không có trên PATH", "warnings": warnings}
    except Exception as e:
        return {"error": f"Lỗi chạy git log: {e}", "warnings": warnings}

    if r.returncode != 0:
        return {"error": f"git log thất bại: {r.stderr.strip()}", "warnings": warnings}

    raw_lines = [line for line in r.stdout.splitlines() if line.strip()]
    if not raw_lines:
        return {"commits_count": 0, "changelog": "Không có commit trong khoảng chỉ định.", "warnings": warnings}

    grouped: dict[str, list[dict]] = defaultdict(list)
    first_date = last_date = None

    for line in raw_lines:
        parts = line.split("\x1f")
        if len(parts) != 4:
            warnings.append(f"Dòng git log không hợp lệ: {line[:80]}")
            continue
        commit_hash, subject, author, commit_date = parts
        first_date = first_date or commit_date
        last_date = commit_date
        m = re.match(r"^(feat|fix|chore|docs|refactor|perf|test|build|ci)(?:\([^)]+\))?!?:\s*(.+)$", subject.strip(), re.I)
        group = m.group(1).lower() if m else "other"
        summary = m.group(2).strip() if m else subject.strip()
        grouped[group].append({"hash": commit_hash[:7], "summary": summary, "author": author.strip(), "date": commit_date.strip()})

    order = ["feat", "fix", "perf", "refactor", "docs", "test", "build", "ci", "chore", "other"]
    titles = {"feat": "Features", "fix": "Fixes", "perf": "Performance", "refactor": "Refactors",
              "docs": "Documentation", "test": "Tests", "build": "Build", "ci": "CI", "chore": "Chores", "other": "Other"}
    version_header = f"{until} ({first_date or ''} → {last_date or ''})".strip()

    if fmt == "markdown":
        lines = ["# Changelog", "", f"## {version_header}", ""]
        for key in order:
            items = grouped.get(key, [])
            if not items:
                continue
            lines.append(f"### {titles[key]}")
            for item in items:
                lines.append(f"- {item['summary']} ({item['hash']}, {item['author']})")
            lines.append("")
        changelog = "\n".join(lines).strip()
    else:
        lines = [f"CHANGELOG: {version_header}", ""]
        for key in order:
            items = grouped.get(key, [])
            if not items:
                continue
            lines.append(f"[{key.upper()}]")
            for item in items:
                lines.append(f"* {item['summary']} ({item['hash']})")
            lines.append("")
        changelog = "\n".join(lines).strip()

    return {
        "commits_count": sum(len(v) for v in grouped.values()),
        "groups": {k: v for k, v in grouped.items() if v},
        "changelog": changelog,
        "warnings": warnings,
    }


async def env_parity_checker(example_file: str = ".env.example", env_file: str = ".env") -> dict:
    """Compare env keys between .env.example and .env — find missing or extra keys."""
    warnings: list[str] = []
    root = Path(WORKSPACE_ROOT).resolve()

    resolved_paths: dict[str, Path] = {}
    display_paths: dict[str, str] = {}
    for label, raw in (("example_file", example_file), ("env_file", env_file)):
        if not isinstance(raw, str) or not raw.strip():
            return {"error": f"{label} phải là string không rỗng", "warnings": warnings}
        try:
            resolved = (root / raw).resolve()
        except (OSError, ValueError) as exc:
            return {"error": f"{label} path không hợp lệ: {raw!r}", "warnings": warnings + [str(exc)]}
        if root != resolved and root not in resolved.parents:
            return {"error": f"Path nằm ngoài WORKSPACE_ROOT: {raw}", "warnings": warnings}
        resolved_paths[label] = resolved
        display_paths[label] = os.path.relpath(resolved, root)

    example_keys, w1 = _parse_env_keys(resolved_paths["example_file"])
    env_keys, w2 = _parse_env_keys(resolved_paths["env_file"])
    warnings.extend(w1)
    warnings.extend(w2)

    missing = sorted(example_keys - env_keys)
    extra = sorted(env_keys - example_keys)
    score = max(0, 100 - len(missing) * 10 - len(extra) * 3)

    return {
        "example_file": display_paths["example_file"],
        "env_file": display_paths["env_file"],
        "missing_in_env": missing,
        "extra_in_env": extra,
        "common_keys_count": len(example_keys & env_keys),
        "parity_score": score,
        "ok": not missing and not extra,
        "message": "Parity OK" if not missing and not extra else f"Thiếu {len(missing)} key, dư {len(extra)} key.",
        "warnings": warnings,
    }


def _ip_block_reason(ip: ipaddress._BaseAddress) -> str | None:
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
        return f"URL tới địa chỉ nội bộ/reserved không được phép: {ip}"
    return None


def _suspicious_host_reason(hostname: str) -> str | None:
    host = hostname.strip().strip("[]").lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
        return "Hostname localhost không được phép"
    try:
        ip = ipaddress.ip_address(host)
        return _ip_block_reason(ip)
    except ValueError:
        pass
    if re.fullmatch(r"\d+", host):
        return "Numeric IPv4 hostname không chuẩn bị chặn để tránh SSRF"
    if re.fullmatch(r"0x[0-9a-f]+", host):
        return "Hex IPv4 hostname không chuẩn bị chặn để tránh SSRF"
    if re.fullmatch(r"[0-9.]+", host):
        return "IPv4 hostname không chuẩn bị chặn để tránh SSRF"
    if re.search(r"(^|[.])0[0-9]+", host):
        return "Octal-like hostname không chuẩn bị chặn để tránh SSRF"
    return None


def _is_ip_literal_host(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname.strip().strip("[]"))
        return True
    except ValueError:
        return False


def _resolve_public_infos(hostname: str, port: int) -> tuple[list, str | None]:
    suspicious = _suspicious_host_reason(hostname)
    if suspicious:
        return [], suspicious
    try:
        infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return [], f"Hostname '{hostname}' không resolve được — blocked để tránh SSRF"
    if not infos:
        return [], f"Hostname '{hostname}' không có địa chỉ nào — blocked"
    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return [], f"Không parse được địa chỉ resolved '{ip_str}'"
        blocked = _ip_block_reason(ip)
        if blocked:
            return [], blocked
    return infos, None


def _ssrf_checked_target(url: str) -> tuple[str | None, list, str | None]:
    """Return hostname, validated getaddrinfo rows, error. Fail-closed."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return None, [], f"Scheme không hỗ trợ: {parsed.scheme!r} (chỉ http/https)"
        hostname = parsed.hostname or ""
        if not hostname:
            return None, [], "URL thiếu hostname"
        if not _is_ip_literal_host(hostname):
            if not bool_flag("HARNESS_LOAD_TEST_ALLOW_DNS", False):
                return (
                    hostname, [],
                    "Load tester chặn hostname DNS mặc định để tránh DNS rebinding/SSRF; "
                    "dùng public IP literal hoặc bật HARNESS_LOAD_TEST_ALLOW_DNS=1 khi thật sự cần."
                )
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos, err = _resolve_public_infos(hostname, port)
        if err:
            return hostname, [], err
        return hostname, infos, None
    except Exception as e:
        return None, [], f"URL không hợp lệ: {e}"


def _is_ssrf_blocked(url: str) -> str | None:
    return _ssrf_checked_target(url)[2]


def _pinned_http_url(url: str, hostname: str, infos: list) -> tuple[str | None, dict[str, str], str | None]:
    """Build an HTTP URL that connects to a validated IP while preserving Host."""
    parsed = urlparse(url)
    if parsed.scheme == "https" and not _is_ip_literal_host(hostname):
        return (
            None,
            {},
            "Load tester không pin DNS cho HTTPS hostname trong process MCP; dùng IP literal hoặc endpoint test nội bộ rõ ràng.",
        )
    if _is_ip_literal_host(hostname):
        return url, {}, None
    if not infos:
        return None, {}, "Không có địa chỉ đã validate để pin request."

    sockaddr = infos[0][4]
    ip_str = sockaddr[0]
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    default_port = 443 if parsed.scheme == "https" else 80
    ip_netloc = f"[{ip_str}]" if ":" in ip_str else ip_str
    if port:
        ip_netloc = f"{ip_netloc}:{port}"
    path = parsed.path or "/"
    target_url = urlunparse((parsed.scheme, ip_netloc, path, parsed.params, parsed.query, ""))
    host_header = hostname
    if parsed.port and parsed.port != default_port:
        host_header = f"{hostname}:{parsed.port}"
    return target_url, {"Host": host_header}, None


async def load_tester(url: str, requests_count: int = 100, concurrency: int = 10, method: str = "GET") -> dict:
    """Send concurrent HTTP requests and report p50/p95/p99 latency, error rate, RPS."""
    warnings: list[str] = []
    if not url or not isinstance(url, str):
        return {"error": "url không hợp lệ", "warnings": warnings}
    hostname, pinned_infos, ssrf_err = _ssrf_checked_target(url)
    if ssrf_err:
        return {"error": ssrf_err, "warnings": warnings}
    try:
        requests_count = int(requests_count)
        concurrency = int(concurrency)
    except (TypeError, ValueError):
        return {"error": "requests_count và concurrency phải là số nguyên", "warnings": warnings}
    _MAX_REQUESTS = 1000
    _MAX_CONCURRENCY = 50
    if requests_count < 1:
        return {"error": "requests_count phải >= 1", "warnings": warnings}
    if requests_count > _MAX_REQUESTS:
        warnings.append(f"requests_count capped từ {requests_count} xuống {_MAX_REQUESTS}")
        requests_count = _MAX_REQUESTS
    if concurrency < 1:
        return {"error": "concurrency phải >= 1", "warnings": warnings}
    if concurrency > _MAX_CONCURRENCY:
        warnings.append(f"concurrency capped từ {concurrency} xuống {_MAX_CONCURRENCY}")
        concurrency = _MAX_CONCURRENCY
    if not isinstance(method, str):
        return {"error": "method phải là string", "warnings": warnings}
    http_method = method.upper().strip()
    if http_method not in {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}:
        return {"error": f"method không hỗ trợ: {http_method}", "warnings": warnings}
    request_url, request_headers, pin_err = _pinned_http_url(url, hostname or "", pinned_infos)
    if pin_err:
        return {"error": pin_err, "warnings": warnings}

    semaphore = asyncio.Semaphore(concurrency)
    results: list[dict] = []

    async def _one(client: httpx.AsyncClient, _idx: int) -> None:
        async with semaphore:
            t0 = time.perf_counter()
            try:
                resp = await client.request(http_method, request_url, headers=request_headers)
                ms = (time.perf_counter() - t0) * 1000
                redirect_error = ""
                if 300 <= resp.status_code < 400 and resp.headers.get("location"):
                    redirect_url = str(resp.url.join(resp.headers["location"]))
                    blocked = _is_ssrf_blocked(redirect_url)
                    if blocked:
                        redirect_error = f"Blocked redirect target: {blocked}"
                results.append({
                    "ok": 200 <= resp.status_code < 400 and not redirect_error,
                    "status_code": resp.status_code,
                    "ms": round(ms, 2),
                    "error": redirect_error,
                })
            except Exception as e:
                ms = (time.perf_counter() - t0) * 1000
                results.append({"ok": False, "status_code": None, "ms": round(ms, 2), "error": str(e)})

    timeout = httpx.Timeout(10.0, connect=5.0)
    limits = httpx.Limits(max_connections=max(concurrency, 1), max_keepalive_connections=max(concurrency, 1))
    wall_t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=timeout, limits=limits, follow_redirects=False, trust_env=False) as client:
        await asyncio.gather(*(_one(client, i) for i in range(requests_count)))
    total_s = time.perf_counter() - wall_t0

    if not results:
        return {"error": "Không thu được kết quả", "warnings": warnings}

    latencies = sorted(r["ms"] for r in results)
    success = sum(1 for r in results if r["ok"])
    error_rate = (len(results) - success) / len(results) * 100

    def _pct(vals: list[float], p: float) -> float:
        if not vals:
            return 0.0
        k = (len(vals) - 1) * p
        f, c = int(k), math.ceil(k)
        return vals[f] if f == c else vals[f] * (c - k) + vals[c] * (k - f)

    status_dist: dict[str, int] = {}
    for r in results:
        k = "ERR" if r["status_code"] is None else str(r["status_code"])
        status_dist[k] = status_dist.get(k, 0) + 1

    return {
        "url": url, "method": http_method,
        "requests_count": len(results), "concurrency": concurrency,
        "success_count": success, "failure_count": len(results) - success,
        "error_rate_pct": round(error_rate, 2),
        "rps": round(len(results) / total_s, 2) if total_s > 0 else 0,
        "latency_ms": {
            "min": round(min(latencies), 2),
            "avg": round(statistics.mean(latencies), 2),
            "p50": round(_pct(latencies, 0.50), 2),
            "p95": round(_pct(latencies, 0.95), 2),
            "p99": round(_pct(latencies, 0.99), 2),
            "max": round(max(latencies), 2),
        },
        "status_codes": status_dist,
        "sample_errors": [r["error"] for r in results if r["error"]][:10],
        "warnings": warnings,
    }


async def complexity_analyzer(paths: list[str] | None = None, threshold: int = 10) -> dict:
    """Analyze Python cyclomatic complexity per function using AST; flag hotspots above threshold."""
    warnings: list[str] = []
    try:
        threshold = int(threshold)
    except (TypeError, ValueError):
        return {"error": "threshold phải là số nguyên", "warnings": warnings}
    if threshold < 1:
        return {"error": "threshold phải >= 1", "warnings": warnings}
    py_files = _iter_candidate_files(paths, exts={".py"})
    if getattr(_iter_candidate_files, "last_truncated", False):
        warnings.append(f"Quá nhiều file, chỉ phân tích tối đa {_MAX_SCAN_FILES} file.")
    if not py_files:
        return {"threshold": threshold, "files_scanned": 0, "functions_analyzed": 0, "hotspots": [], "warnings": warnings}

    functions: list[dict] = []
    for path in py_files:
        rel = _relpath(path)
        content = _read_text(path)
        if not content:
            continue
        try:
            tree = ast.parse(content)
            visitor = _ComplexityVisitor(rel)
            visitor.visit(tree)
            functions.extend(visitor.results)
        except SyntaxError as e:
            warnings.append(f"{rel}: syntax error — {e}")
        except Exception as e:
            warnings.append(f"{rel}: parse error — {e}")

    hotspots = sorted([f for f in functions if f["complexity"] > threshold], key=lambda x: (-x["complexity"], x["file"], x["line"]))
    avg = round(statistics.mean([f["complexity"] for f in functions]), 2) if functions else 0.0

    # LLM suggest cách refactor cụ thể cho top hotspots
    llm_refactor: dict = {}
    if hotspots:
        from .core import _llm_analyze, _parse_json_object
        hotspot_ctx = "\n".join(
            f"- {h.get('name') or h.get('function') or '<unknown>'} ({h['file']}:{h['line']}) complexity={h['complexity']}"
            for h in hotspots[:15]
        )
        prompt = (
            "Bạn là refactoring expert. Phân tích các hàm có cyclomatic complexity cao.\n"
            "Với mỗi hàm, suggest cách cụ thể để giảm complexity:\n"
            "- Extract method: tách logic nhánh thành hàm riêng\n"
            "- Replace conditional with polymorphism\n"
            "- Early return / guard clause\n"
            "- Strategy pattern\n"
            "- Lookup table thay if/elif chains\n\n"
            f"Hotspots:\n{hotspot_ctx}\n\n"
            "Trả về JSON:\n"
            "{\n"
            '  "suggestions": [{"function": "...", "file": "...", "complexity": 0, '
            '"technique": "...", "example": "brief pseudocode or description"}],\n'
            '  "priority_fix": "Tên hàm nên refactor trước nhất",\n'
            '  "summary": "..."\n'
            "}"
        )
        if _optional_llm_enabled():
            try:
                raw = await asyncio.wait_for(_llm_analyze(prompt, role=AgentRole.REVIEWER), timeout=30)
                llm_refactor = _parse_json_object(raw) or {}
            except Exception as _e:
                llm_refactor = {"warning": f"LLM refactor bỏ qua: {_e}"}
        else:
            llm_refactor = {"summary": "Static scan only. Set HARNESS_STATIC_LLM=1 to add LLM refactor suggestions."}

    return {
        "threshold": threshold,
        "files_scanned": len(py_files),
        "functions_analyzed": len(functions),
        "average_complexity": avg,
        "max_complexity": max((f["complexity"] for f in functions), default=0),
        "hotspots": hotspots[:200],
        "llm_refactor": llm_refactor,
        "summary": {
            "low":       sum(1 for f in functions if f["complexity"] <= 5),
            "moderate":  sum(1 for f in functions if 6 <= f["complexity"] <= 10),
            "high":      sum(1 for f in functions if 11 <= f["complexity"] <= 20),
            "very_high": sum(1 for f in functions if f["complexity"] > 20),
        },
        "warnings": warnings,
    }

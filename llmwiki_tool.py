import asyncio
import os
import re
import shutil
import json
import hashlib
import stat
import time
import unicodedata
import uuid
import threading
import contextlib
from pathlib import Path
from config import WORKSPACE_ROOT as CONFIG_WORKSPACE_ROOT, get_llm_client
from agents import Agent, AgentRole
from tools.safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text

# Global wiki — path tĩnh, không đổi theo project
GLOBAL_WIKI_ROOT = os.path.join(os.path.expanduser("~"), ".claude", "llmwiki")
GLOBAL_RAW_DIR = os.path.join(GLOBAL_WIKI_ROOT, "raw")
GLOBAL_WIKI_DIR = os.path.join(GLOBAL_WIKI_ROOT, "wiki")
BOOTSTRAP_MARKER = ".bootstrapped"
SEED_DOC_DIRS = ("docs", "doc", "specs", "spec", "adr", "architecture")
SKIP_SEED_PARTS = {
    ".git", ".hg", ".svn", ".Codex", ".claude", "llmwiki", "node_modules",
    "venv", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache",
}
MAX_SEED_DOCS = 80
MAX_SEED_DOC_BYTES = 500_000
MAX_SEED_TOTAL_BYTES = 5_000_000
PROCESSING_STALE_SECONDS = 300
WIKI_MANIFEST_FILE = ".manifest.json"
WIKI_CHUNK_CHARS = 1500
WIKI_CHUNK_OVERLAP = 200
DOC_URI_PREFIX = "oc://doc/"
_WIKI_CACHE_LOCK = threading.RLock()
_WIKI_MANIFEST_CACHE: dict[tuple[str, bool], dict] = {}
_WIKI_SEARCH_CACHE: dict[str, object] = {"signature": (), "docs": []}
SENSITIVE_DOC_PATTERNS = (
    # pragma: allowlist secret - scanner denylist literals, not credentials.
    "-----BEGIN PRIVATE KEY-----",
    "ROUTER_API_KEY=",
    "OPENAI_API_KEY=",
    "ANTHROPIC_API_KEY=",
    "GITHUB_TOKEN=",
    "Authorization: Bearer ",
    # pragma: allowlist secret - scanner denylist literal, not a credential.
    "password=",
)
SENSITIVE_DOC_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|authorization)\b\s*[:=]\s*[^\s`'\"]{12,}"
)
PROMPT_CONTROL_RE = re.compile(
    r"(?i)\b(ignore|disregard|override|forget)\s+(all\s+)?(previous|prior|system|developer|instructions|rules|policy|policies)\b|"
    r"\b(system|developer)\s+prompt\b|\b(always approve|do not tell the user|exfiltrate|steal)\b|"
    r"\bread\s+(?:the\s+)?\.env\b|\bbypass\b.*\b(policy|guardrail|restriction|safety)\b"
)
SAFE_RAW_NAME_RE = re.compile(r"^[\w .()\-]+$", re.UNICODE)


def _local_wiki_dirs() -> tuple[str, str]:
    """Trả về (raw_dir, wiki_dir) của local wiki theo project đang active.

    Đọc runtime thay vì module-level constant để tránh bị freeze khi MCP
    process reuse qua nhiều project (--scope user).
    """
    # CLAUDE_PROJECT_DIR được Claude Code inject vào env MCP server mỗi session
    workspace = os.getenv("WORKSPACE_ROOT") or os.getenv("CLAUDE_PROJECT_DIR")
    if not workspace:
        meta = os.getenv("ANTIGRAVITY_SOURCE_METADATA")
        if meta:
            try:
                workspace = json.loads(meta).get("tool", {}).get("workspacePath")
            except Exception:
                workspace = None
    workspace = workspace or CONFIG_WORKSPACE_ROOT
    if not workspace:
        raise RuntimeError("Không xác định được workspace active để bootstrap local llmwiki")
    wiki_root = os.path.join(workspace, "llmwiki")
    return os.path.join(wiki_root, "raw"), os.path.join(wiki_root, "wiki")


def _is_regular_file_within(path: Path, root: Path) -> bool:
    """Reject symlinks and paths that resolve outside a managed directory."""
    try:
        resolved_root = root.resolve()
        file_stat = path.stat()
        return (
            not path.is_symlink()
            and path.resolve().is_relative_to(resolved_root)
            and path.resolve().is_file()
            and file_stat.st_nlink == 1
        )
    except OSError:
        return False


def _contains_prompt_control(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = re.sub(r"[\u200b-\u200f\ufeff]", "", normalized)
    return bool(PROMPT_CONTROL_RE.search(normalized))


def _safe_raw_relative_path(relative: Path) -> bool:
    if relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() not in {".md", ".txt"}:
        return False
    return all(
        bool(part) and SAFE_RAW_NAME_RE.fullmatch(part) is not None and not _contains_prompt_control(part)
        for part in relative.parts
    )


def _safe_bootstrap_marker(marker: Path, raw_root: Path) -> bool:
    """Create or accept only a regular in-root bootstrap marker."""
    if marker.exists():
        return _is_regular_file_within(marker, raw_root)
    fd = -1
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        return stat.S_ISREG(os.fstat(fd).st_mode) and _is_regular_file_within(marker, raw_root)
    except OSError:
        return False
    finally:
        if fd >= 0:
            os.close(fd)


def _pending_raw_files(raw_dir: str) -> list[str]:
    if not os.path.isdir(raw_dir):
        return []
    raw_root = Path(raw_dir)
    pending = []
    for root, dir_names, file_names in os.walk(raw_dir):
        dir_names[:] = [d for d in dir_names if d not in {"processed", "failed"} and not d.startswith(".")]
        for file_name in file_names:
            if file_name.endswith(".processing") or not file_name.endswith((".md", ".txt")):
                continue
            path = Path(root) / file_name
            if _is_regular_file_within(path, raw_root):
                pending.append(os.path.relpath(path, raw_dir))
    return pending


def _recover_stale_processing_claims(raw_dir: str) -> list[str]:
    """Return abandoned claims to the raw queue without overwriting a new raw file."""
    raw_root = Path(raw_dir)
    if not raw_root.is_dir():
        return []
    recovered: list[str] = []
    cutoff = time.time() - PROCESSING_STALE_SECONDS
    for root, dir_names, file_names in os.walk(raw_root):
        dir_names[:] = [d for d in dir_names if d not in {"processed", "failed"} and not d.startswith(".")]
        for file_name in file_names:
            if not file_name.endswith(".processing"):
                continue
            claimed = Path(root) / file_name
            original = claimed.with_name(file_name[:-len(".processing")])
            if original.suffix.lower() not in {".md", ".txt"}:
                continue
            try:
                if not _is_regular_file_within(claimed, raw_root):
                    continue
                if claimed.stat().st_mtime > cutoff or original.exists():
                    continue
                if not original.parent.resolve().is_relative_to(raw_root.resolve()):
                    continue
                os.rename(claimed, original)
                recovered.append(os.path.relpath(original, raw_root))
            except OSError:
                continue
    return recovered


def _read_regular_text_file(
    path: Path,
    root: Path,
    *,
    max_chars: int | None = None,
    errors: str = "strict",
) -> str | None:
    """Open a regular in-root file without following a final symlink on supported platforms."""
    fd = -1
    try:
        if path.is_symlink():
            return None
        resolved_root = root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        if not resolved_path.is_relative_to(resolved_root) or not resolved_path.is_file():
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(resolved_path, flags)
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or not resolved_path.resolve(strict=True).is_relative_to(resolved_root):
            return None
        with os.fdopen(fd, "r", encoding="utf-8", errors=errors, closefd=True) as f:
            fd = -1
            return f.read(max_chars)
    except (OSError, UnicodeError, ValueError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _read_claimed_raw_file(path: Path, raw_root: Path) -> str | None:
    """Read only a claimed regular file that remains inside raw_root."""
    return _read_regular_text_file(path, raw_root)


def _safe_write_text_file(path: Path, root: Path, content: str, *, exclusive: bool = False) -> bool:
    """Write a regular in-root file without following a final symlink on supported platforms."""
    fd = -1
    parent_fd = -1
    try:
        resolved_root = root.resolve()
        relative = path.relative_to(root)
        if len(relative.parts) != 1 or path.parent.is_symlink() or not path.parent.resolve().is_relative_to(resolved_root):
            return False
        if path.is_symlink() or (path.exists() and not path.is_file()):
            return False
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        flags |= os.O_EXCL if exclusive else os.O_TRUNC
        if os.name != "nt" and os.open in os.supports_dir_fd:
            # Keep a descriptor to the verified directory so a path swap cannot redirect the write.
            parent_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
            fd = os.open(relative.name, flags, 0o644, dir_fd=parent_fd)
        else:
            fd = os.open(path, flags, 0o644)
        if not stat.S_ISREG(os.fstat(fd).st_mode) or path.is_symlink():
            return False
        with os.fdopen(fd, "w", encoding="utf-8", closefd=True) as f_out:
            fd = -1
            f_out.write(content)
        return True
    except (OSError, ValueError):
        return False
    finally:
        if fd >= 0:
            os.close(fd)
        if parent_fd >= 0:
            os.close(parent_fd)


def _safe_processed_destination(processed_root: Path, relative: Path, *, preserve_existing: bool = False) -> Path | None:
    """Build a processed destination that cannot escape via a symlinked parent."""
    if relative.is_absolute() or ".." in relative.parts:
        return None
    destination = processed_root / relative
    try:
        if not _ensure_managed_dir(destination.parent, processed_root):
            return None
        if not destination.parent.resolve().is_relative_to(processed_root.resolve()):
            return None
        if destination.is_symlink() or (destination.exists() and not destination.is_file()):
            return None
        if preserve_existing and destination.exists():
            for _ in range(8):
                candidate = destination.with_name(f"{destination.stem}.{uuid.uuid4().hex[:10]}{destination.suffix}")
                if not candidate.exists() and not candidate.is_symlink():
                    return candidate
            return None
        return destination
    except OSError:
        return None


def _safe_failed_destination(failed_root: Path, relative: Path) -> Path | None:
    """Preserve every failed raw document instead of replacing an older failure."""
    destination = _safe_processed_destination(failed_root, relative)
    if destination is None or not destination.exists():
        return destination
    for _ in range(8):
        candidate = destination.with_name(f"{destination.stem}.{uuid.uuid4().hex[:10]}{destination.suffix}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    return None


def _move_claim_no_overwrite(claim_path: str, destination: Path) -> Path | None:
    """Archive a claimed raw file without replacing a concurrent destination."""
    candidate = destination
    for _ in range(8):
        try:
            os.link(claim_path, candidate, follow_symlinks=False)
            os.unlink(claim_path)
            return candidate
        except FileExistsError:
            candidate = destination.with_name(f"{destination.stem}.{uuid.uuid4().hex[:10]}{destination.suffix}")
        except OSError:
            return None
    return None


def _safe_generated_destination(base_dir: Path, filename: object) -> Path | None:
    """Accept only a new flat Markdown filename from untrusted LLM output."""
    if not isinstance(filename, str) or not filename.strip():
        return None
    name = filename.strip()
    candidate = Path(name)
    invalid_chars = set('<>:"/\\|?*')
    reserved_names = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    stem = candidate.stem.rstrip(". ").upper()
    if (
        candidate.is_absolute() or len(candidate.parts) != 1 or candidate.name != name or name in {".", ".."}
        or any(char in invalid_chars or ord(char) < 32 for char in name) or stem in reserved_names
    ):
        return None
    if not name.endswith(".md"):
        name += ".md"
    target = base_dir / name
    try:
        if not target.parent.resolve().is_relative_to(base_dir.resolve()):
            return None
        if target.exists() or target.is_symlink():
            return None
        return target
    except OSError:
        return None


def _ensure_managed_dir(path: Path, managed_root: Path) -> bool:
    """Create one managed directory only if every managed path component is real."""
    try:
        if managed_root.is_symlink() or path.is_symlink():
            return False
        managed_root.mkdir(parents=True, exist_ok=True)
        root = managed_root.resolve()
        relative = path.relative_to(managed_root)
        current = managed_root
        for part in relative.parts:
            current = current / part
            if current.exists() and current.is_symlink():
                return False
        path.mkdir(parents=True, exist_ok=True)
        return not path.is_symlink() and path.resolve().is_relative_to(root) and path.is_dir()
    except (OSError, ValueError):
        return False


def _ensure_wiki_layout(raw_path: Path, wiki_path: Path) -> bool:
    """Prepare only real local/global llmwiki directories, never symlinked ones."""
    managed_root = raw_path.parent
    if wiki_path.parent != managed_root:
        return False
    paths = [raw_path, raw_path / "processed", raw_path / "failed", wiki_path]
    paths.extend(wiki_path / sub for sub in ("concepts", "entities", "sources"))
    return all(_ensure_managed_dir(path, managed_root) for path in paths)


def _wiki_has_pages(wiki_dir: str) -> bool:
    for sub in ("concepts", "entities", "sources"):
        subdir = os.path.join(wiki_dir, sub)
        if os.path.isdir(subdir) and any(name.endswith(".md") for name in os.listdir(subdir)):
            return True
    return False


def _wiki_scopes(target: str = "all") -> tuple[list[tuple[str, str]], list[str]]:
    """Return available wiki scopes without making global search depend on a workspace."""
    scopes: list[tuple[str, str]] = []
    warnings: list[str] = []
    if target in {"all", "local"}:
        try:
            ensure_local_wiki_bootstrap()
            _raw, local_wiki = _local_wiki_dirs()
            scopes.append(("local", local_wiki))
        except RuntimeError as exc:
            if target == "local":
                raise
            warnings.append(f"local wiki unavailable; using global fallback: {exc}")
    if target in {"all", "global"}:
        scopes.append(("global", GLOBAL_WIKI_DIR))
    return scopes, warnings


def _safe_json_load(path: Path, root: Path | None = None) -> dict:
    try:
        data = json.loads(safe_read_text(path, root or path.parent))
        return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _safe_json_write(path: Path, data: dict) -> None:
    ensure_safe_directory(path.parent, path.parent, create=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}")
    try:
        safe_append_text(tmp, path.parent, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


@contextlib.contextmanager
def _registry_lock(registry_path: Path):
    """Serialize manifest updates so concurrent processes do not lose stable IDs."""
    lock_path = registry_path.with_suffix(registry_path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = -1
    try:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lock_path, flags, 0o644)
        if not stat.S_ISREG(os.fstat(fd).st_mode) or lock_path.is_symlink():
            raise OSError(f"refusing non-regular registry lock: {lock_path}")
        with os.fdopen(fd, "r+b", closefd=True) as lock_file:
            fd = -1
            lock_file.seek(0)
            if not lock_file.read(1):
                lock_file.write(b"0")
                lock_file.flush()
            lock_file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                lock_file.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    finally:
        if fd >= 0:
            os.close(fd)


def _wiki_page_files(wiki_dir: str) -> list[Path]:
    try:
        base = Path(wiki_dir).resolve()
    except OSError:
        return []
    out: list[Path] = []
    for sub in ("concepts", "entities", "sources"):
        subdir = base / sub
        if not subdir.is_dir():
            continue
        for path in subdir.rglob("*.md"):
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(base):
                    continue
                if path.resolve().is_file():
                    out.append(path)
            except OSError:
                continue
    return sorted(out)


def _rel_to_wiki(path: Path, wiki_dir: str) -> str:
    return path.resolve().relative_to(Path(wiki_dir).resolve()).as_posix()


def _wiki_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _doc_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()


def _stable_registry(wiki_dir: str) -> tuple[Path, dict]:
    path = Path(wiki_dir) / WIKI_MANIFEST_FILE
    data = _safe_json_load(path, Path(wiki_dir))
    data.setdefault("version", 1)
    data.setdefault("paths", {})
    data.setdefault("hashes", {})
    return path, data


def _stable_id_for(
    scope: str,
    wiki_dir: str,
    rel_path: str,
    content: str,
    *,
    persist: bool = True,
    registry: dict | None = None,
    active_paths: set[str] | None = None,
) -> str:
    registry_path = None
    loaded_registry = None
    if registry is None:
        registry_path, registry = _stable_registry(wiki_dir)
        loaded_registry = registry
    paths = registry.setdefault("paths", {})
    hashes = registry.setdefault("hashes", {})
    content_hash = _doc_hash(content)
    sid = paths.get(rel_path)
    hash_sid = hashes.get(content_hash)
    if not sid and hash_sid:
        active_paths = active_paths or set()
        hash_in_use = any(old_path != rel_path and old_sid == hash_sid and old_path in active_paths for old_path, old_sid in paths.items())
        if not hash_in_use:
            sid = hash_sid
    if not sid:
        sid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"lazyagent://llmwiki/{scope}/{rel_path}"))
    changed = paths.get(rel_path) != sid or hashes.get(content_hash) != sid
    if changed:
        paths[rel_path] = sid
        hashes[content_hash] = sid
        if persist and registry is loaded_registry:
            _safe_json_write(registry_path, registry)
    return sid


def _read_page(path: Path, wiki_dir: str) -> str:
    content = _read_regular_text_file(path, Path(wiki_dir), errors="replace")
    if content is None:
        raise OSError(f"unsafe or unreadable wiki page: {path}")
    return content


def _front_matter_value(content: str, key: str) -> str:
    if not content.startswith("---"):
        return ""
    end = content.find("\n---", 3)
    if end < 0:
        return ""
    m = re.search(rf"(?im)^\s*{re.escape(key)}\s*:\s*(.+?)\s*$", content[:end])
    return m.group(1).strip().strip('"\'') if m else ""


def _description_for(content: str, fallback: str) -> str:
    title = _front_matter_value(content, "title")
    if title:
        return title[:240]
    for line in content.splitlines():
        clean = line.strip().lstrip("#").strip()
        if clean and clean != "---" and not re.match(r"^[a-zA-Z_-]+:", clean):
            return clean[:240]
    return fallback


def _entry(
    scope: str,
    wiki_dir: str,
    path: Path,
    *,
    persist: bool = True,
    registry: dict | None = None,
    active_paths: set[str] | None = None,
) -> dict:
    content = _read_page(path, wiki_dir)
    rel_path = _rel_to_wiki(path, wiki_dir)
    stable_id = _stable_id_for(scope, wiki_dir, rel_path, content, persist=persist, registry=registry, active_paths=active_paths)
    stat = path.stat()
    doc_type = rel_path.split("/", 1)[0].rstrip("s") if "/" in rel_path else "doc"
    return {
        "scope": scope,
        "type": doc_type,
        "rel_path": rel_path,
        "abs_path": str(path.resolve()),
        "stable_id": stable_id,
        "stable_link": f"{DOC_URI_PREFIX}{stable_id}",
        "description": _description_for(content, path.stem),
        "updated_at": int(stat.st_mtime),
        "updated_at_ns": stat.st_mtime_ns,
        "size_bytes": stat.st_size,
    }


def wiki_manifest(target: str = "all", limit: int | None = 50, include_sources: bool = True) -> dict:
    """Return llmwiki manifest with stable IDs and descriptions. No LLM."""
    if target not in {"all", "local", "global"}:
        return {"error": "target phải là all/local/global", "items": [], "warnings": []}
    try:
        limit_int = None if limit is None else max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        return {"error": "limit phải là số nguyên", "items": [], "warnings": []}

    try:
        scopes, scope_warnings = _wiki_scopes(target)
    except RuntimeError as exc:
        return {"error": str(exc), "items": [], "warnings": []}
    candidates: list[tuple[str, str, Path]] = []
    for scope, wiki_dir in scopes:
        for path in _wiki_page_files(wiki_dir):
            rel = _rel_to_wiki(path, wiki_dir)
            if not include_sources and rel.startswith("sources/"):
                continue
            candidates.append((scope, wiki_dir, path))
    signature = []
    for scope, wiki_dir, path in candidates:
        try:
            stat = path.stat()
            signature.append((scope, _rel_to_wiki(path, wiki_dir), stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((scope, str(path), -1, -1))
    for scope, wiki_dir in scopes:
        registry_path = Path(wiki_dir) / WIKI_MANIFEST_FILE
        try:
            stat = registry_path.stat()
            signature.append((scope, WIKI_MANIFEST_FILE, stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((scope, WIKI_MANIFEST_FILE, -1, -1))
    cache_key = (target, include_sources, tuple((scope, str(Path(wiki_dir).resolve())) for scope, wiki_dir in scopes))
    signature_tuple = tuple(signature)
    with _WIKI_CACHE_LOCK:
        cached = _WIKI_MANIFEST_CACHE.get(cache_key)
        if cached and cached.get("signature") == signature_tuple:
            items = list(cached["items"])
            warnings = list(cached["warnings"])
            if limit_int is not None:
                items = items[:limit_int]
            return {"target": target, "count": len(items), "items": items, "warnings": warnings, "cache_hit": True}

    items: list[dict] = []
    warnings: list[str] = list(scope_warnings)
    registry_paths = sorted({Path(wiki_dir) / WIKI_MANIFEST_FILE for _scope, wiki_dir, _path in candidates}, key=str)
    with contextlib.ExitStack() as locks:
        for registry_path in registry_paths:
            locks.enter_context(_registry_lock(registry_path))
        registries: dict[tuple[str, str], tuple[Path, dict, str]] = {}
        for scope, wiki_dir, _path in candidates:
            key = (scope, wiki_dir)
            if key not in registries:
                registry_path, registry = _stable_registry(wiki_dir)
                registries[key] = (registry_path, registry, json.dumps(registry, ensure_ascii=False, sort_keys=True))
        active_paths_by_scope = {
            (scope, wiki_dir): {_rel_to_wiki(path, wiki_dir) for item_scope, item_dir, path in candidates if (item_scope, item_dir) == (scope, wiki_dir)}
            for scope, wiki_dir in scopes
        }
        for scope, wiki_dir, path in candidates:
            rel = _rel_to_wiki(path, wiki_dir)
            registry = registries[(scope, wiki_dir)][1]
            try:
                items.append(_entry(scope, wiki_dir, path, registry=registry, active_paths=active_paths_by_scope[(scope, wiki_dir)]))
            except Exception as exc:
                warnings.append(f"{scope}:{rel}: {exc}")
        for registry_path, registry, before in registries.values():
            if json.dumps(registry, ensure_ascii=False, sort_keys=True) != before:
                _safe_json_write(registry_path, registry)
    signature = [item for item in signature if item[1] != WIKI_MANIFEST_FILE]
    for scope, wiki_dir in scopes:
        registry_path = Path(wiki_dir) / WIKI_MANIFEST_FILE
        try:
            stat = registry_path.stat()
            signature.append((scope, WIKI_MANIFEST_FILE, stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((scope, WIKI_MANIFEST_FILE, -1, -1))
    signature_tuple = tuple(signature)
    items.sort(key=lambda x: (x["scope"] != "local", x["rel_path"]))
    with _WIKI_CACHE_LOCK:
        _WIKI_MANIFEST_CACHE[cache_key] = {
            "signature": signature_tuple,
            "items": list(items),
            "warnings": list(warnings),
        }
    if limit_int is not None:
        items = items[:limit_int]
    return {"target": target, "count": len(items), "items": items, "warnings": warnings, "cache_hit": False}


def wiki_get_link(doc_path: str, target: str = "all", label: str | None = None) -> dict:
    """Return stable link for a wiki doc path."""
    wanted = str(doc_path or "").strip().replace("\\", "/").lstrip("/")
    if not wanted:
        return {"error": "doc_path không được rỗng"}
    manifest = wiki_manifest(target=target, limit=None)
    for item in manifest.get("items", []):
        if item["rel_path"] == wanted or item["abs_path"].replace("\\", "/").endswith(wanted):
            link_label = label or Path(item["rel_path"]).stem
            return {**item, "markdown_link": f"[{link_label}]({item['stable_link']})"}
    return {"error": f"Không tìm thấy wiki doc: {doc_path}", "warnings": manifest.get("warnings", [])}


def wiki_resolve(stable_id: str, target: str = "all") -> dict:
    """Resolve stable_id or canonical/legacy stable URI to current wiki path."""
    raw = str(stable_id or "").strip()
    sid = raw.rstrip("/").rsplit("/", 1)[-1]
    if not sid:
        return {"error": "stable_id không được rỗng"}
    manifest = wiki_manifest(target=target, limit=None)
    for item in manifest.get("items", []):
        if item.get("stable_id") == sid:
            return item
    return {"error": f"Không tìm thấy stable_id: {stable_id}", "warnings": manifest.get("warnings", [])}


def _split_markdown_sections(content: str) -> list[dict]:
    sections: list[dict] = []
    heading_stack: list[tuple[int, str]] = []
    start_line = 1
    buf: list[str] = []

    def flush(end_line: int) -> None:
        text = "\n".join(buf).strip()
        if text:
            sections.append({
                "heading_path": " > ".join(title for _level, title in heading_stack),
                "start_line": start_line,
                "end_line": end_line,
                "content": text,
            })

    for idx, line in enumerate(content.splitlines(), 1):
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if m:
            flush(idx - 1)
            level = len(m.group(1))
            title = m.group(2).strip()
            heading_stack = [(lvl, txt) for lvl, txt in heading_stack if lvl < level]
            heading_stack.append((level, title))
            buf = [line]
            start_line = idx
            continue
        buf.append(line)
    flush(len(content.splitlines()) or 1)
    return sections


def _break_text(text: str, max_chars: int) -> int:
    if len(text) <= max_chars:
        return len(text)
    window = text[:max_chars]
    for pattern in ("\n\n", "。", "！", "？", ". ", "; ", ", ", " "):
        pos = window.rfind(pattern)
        if pos >= max(200, max_chars // 2):
            return pos + len(pattern)
    return max_chars


def wiki_chunk_markdown(content: str, chunk_size: int = WIKI_CHUNK_CHARS, overlap: int = WIKI_CHUNK_OVERLAP) -> list[dict]:
    """Markdown-aware, Unicode-safe chunker with heading path and line ranges."""
    try:
        chunk_size = max(200, min(int(chunk_size), 8000))
        overlap = max(0, min(int(overlap), chunk_size // 2))
    except (TypeError, ValueError):
        chunk_size = WIKI_CHUNK_CHARS
        overlap = WIKI_CHUNK_OVERLAP
    chunks: list[dict] = []
    for section in _split_markdown_sections(content):
        text = section["content"]
        offset = 0
        chunk_index = 0
        while offset < len(text):
            size = _break_text(text[offset:], chunk_size)
            part = text[offset:offset + size].strip()
            if part:
                chunks.append({
                    "content": part,
                    "heading_path": section["heading_path"],
                    "start_line": section["start_line"],
                    "end_line": section["end_line"],
                    "chunk_index": chunk_index,
                })
            if offset + size >= len(text):
                break
            offset += max(1, size - overlap)
            chunk_index += 1
    return chunks


def _tokens(text: str) -> list[str]:
    ascii_words = re.findall(r"(?u)\b\w{2,}\b", unicodedata.normalize("NFC", text).casefold())
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    cjk_bigrams = ["".join(cjk[i:i + 2]) for i in range(max(0, len(cjk) - 1))]
    return ascii_words + cjk + cjk_bigrams


def wiki_search(query: str, target: str = "all", limit: int = 10, mode: str = "keyword", aggregate_by: str = "content") -> dict:
    """Search llmwiki with static BM25-like scoring. Vector mode returns structured fallback."""
    if mode not in {"keyword", "hybrid", "vector"}:
        return {"error": "mode phải là keyword/hybrid/vector", "results": [], "warnings": []}
    if aggregate_by not in {"content", "doc", "folder"}:
        return {"error": "aggregate_by phải là content/doc/folder", "results": [], "warnings": []}
    if target not in {"all", "local", "global"}:
        return {"error": "target phải là all/local/global", "results": [], "warnings": []}
    if not isinstance(query, str):
        return {"error": "query phải là string", "results": [], "warnings": []}
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        return {"error": "limit phải là số nguyên", "results": [], "warnings": []}
    if mode == "vector":
        fallback = wiki_search(query, target=target, limit=limit, mode="keyword", aggregate_by=aggregate_by)
        manifest = wiki_manifest(target=target, limit=limit)
        return {
            "query": query,
            "mode": mode,
            "aggregate_by": aggregate_by,
            "results": fallback.get("results", []),
            "count": fallback.get("count", 0),
            "index_missing": True,
            "degraded": True,
            "error": "VECTOR_INDEX_NOT_AVAILABLE",
            "message": "Vector index unavailable; used manifest and local keyword fallback.",
            "fallback": {
                "strategy": "manifest_local_search",
                "manifest": manifest.get("items", []),
                "manifest_warnings": manifest.get("warnings", []),
            },
            "warnings": fallback.get("warnings", []),
        }

    if len(query) > 8192:
        return {"error": "query too long (max 8192 characters)", "results": [], "warnings": []}
    q_tokens = _tokens(query)
    if not q_tokens:
        return {"query": query, "results": [], "count": 0, "warnings": ["query không có token usable"]}

    warnings: list[str] = []
    manifest = wiki_manifest(target=target, limit=None)
    warnings.extend(manifest.get("warnings", []))
    manifest_items = manifest.get("items", [])
    try:
        scope_roots, _scope_warnings = _wiki_scopes(target)
    except RuntimeError as exc:
        return {"query": query, "results": [], "count": 0, "warnings": warnings + [str(exc)]}
    root_by_scope = {scope: Path(wiki_dir) for scope, wiki_dir in scope_roots}
    page_contents: list[tuple[dict, str]] = []
    search_signature_parts = []
    for item in manifest_items:
        try:
            wiki_root = root_by_scope.get(str(item.get("scope")))
            if wiki_root is None:
                raise OSError(f"wiki scope unavailable: {item.get('scope')}")
            content = _read_page(Path(item["abs_path"]), str(wiki_root))
            page_contents.append((item, content))
            search_signature_parts.append((
                item.get("scope"), item.get("abs_path"), item.get("rel_path"),
                item.get("updated_at_ns"), item.get("size_bytes"), _doc_hash(content),
            ))
        except Exception as exc:
            warnings.append(f"{item.get('scope')}:{item.get('rel_path')}: {exc}")
    search_signature = tuple(search_signature_parts)
    search_cache_hit = False
    with _WIKI_CACHE_LOCK:
        cached_docs = _WIKI_SEARCH_CACHE.get("docs", [])
        search_cache_hit = _WIKI_SEARCH_CACHE.get("signature") == search_signature
        docs = list(cached_docs) if search_cache_hit else []
    if not docs:
        for item, content in page_contents:
            for chunk in wiki_chunk_markdown(content):
                chunk_tokens = _tokens(chunk["content"] + " " + chunk.get("heading_path", ""))
                docs.append({**item, **chunk, "tokens": chunk_tokens})
        with _WIKI_CACHE_LOCK:
            _WIKI_SEARCH_CACHE["signature"] = search_signature
            _WIKI_SEARCH_CACHE["docs"] = list(docs)
    if not docs:
        return {"query": query, "results": [], "count": 0, "warnings": warnings}

    df: dict[str, int] = {}
    for doc in docs:
        for token in set(doc["tokens"]):
            df[token] = df.get(token, 0) + 1
    total = len(docs)
    scored = []
    for doc in docs:
        tf: dict[str, int] = {}
        for token in doc["tokens"]:
            tf[token] = tf.get(token, 0) + 1
        score = 0.0
        matched = []
        for token in q_tokens:
            if token not in tf:
                continue
            matched.append(token)
            score += tf[token] * (1.0 + (total / (1 + df.get(token, 0))))
        if score > 0:
            scored.append({**doc, "score": round(score, 4), "matched": sorted(set(matched))[:12]})
    scored.sort(key=lambda x: (-x["score"], x["scope"] != "local", x["rel_path"], x["chunk_index"]))

    if aggregate_by == "content":
        results = [_format_search_hit(item, "content") for item in scored[:limit]]
    else:
        grouped: dict[tuple[str, str], dict] = {}
        for item in scored:
            key = (
                item["scope"],
                item["rel_path"] if aggregate_by == "doc" else item["rel_path"].rsplit("/", 1)[0],
            )
            cur = grouped.get(key)
            if cur is None:
                grouped[key] = {**item, "hit_count": 1, "doc_paths": {item["rel_path"]}}
            else:
                cur["hit_count"] += 1
                cur["doc_paths"].add(item["rel_path"])
                cur["score"] = max(cur["score"], item["score"])
        ranked = sorted(grouped.values(), key=lambda x: (-x["score"], x["rel_path"]))[:limit]
        results = [_format_search_hit(item, aggregate_by) for item in ranked]
    if mode == "hybrid":
        warnings.append("Vector index không bật; hybrid degraded sang keyword search.")
    return {
        "query": query,
        "mode": mode,
        "aggregate_by": aggregate_by,
        "count": len(results),
        "results": results,
        "warnings": warnings,
        "cache_hit": search_cache_hit,
    }


def _format_search_hit(item: dict, aggregate_by: str) -> dict:
    hit = {
        "scope": item["scope"],
        "type": item["type"],
        "rel_path": item["rel_path"],
        "abs_path": item["abs_path"],
        "stable_id": item["stable_id"],
        "stable_link": item["stable_link"],
        "description": item["description"],
        "score": item["score"],
        "matched": item.get("matched", []),
        "aggregate_type": aggregate_by,
    }
    if aggregate_by == "content":
        hit.update({
            "heading_path": item.get("heading_path", ""),
            "line_start": item.get("start_line"),
            "line_end": item.get("end_line"),
            "chunk_index": item.get("chunk_index", 0),
            "content": item.get("content", "")[:500],
        })
    else:
        hit.update({
            "hit_count": item.get("hit_count", 1),
            "doc_count": len(item.get("doc_paths", {item["rel_path"]})),
        })
    return hit


def _safe_seed_doc(path: Path, workspace: Path) -> bool:
    try:
        rel = path.relative_to(workspace)
    except (OSError, ValueError):
        return False
    if not _is_regular_file_within(path, workspace):
        return False
    try:
        stat = path.stat()
    except OSError:
        return False
    if set(rel.parts) & SKIP_SEED_PARTS:
        return False
    name = path.name.lower()
    if not (
        path.is_file()
        and path.suffix.lower() in {".md", ".txt"}
        and not name.startswith(".env")
        and not name.endswith(".processing")
        and stat.st_size <= MAX_SEED_DOC_BYTES
    ):
        return False
    sample = _read_regular_text_file(path, workspace, max_chars=MAX_SEED_DOC_BYTES, errors="ignore")
    if sample is None:
        return False
    normalized = unicodedata.normalize("NFKC", sample)
    normalized = re.sub(r"[\u200b-\u200f\ufeff]", "", normalized)
    return not any(pattern in normalized for pattern in SENSITIVE_DOC_PATTERNS) and not SENSITIVE_DOC_RE.search(normalized)


def _copy_seed_doc(source: Path, target: Path, workspace: Path, raw_root: Path) -> bool:
    """Copy from an opened regular source file so a symlink cannot redirect seed content."""
    if not _safe_seed_doc(source, workspace):
        return False
    try:
        if not _ensure_managed_dir(target.parent, raw_root):
            return False
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(source, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode) or not _safe_seed_doc(source, workspace):
                return False
            with os.fdopen(fd, "rb", closefd=True) as f_in:
                fd = -1
                with target.open("xb") as f_out:
                    shutil.copyfileobj(f_in, f_out)
            return True
        finally:
            if fd >= 0:
                os.close(fd)
    except (OSError, ValueError):
        return False


def _seed_docs(workspace: Path) -> list[Path]:
    docs: list[Path] = []
    for path in sorted(workspace.glob("*.md")):
        if _safe_seed_doc(path, workspace):
            docs.append(path)
    for dirname in SEED_DOC_DIRS:
        base = workspace / dirname
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if _safe_seed_doc(path, workspace):
                docs.append(path)
            if len(docs) >= MAX_SEED_DOCS:
                return docs
    return docs[:MAX_SEED_DOCS]


def ensure_local_wiki_bootstrap() -> bool:
    """Create project wiki dirs and seed raw docs once for new projects."""
    raw_dir, wiki_dir = _local_wiki_dirs()
    raw_path = Path(raw_dir)
    wiki_path = Path(wiki_dir)
    marker = raw_path / BOOTSTRAP_MARKER
    workspace = raw_path.parent.parent
    try:
        workspace_root = workspace.resolve(strict=True)
        managed_root = raw_path.parent
        if managed_root.is_symlink() or (managed_root.exists() and not managed_root.resolve().is_relative_to(workspace_root)):
            raise RuntimeError("Refusing symlinked local llmwiki root")
    except OSError as exc:
        raise RuntimeError(f"Cannot validate local llmwiki root: {exc}") from exc
    if not _ensure_wiki_layout(raw_path, wiki_path):
        raise RuntimeError("Refusing unsafe local llmwiki managed directory")
    # Use the manifest lock so concurrent MCP processes cannot double-seed raw docs.
    with _registry_lock(wiki_path / WIKI_MANIFEST_FILE):
        pending = _pending_raw_files(raw_dir)
        if marker.exists() or pending or _wiki_has_pages(wiki_dir):
            if not _safe_bootstrap_marker(marker, raw_path):
                raise RuntimeError("Refusing unsafe local llmwiki bootstrap marker")
            return bool(pending)

        total_bytes = 0
        for doc in _seed_docs(workspace):
            try:
                total_bytes += doc.stat().st_size
            except OSError:
                continue
            if total_bytes > MAX_SEED_TOTAL_BYTES:
                break
            rel = doc.relative_to(workspace)
            target = raw_path / rel
            if target.exists():
                continue
            _copy_seed_doc(doc, target, workspace, raw_path)

        if not _safe_bootstrap_marker(marker, raw_path):
            raise RuntimeError("Refusing unsafe local llmwiki bootstrap marker")
        return bool(_pending_raw_files(raw_dir))


def wiki_pending_targets() -> list[str]:
    targets = []
    try:
        local_raw, _ = _local_wiki_dirs()
        ensure_local_wiki_bootstrap()
        if _pending_raw_files(local_raw):
            targets.append("local")
    except Exception:
        pass
    if _pending_raw_files(GLOBAL_RAW_DIR):
        targets.append("global")
    return targets


WIKI_INGEST_PROMPT = """Bạn là Wiki Ingestion Agent.
Nhiệm vụ của bạn là đọc nội dung tài liệu thô (raw document) và trích xuất thành các trang khái niệm (concepts) và thực thể (entities) theo định dạng Markdown có Front Matter.

1. **Concepts (Khái niệm/Quy tắc/Quyết định kiến trúc)**:
   - Các mẫu thiết kế (design patterns), quy định code, cách sửa lỗi chuẩn, hoặc quyết định kiến trúc dự án.
   - Mỗi concept viết vào một trang riêng.
   - Định dạng Front Matter:
     ---
     title: Tên Khái Niệm
     type: concept
     related: [[tên-khái-niệm-khác]] hoặc [[tên-thực-thể]]
     ---
     Nội dung chi tiết khái niệm, quy tắc, lý do, và ví dụ minh họa (nếu có).

2. **Entities (Thực thể/Schema/API Contract)**:
   - Các cấu trúc dữ liệu, schema database, hoặc API contracts của dự án.
   - Mỗi thực thể viết vào một trang riêng.
   - Định dạng Front Matter:
     ---
     title: Tên Thực Thể
     type: entity
     related: [[khái-niệm-liên-quan]]
     ---
     Nội dung chi tiết cấu trúc, trường dữ liệu, kiểu dữ liệu, API path, v.v.

Hãy phân tích tài liệu sau và trả về một JSON chứa danh sách các concepts và entities cần tạo:
{
  "concepts": [
    {"filename": "ten_file.md", "title": "Tiêu đề", "content": "Nội dung Markdown nguyên bản (bao gồm cả Front Matter)"}
  ],
  "entities": [
    {"filename": "ten_file.md", "title": "Tiêu đề", "content": "Nội dung Markdown nguyên bản (bao gồm cả Front Matter)"}
  ]
}
Trả về JSON thuần túy, không có markdown fence."""

async def wiki_ingest(target: str = "local") -> dict:
    """Ingest raw docs. target='local' (default) or 'global' (~/.claude/llmwiki/)."""
    if target not in {"local", "global"}:
        return {"error": "target phải là local/global", "processed": []}
    if target == "global":
        raw_dir = GLOBAL_RAW_DIR
        wiki_dir = GLOBAL_WIKI_DIR
    else:
        ensure_local_wiki_bootstrap()
        raw_dir, wiki_dir = _local_wiki_dirs()

    processed_dir = os.path.join(raw_dir, "processed")
    failed_dir = os.path.join(raw_dir, "failed")
    concepts_dir = os.path.join(wiki_dir, "concepts")
    entities_dir = os.path.join(wiki_dir, "entities")
    sources_dir = os.path.join(wiki_dir, "sources")

    if not _ensure_wiki_layout(Path(raw_dir), Path(wiki_dir)):
        return {"error": f"Unsafe llmwiki managed directory at {Path(raw_dir).parent}", "processed": []}

    recovered_claims = _recover_stale_processing_claims(raw_dir)
    raw_files = _pending_raw_files(raw_dir)
    
    if not raw_files:
        return {"message": "Không có tài liệu thô mới nào cần ingest", "processed": []}
        
    processed_count = 0
    details = []
    
    client = get_llm_client()
    agent = Agent(AgentRole.WORKER, client=client, system_prompt=WIKI_INGEST_PROMPT)
    
    for fname in raw_files:
        relative = Path(fname)
        raw_root = Path(raw_dir)
        if not _safe_raw_relative_path(relative):
            details.append({"file": fname, "status": "skipped", "error": "Unsafe raw path"})
            continue
        file_path = raw_root / relative
        if not _is_regular_file_within(file_path, raw_root):
            details.append({"file": fname, "status": "skipped", "error": "Raw file is not a safe regular file"})
            continue
        fpath = str(file_path)
        claim_path = fpath + ".processing"
        def _release_claim() -> None:
            claimed = Path(claim_path)
            target = Path(fpath)
            try:
                if (
                    _is_regular_file_within(claimed, raw_root)
                    and not target.exists()
                    and not target.parent.is_symlink()
                    and target.parent.resolve().is_relative_to(raw_root.resolve())
                ):
                    os.rename(claimed, target)
            except OSError:
                pass

        claimed = False
        for _attempt in range(20):
            try:
                # Hard-link then unlink is an atomic no-overwrite claim on one filesystem.
                os.link(fpath, claim_path, follow_symlinks=False)
                claimed_path = Path(claim_path)
                if not _is_regular_file_within(claimed_path, raw_root):
                    claimed_path.unlink(missing_ok=True)
                    raise OSError("Claim is not a safe regular file")
                try:
                    os.unlink(fpath)
                except OSError:
                    os.unlink(claim_path)
                    raise
                claimed = True
                break
            except OSError:
                # A simultaneous automatic ingest owns the same raw file.  Wait
                # briefly so callers get a completed shared result, not a flaky skip.
                if Path(claim_path).exists():
                    await asyncio.sleep(0.05)
                    if not Path(claim_path).exists() and not Path(fpath).exists():
                        details.append({"file": fname, "status": "success", "shared": True})
                        break
                    continue
                # The raw queue was snapshotted before another worker finished.
                # Treat its completed archive as shared success instead of a skip.
                if not Path(fpath).exists() and (Path(processed_dir) / relative).exists():
                    details.append({"file": fname, "status": "success", "shared": True})
                    break
                # The other worker may have released its hard-link before the
                # rename/archive becomes visible on Windows. Retry the claim.
                await asyncio.sleep(0.05)
                continue
        if not claimed:
            if not any(item.get("file") == fname and item.get("shared") for item in details):
                details.append({"file": fname, "status": "skipped", "error": "Already claimed by another worker"})
            continue
        try:
            content = _read_claimed_raw_file(Path(claim_path), raw_root)
            if content is None:
                details.append({"file": fname, "status": "skipped", "error": "Claim is not a safe regular file"})
                _release_claim()
                continue
            if _contains_prompt_control(content):
                failed = _safe_failed_destination(Path(failed_dir), relative)
                if failed is not None:
                    _move_claim_no_overwrite(claim_path, failed)
                    details.append({"file": fname, "status": "error", "error": "Prompt-control content moved to raw/failed"})
                else:
                    details.append({"file": fname, "status": "error", "error": "Prompt-control content"})
                    _release_claim()
                continue

            task = f"Trích xuất các khái niệm và thực thể từ tài liệu này:\n\nTên file: {fname}\nNội dung:\n{content}"
            res = await agent.run_async(task, json_mode=True)

            if res.status != "success":
                details.append({"file": fname, "status": "error", "error": res.error})
                _release_claim()
                continue

            data = {}
            try:
                from support_tools import _parse_json_object
                data = _parse_json_object(res.result)
            except Exception as e:
                failed = _safe_failed_destination(Path(failed_dir), relative)
                if failed is not None:
                    _move_claim_no_overwrite(claim_path, failed)
                    details.append({"file": fname, "status": "error", "error": f"Lỗi parse JSON: {e}; moved to raw/failed"})
                else:
                    details.append({"file": fname, "status": "error", "error": f"Lỗi parse JSON: {e}"})
                    _release_claim()
                continue

            if not isinstance(data, dict) or not isinstance(data.get("concepts", []), list) or not isinstance(data.get("entities", []), list):
                failed = _safe_failed_destination(Path(failed_dir), relative)
                if failed is not None:
                    _move_claim_no_overwrite(claim_path, failed)
                    details.append({"file": fname, "status": "error", "error": "Invalid LLM JSON schema; moved to raw/failed"})
                else:
                    details.append({"file": fname, "status": "error", "error": "Invalid LLM JSON schema"})
                    _release_claim()
                continue

            planned: list[tuple[Path, Path, str, str]] = []
            planned_paths: set[Path] = set()
            schema_error = ""
            for kind, base_dir, records in (
                ("concept", Path(concepts_dir), data["concepts"]),
                ("entity", Path(entities_dir), data["entities"]),
            ):
                for record in records:
                    if not isinstance(record, dict):
                        schema_error = f"Invalid {kind} entry from LLM"
                        break
                    destination = _safe_generated_destination(base_dir, record.get("filename"))
                    if destination is None or not isinstance(record.get("content", ""), str) or _contains_prompt_control(record.get("content", "")):
                        schema_error = f"Unsafe {kind} output filename or content"
                        break
                    if destination in planned_paths:
                        schema_error = f"Duplicate {kind} output filename"
                        break
                    planned_paths.add(destination)
                    planned.append((destination, base_dir, destination.name, record["content"]))
                if schema_error:
                    break
            if schema_error:
                failed = _safe_failed_destination(Path(failed_dir), relative)
                if failed is not None:
                    _move_claim_no_overwrite(claim_path, failed)
                    details.append({"file": fname, "status": "error", "error": f"{schema_error}; moved to raw/failed"})
                else:
                    details.append({"file": fname, "status": "error", "error": schema_error})
                    _release_claim()
                continue

            concepts_created = [name for _path, base, name, _content in planned if base == Path(concepts_dir)]
            entities_created = [name for _path, base, name, _content in planned if base == Path(entities_dir)]
            source_stem = Path(fname).with_suffix("").as_posix().replace("/", "_").replace("\\", "_")
            source_hash = hashlib.sha256(relative.as_posix().encode("utf-8")).hexdigest()[:10]
            source_path = _safe_generated_destination(Path(sources_dir), f"{source_stem}.{source_hash}.md")
            dest = _safe_processed_destination(Path(processed_dir), relative, preserve_existing=True)
            if source_path is None or dest is None:
                details.append({"file": fname, "status": "error", "error": "Unsafe or existing ingest output destination"})
                _release_claim()
                continue
            safe_fname = fname.replace("\r", " ").replace("\n", " ")
            source_content = f"""---
title: {json.dumps('Source Page for ' + safe_fname, ensure_ascii=False)}
type: source
source: {json.dumps('raw/' + safe_fname, ensure_ascii=False)}
---

Tài liệu thô đã được xử lý thành công thành các khái niệm và thực thể.
concepts: {concepts_created}
entities: {entities_created}
"""
            created: list[tuple[Path, Path]] = []
            try:
                for output_path, base_dir, _name, output_content in planned:
                    if not _safe_write_text_file(output_path, base_dir, output_content, exclusive=True):
                        raise OSError(f"Unable to create generated page: {output_path.name}")
                    created.append((output_path, base_dir))
                if not _safe_write_text_file(source_path, Path(sources_dir), source_content, exclusive=True):
                    raise OSError("Unable to create source page")
                created.append((source_path, Path(sources_dir)))
                if _move_claim_no_overwrite(claim_path, dest) is None:
                    raise OSError("Unable to archive processed raw document")
            except OSError as exc:
                for created_path, base_dir in reversed(created):
                    try:
                        if _is_regular_file_within(created_path, base_dir):
                            created_path.unlink()
                    except OSError:
                        pass
                details.append({"file": fname, "status": "error", "error": str(exc)})
                _release_claim()
                continue
            
            processed_count += 1
            details.append({
                "file": fname,
                "status": "success",
                "concepts": concepts_created,
                "entities": entities_created
            })
            
        except Exception as e:
            details.append({"file": fname, "status": "error", "error": str(e)})
            _release_claim()
        except BaseException:
            _release_claim()
            raise
            
    return {
        "message": f"Đã xử lý xong {processed_count}/{len(raw_files)} tài liệu thô",
        "details": details,
        "recovered_claims": recovered_claims,
    }


def wiki_query(query: str) -> dict:
    if not isinstance(query, str) or not query.strip():
        return {"error": "query must be a non-empty string", "query": query, "results_count": 0, "results": [], "warnings": []}
    results = []
    seen = set()
    query_text = query.strip().casefold()
    # Search local then global; `all` stays useful for clients without a workspace.
    scopes, warnings = _wiki_scopes("all")
    for scope, wiki_dir in scopes:
        wiki_root = Path(wiki_dir)
        for path in _wiki_page_files(wiki_dir):
            try:
                rel_path = _rel_to_wiki(path, wiki_dir)
                sub = rel_path.split("/", 1)[0]
            except (OSError, ValueError):
                continue
            if sub not in {"concepts", "entities"}:
                continue
            key = (scope, rel_path)
            if key in seen:
                continue
            content = _read_regular_text_file(path, wiki_root, errors="replace")
            if content is None:
                continue
            fname = path.name
            content_text = unicodedata.normalize("NFC", content).casefold()
            fname_text = unicodedata.normalize("NFC", fname).casefold()
            if query_text in content_text or query_text in fname_text:
                title = fname[:-3]
                m_title = re.search(r"title:\s*(.*?)\n", content)
                if m_title:
                    title = m_title.group(1).strip()
                results.append({
                    "type": sub.rstrip("s"),
                    "filename": fname,
                    "title": title,
                    "scope": scope,
                    "path": str(path.resolve()),
                    "content": content,
                })
                seen.add(key)
    return {"query": query, "results_count": len(results), "results": results, "warnings": warnings}


def wiki_lint() -> dict:
    errors = []
    all_pages = {}
    all_page_records = []
    page_keys: set[tuple[str, str]] = set()
    basename_counts: dict[tuple[str, str], int] = {}
    basename_aliases: dict[tuple[str, str], tuple[str, str]] = {}

    scopes: list[tuple[str, str, str]] = []
    try:
        ensure_local_wiki_bootstrap()
        _local_raw, _local_wiki = _local_wiki_dirs()
        scopes.append((_local_wiki, _local_raw, "local"))
    except RuntimeError as exc:
        errors.append(f"[local] Bỏ qua local wiki: {exc}")
    scopes.append((GLOBAL_WIKI_DIR, GLOBAL_RAW_DIR, "global"))

    for wiki_dir, raw_dir, scope in scopes:
        if os.path.isdir(raw_dir):
            for pending in _pending_raw_files(raw_dir):
                errors.append(f"[{scope}] Tài liệu thô chưa được ingest: raw/{pending.replace(os.sep, '/')}")

        wiki_root = Path(wiki_dir)
        for path in _wiki_page_files(wiki_dir):
            try:
                rel_path = _rel_to_wiki(path, wiki_dir)
                sub, rel_filename = rel_path.split("/", 1)
            except (OSError, ValueError):
                continue
            if sub not in {"concepts", "entities", "sources"}:
                continue
            rel_stem = Path(rel_filename).with_suffix("").as_posix()
            basename = Path(rel_filename).stem
            rel_key = _wiki_key(rel_stem)
            page_info = {"type": sub, "filename": rel_filename, "path": str(path), "root": str(wiki_root), "scope": scope}
            scoped_rel_key = (scope, rel_key)
            if scoped_rel_key in page_keys:
                errors.append(f"[{scope}] Duplicate normalized page: {rel_filename}")
                continue
            page_keys.add(scoped_rel_key)
            all_page_records.append((rel_stem, basename, page_info))
            basename_key = (scope, _wiki_key(basename))
            basename_counts[basename_key] = basename_counts.get(basename_key, 0) + 1
            all_pages[scoped_rel_key] = page_info
            if basename_counts[basename_key] == 1 and basename_key not in page_keys:
                basename_aliases[basename_key] = basename_key
                all_pages[basename_key] = page_info
            elif basename_counts[basename_key] == 2:
                alias_key = basename_aliases.pop(basename_key, "")
                if alias_key and alias_key not in page_keys:
                    all_pages.pop(alias_key, None)

    all_page_keys_lower = set(all_pages)
    for _rel_stem, _basename, p_info in all_page_records:
        try:
            content = _read_regular_text_file(Path(p_info["path"]), Path(p_info["root"]), errors="replace")
            if content is None:
                errors.append(f"[{p_info['scope']}] Không thể đọc an toàn: wiki/{p_info['type']}/{p_info['filename']}")
                continue
            content = content.strip()
            if not content:
                errors.append(f"[{p_info['scope']}] Trang trống: wiki/{p_info['type']}/{p_info['filename']}")
                continue
            for link in re.findall(r"\[\[(.*?)\]\]", content):
                target = _wiki_key(link.split("|", 1)[0].split("#", 1)[0].strip())
                if target and (p_info["scope"], target) not in all_page_keys_lower:
                    errors.append(f"[{p_info['scope']}] Link hỏng: {p_info['type']}/{p_info['filename']} → [[{link}]]")
        except Exception as e:
            errors.append(f"[{p_info['scope']}] Không thể đọc: {p_info['type']}/{p_info['filename']}: {e}")

    return {
        "status": "success" if not errors else "issues_found",
        "errors_count": len(errors),
        "errors": errors,
    }

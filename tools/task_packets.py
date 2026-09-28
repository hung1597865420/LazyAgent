"""Portable task packets and append-only execution receipts."""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .context_fabric import context_bundle
from .routing import deterministic_route
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text
from .workspace_context import get_active_workspace_override


def _root() -> Path:
    return Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()


def _path() -> Path:
    root = _root()
    base = root / ".harness_packets"
    ensure_safe_directory(root, base, create=True)
    return base / "receipts.jsonl"


def _git(args: list[str]) -> str:
    try:
        result = subprocess.run(["git", "-C", str(_root()), *args], capture_output=True, text=True, timeout=4)
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _safe_files(files: list[str] | None) -> list[str]:
    root = _root()
    output = []
    for raw in files or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            path = (root / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
            if path != root and root not in path.parents:
                continue
            output.append(path.relative_to(root).as_posix())
        except (OSError, ValueError):
            continue
    return list(dict.fromkeys(output))[:100]


def task_packet(*, task: str, files: list[str] | None = None, checks: list[str] | None = None, context_budget: int = 12000) -> dict[str, Any]:
    """Create an in-memory packet with reproducible context and provenance."""
    if not str(task or "").strip():
        return {"status": "rejected", "error": "task_required"}
    clean_files = _safe_files(files)
    route = deterministic_route(task=task, files=clean_files, stage="task_packet", budget_chars=context_budget)
    bundle = context_bundle(task=task, files=clean_files, budget_chars=context_budget)
    provenance = {
        "workspace": str(_root()), "commit": _git(["rev-parse", "HEAD"]),
        "branch": _git(["branch", "--show-current"]), "dirty": bool(_git(["status", "--porcelain"])),
    }
    seed = {"task": str(task)[:8000], "files": clean_files, "context_digest": bundle.get("digest"), "provenance": provenance}
    packet_id = hashlib.sha256(json.dumps(seed, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
    return {
        "status": "completed", "schema": "task_packet.v1", "packet_id": packet_id, "task": str(task)[:8000],
        "scope": {"files": clean_files, "checks": [str(item)[:120] for item in (checks or [])[:80]]},
        "route": route, "context": {"digest": bundle.get("digest"), "used_chars": bundle.get("used_chars"), "selected": bundle.get("selected", [])},
        "provenance": provenance, "rollback": "no workspace mutation was performed; receipts are append-only local artifacts",
        "llm_used": False,
    }


def task_packet_record(*, packet: dict[str, Any], results: list[dict[str, Any]] | None = None, outcome: str = "completed") -> dict[str, Any]:
    """Append a packet receipt; it does not execute task actions."""
    if not isinstance(packet, dict) or not packet.get("packet_id"):
        return {"status": "rejected", "error": "valid_packet_required"}
    receipt = {
        "schema": "task_receipt.v1", "receipt_id": hashlib.sha256(f"{packet['packet_id']}:{time.time_ns()}".encode()).hexdigest()[:24],
        "packet_id": str(packet["packet_id"]), "packet_digest": hashlib.sha256(json.dumps(packet, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest(),
        "results": list(results or [])[:200], "outcome": str(outcome)[:80], "recorded_at": time.time(),
    }
    try:
        path = _path()
        safe_append_text(path, path.parent.parent, json.dumps(receipt, ensure_ascii=False, sort_keys=True) + "\n")
    except (OSError, TypeError, ValueError):
        return {"status": "fallback", "error": "task_receipt_store_unavailable", "receipt": receipt}
    return {"status": "recorded", "receipt": receipt}


def task_packet_list(*, limit: int = 30) -> dict[str, Any]:
    try:
        size = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit"}
    rows = []
    try:
        for line in safe_read_text(_path(), _root()).splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    except OSError:
        pass
    return {"status": "completed", "receipts": rows[-size:]}

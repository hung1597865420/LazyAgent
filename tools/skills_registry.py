"""Safe registry/audit for harness skills; discovery never installs anything."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text
from .workspace_context import get_active_workspace_override

_TIERS = {"trusted", "reviewed", "untrusted"}
_PERMISSIONS = {"read", "write", "network", "process", "global_config"}


def _path() -> Path:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    base = root / ".harness_skills"
    ensure_safe_directory(root, base, create=True)
    return base / "registry.jsonl"


def _lock_path() -> Path:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    base = root / ".harness_skills"
    ensure_safe_directory(root, base, create=True)
    return base / "lock.jsonl"


def _rows() -> list[dict[str, Any]]:
    try:
        rows = []
        path = _path()
        for line in safe_read_text(path, path.parent.parent).splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
        return rows
    except OSError:
        return []


def _append(row: dict[str, Any]) -> bool:
    try:
        path = _path()
        safe_append_text(path, path.parent.parent, json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        return True
    except (OSError, TypeError, ValueError):
        return False


def skill_registry(*, name: str = "", manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Register a manifest or list the latest known manifests; no installation."""
    if manifest is None:
        latest = {row.get("name"): row for row in _rows() if row.get("name")}
        return {"status": "completed", "skills": list(latest.values())}
    skill_name = str(manifest.get("name") or name).strip()
    tier = str(manifest.get("trust_tier") or "untrusted").lower()
    raw_permissions = manifest.get("permissions", [])
    clients = manifest.get("supported_clients", [])
    evidence = manifest.get("quality_evidence", [])
    if not isinstance(raw_permissions, list) or not isinstance(clients, list) or not isinstance(evidence, list):
        return {"status": "rejected", "error": "manifest_list_fields_required"}
    permissions = set(str(item) for item in raw_permissions)
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,120}", skill_name):
        return {"status": "rejected", "error": "invalid_skill_name"}
    if tier not in _TIERS or permissions - _PERMISSIONS:
        return {"status": "rejected", "error": "invalid_trust_tier_or_permissions"}
    source = str(manifest.get("source") or "local")[:1000]
    row = {"name": skill_name, "version": str(manifest.get("version") or "0")[:80], "trust_tier": tier, "source": source, "permissions": sorted(permissions), "supported_clients": clients[:20], "quality_evidence": evidence[:30], "enabled": bool(manifest.get("enabled", True)), "hash": hashlib.sha256(json.dumps(manifest, sort_keys=True, default=str).encode()).hexdigest(), "recorded_at": time.time()}
    if not _append(row):
        return {"status": "fallback", "error": "skill_registry_unavailable", "skill": row, "install_action": "not_performed"}
    return {"status": "recorded", "skill": row, "install_action": "not_performed"}


def skill_verify(name: str) -> dict[str, Any]:
    row = next((item for item in reversed(_rows()) if item.get("name") == name), None)
    if not row:
        return {"status": "not_found", "error": "skill_not_registered"}
    dangerous = set(row.get("permissions") or []) & {"write", "network", "process", "global_config"}
    return {"status": "completed", "skill": row, "safe_for_automatic_discovery": not dangerous, "requires_explicit_install_or_permission": bool(dangerous) or row.get("trust_tier") == "untrusted"}


def skill_audit(*, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    targets = [manifest] if manifest else _rows()
    findings = []
    for item in targets:
        if not isinstance(item, dict):
            findings.append({"state": "confirmed", "reason": "manifest is not an object"})
            continue
        text = json.dumps(item, ensure_ascii=False).lower()
        if "ignore previous" in text or "system prompt" in text:
            findings.append({"name": item.get("name"), "state": "confirmed", "reason": "prompt-control marker"})
        if item.get("trust_tier") == "untrusted" and set(item.get("permissions") or []) - {"read"}:
            findings.append({"name": item.get("name"), "state": "needs_validation", "reason": "untrusted skill requests elevated permission"})
    return {"status": "completed", "findings": findings, "safe": not findings, "action": "audit_only_no_install"}


def skill_discover(*, limit: int = 50) -> dict[str, Any]:
    """Statically discover workspace skill manifests without registering/installing them."""
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    try:
        size = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit", "skills": []}
    found = []
    try:
        for path in root.rglob("SKILL.md"):
            if any(part in {".git", "node_modules", ".venv", "venv", "__pycache__"} or part.startswith(".harness_") for part in path.parts):
                continue
            try:
                text = safe_read_text(path, root, max_bytes=20_000)
            except OSError:
                continue
            found.append({"path": str(path.relative_to(root)).replace("\\", "/"), "hash": hashlib.sha256(text.encode("utf-8")).hexdigest(), "prompt_control_marker": "ignore previous" in text.lower() or "system prompt" in text.lower()})
            if len(found) >= size:
                break
    except OSError:
        return {"status": "fallback", "error": "skill_discovery_unavailable", "skills": []}
    return {"status": "completed", "skills": found, "action": "discovered_only_no_install"}


def _latest() -> dict[str, dict[str, Any]]:
    return {str(row.get("name")): row for row in _rows() if row.get("name")}


def skill_lock(*, action: str = "status") -> dict[str, Any]:
    """Preview, write, or verify a local skill supply-chain lockfile.

    The lock only describes registered manifests. It never downloads, installs,
    enables, or changes a client/global configuration.
    """
    action = str(action or "status").lower()
    if action not in {"status", "preview", "write", "verify"}:
        return {"status": "rejected", "error": "invalid_lock_action"}
    entries = [
        {key: row.get(key) for key in ("name", "version", "hash", "trust_tier", "permissions", "source", "enabled")}
        for _name, row in sorted(_latest().items())
    ]
    payload = {"schema": "skill_lock.v1", "generated_at": time.time(), "skills": entries}
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True, default=str).encode()).hexdigest()
    path = _lock_path()
    if action in {"status", "preview"}:
        current: dict[str, Any] = {}
        try:
            current = json.loads(safe_read_text(path, path.parent.parent).splitlines()[-1])
        except (OSError, IndexError, json.JSONDecodeError):
            pass
        return {"status": "completed", "action": action, "lock_path": str(path), "lock": current, "candidate": payload, "digest": digest, "install_action": "not_performed"}
    if action == "write":
        try:
            # Append-only records retain a rollback/audit trail without unsafe replacement.
            safe_append_text(path, path.parent.parent, json.dumps({**payload, "digest": digest}, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            return {"status": "fallback", "error": "skill_lock_write_failed", "install_action": "not_performed"}
        return {"status": "recorded", "action": action, "lock_path": str(path), "digest": digest, "skills": entries, "install_action": "not_performed"}
    try:
        current = json.loads(safe_read_text(path, path.parent.parent).splitlines()[-1])
    except (OSError, IndexError, json.JSONDecodeError):
        return {"status": "not_found", "error": "skill_lock_not_found"}
    locked = current.get("skills") if isinstance(current, dict) else None
    locked_digest = str(current.get("digest") or "") if isinstance(current, dict) else ""
    return {"status": "completed", "valid": locked == entries and locked_digest == digest, "expected_digest": digest, "actual_digest": locked_digest, "drift": locked != entries or locked_digest != digest, "install_action": "not_performed"}


def skill_update_plan(*, manifests: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compare candidate manifests to the registry; never installs updates."""
    candidates = manifests or []
    if not isinstance(candidates, list) or not all(isinstance(item, dict) for item in candidates):
        return {"status": "rejected", "error": "manifests_must_be_object_list"}
    latest = _latest()
    changes = []
    for candidate in candidates[:100]:
        name = str(candidate.get("name") or "").strip()
        if not name:
            return {"status": "rejected", "error": "candidate_name_required"}
        current = latest.get(name)
        candidate_hash = hashlib.sha256(json.dumps(candidate, sort_keys=True, default=str).encode()).hexdigest()
        elevated = sorted(set(candidate.get("permissions") or []) - set((current or {}).get("permissions") or []))
        changes.append({"name": name, "state": "new" if not current else ("unchanged" if current.get("hash") == candidate_hash else "changed"), "current_version": (current or {}).get("version"), "candidate_version": candidate.get("version", "0"), "new_permissions": elevated, "requires_explicit_install": bool(elevated) or not current})
    return {"status": "completed", "changes": changes, "action": "preview_only_no_download_install_or_enable", "rollback": "retain the current lock and registry manifest"}

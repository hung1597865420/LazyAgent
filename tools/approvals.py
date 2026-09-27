"""Local approval receipts with explicit plan/workspace drift validation."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text
from .workspace_context import get_active_workspace_override

_RISKY = {"write", "delete", "deploy", "network_account", "merge", "global_config"}


def _path() -> Path:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    base = root / ".harness_approvals"
    ensure_safe_directory(root, base, create=True)
    return base / "receipts.jsonl"


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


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


def _append(item: dict[str, Any]) -> bool:
    try:
        path = _path()
        safe_append_text(path, path.parent.parent, json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
        return True
    except OSError:
        return False


def approval_plan(*, plan: Any, capabilities: list[str], scope: list[str] | None = None) -> dict[str, Any]:
    if not isinstance(capabilities, list):
        return {"status": "rejected", "error": "capabilities_required"}
    requested = {str(item) for item in capabilities}
    unknown = requested - _RISKY
    if unknown:
        return {"status": "rejected", "error": "unknown_capability", "unknown": sorted(unknown)}
    workspace = str(Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve())
    frame = {"plan": plan, "workspace": workspace, "capabilities": sorted(requested), "scope": sorted(str(x) for x in (scope or []))}
    result = {"status": "planned", "plan_digest": _digest(frame), "workspace": workspace, "capabilities": frame["capabilities"], "scope": frame["scope"], "approval_required": bool(requested)}
    try:
        from .decisions import decision_record
        decision_record(point="approval_requirement", recommendation="approval_required" if requested else "read_only", evidence=[{"capabilities": result["capabilities"], "scope": result["scope"]}])
    except Exception:
        pass
    return result


def approval_grant(*, plan: Any, capabilities: list[str], scope: list[str] | None = None, confirmation: str = "", ttl_seconds: int = 900) -> dict[str, Any]:
    preview = approval_plan(plan=plan, capabilities=capabilities, scope=scope)
    if preview.get("status") != "planned":
        return preview
    if str(confirmation).strip().lower() not in {"approve", "approved", "yes"}:
        return {"status": "needs_confirmation", "plan": preview, "required_confirmation": "approve"}
    try:
        ttl = max(30, min(int(ttl_seconds), 86400))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_ttl_seconds"}
    expiry = time.time() + ttl
    receipt = {"receipt_id": uuid.uuid4().hex, **preview, "granted_at": time.time(), "expires_at": expiry, "revoked": False}
    if not _append(receipt):
        return {"status": "fallback", "error": "approval_store_unavailable"}
    return {"status": "granted", "receipt": receipt}


def approval_verify(*, receipt_id: str, plan: Any, capabilities: list[str], scope: list[str] | None = None) -> dict[str, Any]:
    receipt = next((row for row in reversed(_rows()) if row.get("receipt_id") == receipt_id), None)
    current = approval_plan(plan=plan, capabilities=capabilities, scope=scope)
    if not receipt:
        return {"status": "denied", "reason": "receipt_not_found"}
    try:
        expired = time.time() > float(receipt.get("expires_at") or 0)
    except (TypeError, ValueError):
        expired = True
    if receipt.get("revoked") or expired:
        return {"status": "denied", "reason": "receipt_expired_or_revoked"}
    if receipt.get("plan_digest") != current.get("plan_digest") or receipt.get("workspace") != current.get("workspace"):
        return {"status": "denied", "reason": "plan_or_workspace_drift", "expected": receipt.get("plan_digest"), "actual": current.get("plan_digest")}
    return {"status": "approved", "receipt": receipt}


def approval_revoke(receipt_id: str) -> dict[str, Any]:
    row = next((row for row in reversed(_rows()) if row.get("receipt_id") == receipt_id), None)
    if not row:
        return {"status": "not_found", "error": "receipt_not_found"}
    if not _append({**row, "revoked": True, "revoked_at": time.time()}):
        return {"status": "fallback", "error": "approval_store_unavailable"}
    return {"status": "revoked", "receipt_id": receipt_id}

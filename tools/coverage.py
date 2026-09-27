"""Evidence-led local coverage ledger for review and security checks."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text
from .workspace_context import get_active_workspace_override

_STATES = {"confirmed", "needs_validation", "rejected"}


def _path() -> Path:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    base = root / ".harness_coverage"
    ensure_safe_directory(root, base, create=True)
    return base / "ledger.jsonl"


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


def coverage_plan(*, files: list[str], check_classes: list[str]) -> dict[str, Any]:
    if not isinstance(files, list) or not isinstance(check_classes, list):
        return {"status": "rejected", "error": "files_and_check_classes_required"}
    valid = []
    for item in files:
        normalized = str(item).replace("\\", "/")
        if normalized and not Path(normalized).is_absolute() and ".." not in Path(normalized).parts:
            valid.append(normalized)
    if len(valid) != len(files):
        return {"status": "rejected", "error": "unsafe_file_path"}
    return {"status": "planned", "surfaces": [{"file": path, "check_class": kind, "covered": False} for path in valid for kind in check_classes], "digest": hashlib.sha256(json.dumps([valid, check_classes], sort_keys=True).encode()).hexdigest()}


def coverage_record(*, file: str, check_class: str, state: str, evidence: str, verifier: str, source_digest: str = "") -> dict[str, Any]:
    evidence_text = "" if evidence is None else str(evidence)
    verifier_text = "" if verifier is None else str(verifier)
    if state not in _STATES or not evidence_text.strip() or not verifier_text.strip():
        return {"status": "rejected", "error": "state_evidence_and_independent_verifier_required"}
    normalized = str(file).replace("\\", "/")
    if Path(normalized).is_absolute() or ".." in Path(normalized).parts:
        return {"status": "rejected", "error": "unsafe_file_path"}
    row = {"file": normalized, "check_class": str(check_class)[:120], "state": state, "evidence": evidence_text[:8000], "verifier": verifier_text[:160], "source_digest": str(source_digest)[:160], "recorded_at": time.time()}
    try:
        path = _path()
        safe_append_text(path, path.parent.parent, json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        return {"status": "recorded", "record": row}
    except OSError:
        return {"status": "fallback", "error": "coverage_store_unavailable"}


def coverage_verify(*, files: list[str] | None = None) -> dict[str, Any]:
    if files is not None and not isinstance(files, list):
        return {"status": "rejected", "error": "files_must_be_list"}
    wanted = {str(item).replace("\\", "/") for item in (files or [])}
    rows = [row for row in _rows() if not wanted or row.get("file") in wanted]
    confirmed = [row for row in rows if row.get("state") == "confirmed"]
    return {"status": "completed", "records": rows, "confirmed": len(confirmed), "needs_validation": sum(row.get("state") == "needs_validation" for row in rows), "coverage": len(confirmed) / len(rows) if rows else 0.0}

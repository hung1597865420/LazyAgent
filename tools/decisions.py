"""Observable, bounded decision points with shadow mode as the default."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text
from .workspace_context import get_active_workspace_override

_POINTS = {"task_classification", "context_admission", "tool_risk", "approval_requirement", "completion", "lesson_promotion"}
_MODES = {"off", "shadow", "active"}


def _path() -> Path:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    base = root / ".harness_decisions"
    ensure_safe_directory(root, base, create=True)
    return base / "events.jsonl"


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


def decision_config(*, point: str, mode: str = "shadow") -> dict[str, Any]:
    if point not in _POINTS or mode not in _MODES:
        return {"status": "rejected", "error": "invalid_decision_point_or_mode", "points": sorted(_POINTS), "modes": sorted(_MODES)}
    event = {"type": "config", "point": point, "mode": mode, "at": time.time()}
    try:
        path = _path()
        safe_append_text(path, path.parent.parent, json.dumps(event, sort_keys=True) + "\n")
    except OSError:
        return {"status": "fallback", "error": "decision_store_unavailable"}
    return {"status": "recorded", "config": event}


def decision_status() -> dict[str, Any]:
    configs = {row.get("point"): row.get("mode") for row in _rows() if row.get("type") == "config"}
    return {"status": "completed", "points": {point: configs.get(point, "shadow") for point in sorted(_POINTS)}, "hard_floor": "static safety rules always apply"}


def decision_shadow_report(*, point: str | None = None) -> dict[str, Any]:
    rows = [row for row in _rows() if row.get("type") == "decision" and (point is None or row.get("point") == point)]
    return {"status": "completed", "events": rows, "count": len(rows), "note": "shadow events are evidence only and do not change behavior"}


def decision_record(*, point: str, recommendation: str, evidence: list[Any] | None = None) -> dict[str, Any]:
    status = decision_status()
    if point not in _POINTS:
        return {"status": "rejected", "error": "invalid_decision_point"}
    event = {"type": "decision", "point": point, "mode": status["points"][point], "recommendation": str(recommendation)[:1000], "evidence": list(evidence or [])[:30], "at": time.time()}
    try:
        path = _path()
        safe_append_text(path, path.parent.parent, json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        return {"status": "fallback", "error": "decision_store_unavailable", "decision": event, "applied": False}
    return {"status": "completed", "decision": event, "applied": event["mode"] == "active"}

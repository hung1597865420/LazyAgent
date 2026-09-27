"""Local-only, read-only control-plane data assembled from local ledgers."""
from __future__ import annotations

from typing import Any


def control_plane_status(*, limit: int = 30) -> dict[str, Any]:
    from .approvals import _rows as approval_rows
    from .coverage import _rows as coverage_rows
    from .decisions import decision_status
    from .evals import reliability_report
    from .knowledge import knowledge_list
    try:
        size = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit"}
    knowledge = knowledge_list(limit=size, include_deprecated=True)
    return {
        "status": "completed", "local_only": True, "listen_address": None,
        "dashboard": "not_started; explicit localhost start is required", "knowledge": {"count": knowledge.get("count", 0), "recent": knowledge.get("records", [])[:size]},
        "reliability": reliability_report(limit=size), "approvals": approval_rows()[-size:],
        "coverage": coverage_rows()[-size:], "decisions": decision_status(),
    }


def control_plane_api(*, action: str = "status", limit: int = 30) -> dict[str, Any]:
    if action != "status":
        return {"status": "rejected", "error": "read_only_status_api_only", "allowed": ["status"]}
    return control_plane_status(limit=limit)

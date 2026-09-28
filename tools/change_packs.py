"""Approval-gated production change packs that can never deploy by themselves."""
from __future__ import annotations

from typing import Any

from .approvals import approval_plan, approval_verify


def production_change_pack(*, plan: dict[str, Any], capabilities: list[str] | None = None, scope: list[str] | None = None, action: str = "preview", approval_receipt: str = "") -> dict[str, Any]:
    """Create or verify a production change pack; no external action is executed."""
    if not isinstance(plan, dict) or not plan:
        return {"status": "rejected", "error": "plan_object_required"}
    requested = capabilities or ["deploy"]
    if not isinstance(requested, list) or not isinstance(scope or [], list):
        return {"status": "rejected", "error": "capabilities_and_scope_must_be_lists"}
    action = str(action or "preview").lower()
    if action not in {"preview", "verify"}:
        return {"status": "rejected", "error": "invalid_action"}
    preview = approval_plan(plan={"kind": "production_change_pack.v1", "change": plan}, capabilities=requested, scope=scope or [])
    pack = {
        "schema": "production_change_pack.v1", "plan": plan, "approval": preview,
        "required_evidence": ["tests/lint result", "rollback procedure", "affected scope", "owner/on-call", "provenance/release review"],
        "automation": "safe checks and preview may run automatically; deploy/account/network mutations require a matching approval receipt",
        "deployment": "not executed by this tool",
    }
    if action == "preview":
        return {"status": "planned", "pack": pack}
    if not approval_receipt:
        return {"status": "needs_approval", "pack": pack, "reason": "approval_receipt_required"}
    verification = approval_verify(receipt_id=approval_receipt, plan={"kind": "production_change_pack.v1", "change": plan}, capabilities=requested, scope=scope or [])
    return {"status": "approved_for_external_executor" if verification.get("status") == "approved" else "needs_approval", "pack": pack, "approval": verification, "deployment": "still not executed; pass this verified pack to a separately authorized executor"}

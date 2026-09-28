"""Replayable local evaluation fixtures and reliability receipts."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_text
from .workspace_context import get_active_workspace_override


def _base() -> Path:
    return Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve() / ".harness_evals"


def _file(name: str) -> Path:
    root = Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()
    base = _base()
    ensure_safe_directory(root, base, create=True)
    path = base / name
    return path


def _read(name: str) -> list[dict[str, Any]]:
    try:
        rows = []
        path = _file(name)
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


def _append(name: str, value: dict[str, Any]) -> bool:
    try:
        path = _file(name)
        safe_append_text(path, path.parent.parent, json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")
        return True
    except (OSError, TypeError, ValueError):
        return False


def eval_fixture(*, fixture_id: str, task: str, assertions: list[dict[str, Any]], metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    if not fixture_id or not task or not isinstance(assertions, list) or not all(isinstance(item, dict) and item.get("kind", "equals") in {"equals", "contains", "truthy"} for item in assertions):
        return {"status": "rejected", "error": "fixture_id_task_and_assertions_required"}
    item = {"fixture_id": str(fixture_id)[:160], "task": str(task)[:8000], "assertions": assertions[:100], "metadata": metadata or {}, "updated_at": time.time()}
    if not _append("fixtures.jsonl", item):
        return {"status": "fallback", "error": "fixture_store_unavailable", "fixture": item}
    return {"status": "recorded", "fixture": item}


def _assert(actual: Any, assertion: dict[str, Any]) -> bool:
    kind, expected = assertion.get("kind", "equals"), assertion.get("expected")
    if kind == "equals":
        return actual == expected
    if kind == "contains":
        return str(expected) in str(actual)
    if kind == "truthy":
        return bool(actual)
    return False


def eval_run(*, fixture_id: str, output: Any, context_digest: str = "", model: str = "static", tool_versions: dict[str, Any] | None = None, cost: float = 0.0, latency_ms: float = 0.0) -> dict[str, Any]:
    fixture = next((row for row in reversed(_read("fixtures.jsonl")) if row.get("fixture_id") == fixture_id), None)
    if not fixture:
        return {"status": "not_found", "error": "fixture_not_found"}
    checks = [{"assertion": item, "passed": _assert(output, item)} for item in fixture.get("assertions", [])]
    passed = sum(1 for item in checks if item["passed"])
    try:
        safe_cost, safe_latency = max(0.0, float(cost)), max(0.0, float(latency_ms))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_run_metrics"}
    receipt = {
        "run_id": hashlib.sha256(f"{fixture_id}:{time.time_ns()}".encode()).hexdigest()[:20], "fixture_id": fixture_id,
        "context_digest": str(context_digest)[:128], "model": str(model)[:160], "tool_versions": tool_versions or {},
        "checks": checks, "score": passed / len(checks) if checks else 1.0, "cost": safe_cost,
        "latency_ms": safe_latency, "outcome": "passed" if passed == len(checks) else "failed", "created_at": time.time(),
    }
    if not _append("runs.jsonl", receipt):
        return {"status": "fallback", "error": "eval_run_store_unavailable", "receipt": receipt}
    return {"status": "completed", "receipt": receipt}


def record_run_receipt(*, task: str, context_digest: str = "", checks: list[dict[str, Any]] | None = None, outcome: str = "completed", tool_versions: dict[str, Any] | None = None) -> dict[str, Any]:
    """Persist an automatic, replayable static run receipt without an eval fixture."""
    rows = list(checks or [])[:200]
    receipt = {
        "run_id": hashlib.sha256(f"auto:{task}:{time.time_ns()}".encode()).hexdigest()[:20],
        "fixture_id": None, "task": str(task)[:8_000], "context_digest": str(context_digest)[:128],
        "model": "static_auto", "tool_versions": tool_versions or {}, "checks": rows,
        "score": sum(bool(row.get("ok", False)) for row in rows) / len(rows) if rows else 1.0,
        "cost": 0.0, "latency_ms": 0.0, "outcome": str(outcome)[:80], "created_at": time.time(),
    }
    if not _append("runs.jsonl", receipt):
        return {"status": "fallback", "error": "reliability_store_unavailable"}
    return {"status": "recorded", "receipt": receipt}


def eval_compare(*, fixture_id: str, baseline_run_id: str, candidate_run_id: str) -> dict[str, Any]:
    runs = {row.get("run_id"): row for row in _read("runs.jsonl") if row.get("fixture_id") == fixture_id}
    old, new = runs.get(baseline_run_id), runs.get(candidate_run_id)
    if not old or not new:
        return {"status": "not_found", "error": "comparison_runs_not_found"}
    return {"status": "completed", "fixture_id": fixture_id, "score_delta": new["score"] - old["score"], "cost_delta": new["cost"] - old["cost"], "latency_delta_ms": new["latency_ms"] - old["latency_ms"], "regression": new["score"] < old["score"]}


def reliability_report(*, limit: int = 100) -> dict[str, Any]:
    try:
        size = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit"}
    rows = _read("runs.jsonl")[-size:]
    total = len(rows)
    def numeric(row: dict[str, Any], key: str) -> float:
        try:
            return float(row.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0
    return {"status": "completed", "runs": total, "pass_rate": sum(row.get("outcome") == "passed" for row in rows) / total if total else 1.0, "average_score": sum(numeric(row, "score") for row in rows) / total if total else 1.0, "total_cost": sum(numeric(row, "cost") for row in rows), "receipts": rows}


def skill_eval_suite(*, skill_name: str, cases: list[dict[str, Any]], max_tool_calls: int = 8) -> dict[str, Any]:
    """Store golden and negative skill prompts with bounded tool expectations."""
    if not skill_name or not isinstance(cases, list) or not cases:
        return {"status": "rejected", "error": "skill_name_and_cases_required"}
    try:
        budget = max(0, min(int(max_tool_calls), 100))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_max_tool_calls"}
    normalised = []
    for index, case in enumerate(cases[:200]):
        if not isinstance(case, dict) or not str(case.get("prompt") or "").strip():
            return {"status": "rejected", "error": "case_prompt_required", "index": index}
        expected = case.get("expected_tools", [])
        forbidden = case.get("forbidden_tools", [])
        if not isinstance(expected, list) or not isinstance(forbidden, list):
            return {"status": "rejected", "error": "case_tool_lists_required", "index": index}
        normalised.append({"case_id": str(case.get("case_id") or f"case-{index + 1}")[:120], "kind": str(case.get("kind") or "golden")[:40], "prompt": str(case["prompt"])[:8000], "expected_tools": [str(item)[:120] for item in expected[:30]], "forbidden_tools": [str(item)[:120] for item in forbidden[:30]]})
    suite = {"suite_id": hashlib.sha256(f"{skill_name}:{time.time_ns()}".encode()).hexdigest()[:20], "skill_name": str(skill_name)[:160], "cases": normalised, "max_tool_calls": budget, "created_at": time.time()}
    if not _append("skill_suites.jsonl", suite):
        return {"status": "fallback", "error": "skill_suite_store_unavailable", "suite": suite}
    return {"status": "recorded", "suite": suite}


def skill_eval_run(*, suite_id: str, observed_tools: list[str], output: Any = "", cost: float = 0.0) -> dict[str, Any]:
    """Evaluate a supplied skill run trace; it never invokes the skill itself."""
    suite = next((row for row in reversed(_read("skill_suites.jsonl")) if row.get("suite_id") == suite_id), None)
    if not suite:
        return {"status": "not_found", "error": "skill_suite_not_found"}
    if not isinstance(observed_tools, list):
        return {"status": "rejected", "error": "observed_tools_must_be_list"}
    observed = [str(item)[:120] for item in observed_tools[:200]]
    checks = []
    for case in suite.get("cases", []):
        expected = set(case.get("expected_tools") or [])
        forbidden = set(case.get("forbidden_tools") or [])
        checks.append({"case_id": case.get("case_id"), "expected_present": expected.issubset(observed), "forbidden_absent": not forbidden.intersection(observed)})
    try:
        safe_cost = max(0.0, float(cost))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_cost"}
    passed = all(item["expected_present"] and item["forbidden_absent"] for item in checks) and len(observed) <= int(suite.get("max_tool_calls", 0))
    receipt = {"run_id": hashlib.sha256(f"skill:{suite_id}:{time.time_ns()}".encode()).hexdigest()[:20], "suite_id": suite_id, "skill_name": suite.get("skill_name"), "observed_tools": observed, "tool_budget": suite.get("max_tool_calls"), "checks": checks, "output_digest": hashlib.sha256(str(output).encode()).hexdigest(), "cost": safe_cost, "outcome": "passed" if passed else "failed", "created_at": time.time()}
    if not _append("skill_runs.jsonl", receipt):
        return {"status": "fallback", "error": "skill_run_store_unavailable", "receipt": receipt}
    return {"status": "completed", "receipt": receipt, "regression_gate": "passed" if passed else "blocked"}

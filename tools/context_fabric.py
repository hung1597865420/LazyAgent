"""Explainable, static-first context selection across local harness memory."""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .knowledge import knowledge_list
from .safe_local_io import safe_read_text
from .workspace_context import get_active_workspace_override


def _root() -> Path:
    return Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()


def _terms(text: str) -> set[str]:
    return {part.lower() for part in re.findall(r"[\w./:-]{2,}", text or "", flags=re.UNICODE)}


def _age_days(value: str) -> int | None:
    try:
        return max(0, int((time.time() - time.mktime(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ"))) // 86400))
    except (TypeError, ValueError):
        return None


def _excerpt(path: Path, query_terms: set[str], max_chars: int) -> dict[str, Any] | None:
    try:
        root = _root()
        text = safe_read_text(path, root, max_bytes=500_001)
    except OSError:
        return None
    if not text.strip() or len(text) > 500_000:
        return None
    lines = text.splitlines()
    hit = next((idx for idx, line in enumerate(lines) if query_terms.intersection(_terms(line))), 0)
    start = max(0, hit - 3)
    body = "\n".join(lines[start:start + 28])[:max_chars]
    return {"kind": "source_excerpt", "title": path.name, "source": str(path.relative_to(_root())).replace("\\", "/"), "content": body, "score": 1 if hit else 0, "reason": "contains query terms" if hit else "small local source fallback"}


def context_bundle(
    *, task: str, files: list[str] | None = None, budget_chars: int = 12000,
    include_sources: bool = True, include_deprecated: bool = False,
) -> dict[str, Any]:
    """Return selected and excluded context with deterministic reasons/costs."""
    try:
        budget = min(60_000, max(500, int(budget_chars)))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_budget_chars"}
    query_terms = _terms(task)
    candidates: list[dict[str, Any]] = []
    for record in knowledge_list(query=task, limit=100, include_deprecated=include_deprecated).get("records", []):
        content = "\n".join(filter(None, [str(record.get("title") or ""), str(record.get("summary") or "")]))
        score = len(query_terms.intersection(_terms(content))) * 10 + int(float(record.get("confidence") or 0) * 5)
        candidates.append({
            "kind": "knowledge", "stable_link": record.get("stable_link"), "title": record.get("title"),
            "source": record.get("source_path") or ".harness_knowledge/records.jsonl", "content": content,
            "score": score, "confidence": record.get("confidence", 0), "age_days": _age_days(str(record.get("updated_at") or "")),
            "reason": f"{score} static relevance score; state={record.get('state')}; type={record.get('doc_type')}",
        })
    if include_sources:
        for raw in files or []:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = _root() / candidate
            item = _excerpt(candidate, query_terms, max(800, budget // 4))
            if item:
                candidates.append(item)
    candidates.sort(key=lambda item: (int(item.get("score") or 0), str(item.get("title") or "")), reverse=True)
    selected, excluded, used = [], [], 0
    for item in candidates:
        item["token_estimate"] = max(1, (len(str(item.get("content") or "")) + 3) // 4)
        cost = len(str(item.get("content") or ""))
        if used + cost <= budget:
            selected.append(item)
            used += cost
        else:
            excluded.append({"title": item.get("title"), "source": item.get("source"), "reason": "excluded: context budget exhausted", "token_estimate": item["token_estimate"]})
    digest = hashlib.sha256("\n".join(str(item.get("stable_link") or item.get("source")) for item in selected).encode("utf-8")).hexdigest()
    return {
        "status": "completed", "schema": "context_bundle.v1", "task": task, "budget_chars": budget,
        "used_chars": used, "token_estimate": max(1, (used + 3) // 4), "digest": digest,
        "selected": selected, "excluded": excluded, "fallback": "static_local", "llm_used": False,
    }


def context_explain(*, task: str, files: list[str] | None = None, budget_chars: int = 12000) -> dict[str, Any]:
    bundle = context_bundle(task=task, files=files, budget_chars=budget_chars)
    return {"status": bundle.get("status"), "digest": bundle.get("digest"), "included": bundle.get("selected", []), "excluded": bundle.get("excluded", []), "policy": "deterministic local scoring; no hidden model call"}


def context_feedback(*, digest: str, stable_link: str | None = None, useful: bool = True, note: str = "") -> dict[str, Any]:
    """Store local feedback as a knowledge event without changing retrieval automatically."""
    from .knowledge import knowledge_capture_event
    result = knowledge_capture_event(event="idea", title="Context bundle feedback", summary=note[:1000], metadata={"bundle_digest": digest, "stable_link": stable_link, "useful": bool(useful)})
    return {"status": "recorded" if result.get("status") == "recorded" else result.get("status"), "feedback": result}

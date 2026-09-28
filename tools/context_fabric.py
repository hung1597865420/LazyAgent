"""Explainable, static-first context selection across local harness memory."""
from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime, timezone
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


def context_timeline(*, task: str = "", stable_ids: list[str] | None = None, limit: int = 30) -> dict[str, Any]:
    """Return chronological knowledge evidence as the timeline context layer."""
    try:
        size = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit"}
    records = knowledge_list(query=task, limit=200, include_deprecated=True).get("records", [])
    wanted = {str(value).removeprefix("oc://doc/") for value in (stable_ids or []) if str(value).strip()}
    if wanted:
        records = [item for item in records if str(item.get("stable_id")) in wanted]
    events = []
    for item in records:
        stamp = str(item.get("updated_at") or item.get("created_at") or "")
        events.append({
            "at": stamp, "stable_link": item.get("stable_link"), "doc_type": item.get("doc_type"),
            "state": item.get("state"), "title": item.get("title"), "summary": item.get("summary"),
            "source": item.get("source_path") or ".harness_knowledge/records.jsonl",
            "version": item.get("version", 1),
        })
    events.sort(key=lambda event: (event["at"], str(event.get("stable_link") or "")), reverse=True)
    return {
        "status": "completed", "schema": "context_timeline.v1", "task": str(task)[:8000],
        "events": events[:size], "count": len(events), "fallback": "local_knowledge_only",
        "llm_used": False,
    }


def context_compact(*, content: str, max_chunk_chars: int = 1500, overlap_chars: int = 200) -> dict[str, Any]:
    """Losslessly partition Unicode text into overlap-addressable context chunks."""
    if not isinstance(content, str):
        return {"status": "rejected", "error": "content_must_be_string"}
    try:
        chunk_size, overlap = int(max_chunk_chars), int(overlap_chars)
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_compaction_bounds"}
    if not 100 <= chunk_size <= 20_000 or not 0 <= overlap < chunk_size:
        return {"status": "rejected", "error": "invalid_compaction_bounds"}
    chunks = []
    start = 0
    while start < len(content):
        end = min(len(content), start + chunk_size)
        # Prefer a nearby newline so chunks remain readable without losing bytes.
        if end < len(content):
            boundary = content.rfind("\n", start + max(1, chunk_size // 2), end)
            if boundary > start:
                end = boundary + 1
        body = content[start:end]
        chunks.append({"index": len(chunks), "start": start, "end": end, "content": body, "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()})
        if end == len(content):
            break
        start = end - overlap
    restored = "".join(chunk["content"] if index == 0 else chunk["content"][max(0, chunks[index - 1]["end"] - chunk["start"]):] for index, chunk in enumerate(chunks))
    return {
        "status": "completed", "schema": "context_compact.v1", "chunks": chunks,
        "source_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "lossless": restored == content, "llm_used": False,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

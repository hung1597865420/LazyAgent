"""Rebuildable evidence graph with explicit and clearly-labelled inferred edges."""
from __future__ import annotations

from collections import deque
from typing import Any

from .knowledge import knowledge_list


def _id(value: Any) -> str:
    return str(value or "").removeprefix("oc://doc/")


def _graph(query: str = "", limit: int = 200) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    records = knowledge_list(query=query, limit=limit, include_deprecated=True).get("records", [])
    nodes = {}
    edges = []
    for record in records:
        source = _id(record.get("stable_id"))
        if not source:
            continue
        nodes[source] = {"stable_id": source, "stable_link": record.get("stable_link"), "title": record.get("title"), "doc_type": record.get("doc_type"), "state": record.get("state"), "source_path": record.get("source_path")}
        for relation in record.get("relations") or []:
            if not isinstance(relation, dict):
                continue
            target = _id(relation.get("target") or relation.get("stable_id") or relation.get("to"))
            if target:
                edges.append({"from": source, "to": target, "kind": str(relation.get("kind") or "related"), "confidence": float(relation.get("confidence", 1.0) or 0), "provenance": "explicit", "source_ref": record.get("stable_link")})
        for evidence in record.get("evidence") or []:
            if isinstance(evidence, dict) and evidence.get("path"):
                target = f"file:{evidence['path']}"
                nodes.setdefault(target, {"stable_id": target, "title": str(evidence["path"]), "doc_type": "source"})
                edges.append({"from": source, "to": target, "kind": str(evidence.get("kind") or "evidence"), "confidence": 1.0, "provenance": "explicit", "source_ref": record.get("stable_link")})
    # Inferred tag edges are intentionally low confidence and never hidden.
    by_tag: dict[str, list[str]] = {}
    for record in records:
        source = _id(record.get("stable_id"))
        for tag in record.get("tags") or []:
            by_tag.setdefault(str(tag).lower(), []).append(source)
    for tag, members in by_tag.items():
        for left, right in zip(sorted(set(members)), sorted(set(members))[1:]):
            edges.append({"from": left, "to": right, "kind": f"shared_tag:{tag}", "confidence": 0.3, "provenance": "inferred", "source_ref": "tags"})
    return nodes, edges


def evidence_graph(*, query: str = "", limit: int = 100) -> dict[str, Any]:
    try:
        size = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit"}
    nodes, edges = _graph(query, size)
    return {"status": "completed", "schema": "evidence_graph.v1", "nodes": list(nodes.values())[:size], "edges": edges[: size * 4], "explicit_edges": sum(edge["provenance"] == "explicit" for edge in edges), "inferred_edges": sum(edge["provenance"] == "inferred" for edge in edges), "storage": "rebuildable_from_knowledge_jsonl", "llm_used": False}


def evidence_path(*, source: str, target: str, query: str = "", max_hops: int = 6) -> dict[str, Any]:
    left, right = _id(source), _id(target)
    if not left or not right:
        return {"status": "rejected", "error": "source_and_target_required"}
    try:
        hops = max(1, min(int(max_hops), 12))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_max_hops"}
    nodes, edges = _graph(query, 500)
    adjacency: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        adjacency.setdefault(edge["from"], []).append(edge)
    queue = deque([(left, [])])
    seen = {left}
    while queue:
        current, path = queue.popleft()
        if current == right:
            return {"status": "completed", "path": path, "hops": len(path), "nodes": [nodes.get(left, {"stable_id": left}), nodes.get(right, {"stable_id": right})], "explanation": "Every edge carries explicit or inferred provenance and confidence."}
        if len(path) >= hops:
            continue
        for edge in adjacency.get(current, []):
            if edge["to"] not in seen:
                seen.add(edge["to"])
                queue.append((edge["to"], path + [edge]))
    return {"status": "not_found", "reason": "no_evidence_path_within_max_hops", "max_hops": hops, "known_nodes": len(nodes)}

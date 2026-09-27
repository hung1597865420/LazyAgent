"""Local, append-only knowledge records for the harness.

JSONL is the source of truth.  The SQLite file is a disposable lookup index so
knowledge stays portable, inspectable, and recoverable after an interrupted run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import calendar
import uuid
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_append_text, safe_read_bytes, safe_read_text
from .workspace_context import get_active_workspace_override

_LOCK = threading.RLock()
_TYPES = {"idea", "lesson", "decision", "experiment", "incident"}
_STATES = {"inbox", "validated", "promoted", "deprecated"}
_AUTH_BEARER = re.compile(r"(?i)\bauthorization\s*[:=]\s*bearer\s+[^\s,;]+")
_SECRET = re.compile(r"(?i)\b(api[_-]?key|password|secret|token)\b\s*[:=]\s*[^\s,;]+")


def _root() -> Path:
    raw = get_active_workspace_override() or WORKSPACE_ROOT
    return Path(raw).resolve()


def _paths() -> tuple[Path, Path]:
    base = _root() / ".harness_knowledge"
    return base / "records.jsonl", base / "index.db"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe_text(value: Any, limit: int = 6000) -> str:
    text = "" if value is None else str(value)
    text = _AUTH_BEARER.sub("Authorization: Bearer [redacted]", text)
    return _SECRET.sub(lambda match: f"{match.group(1)}=[redacted]", text)[:limit]


def _safe_value(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[truncated]"
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, dict):
        return {str(k)[:120]: _safe_value(v, depth + 1) for k, v in list(value.items())[:80]}
    if isinstance(value, (list, tuple, set)):
        return [_safe_value(v, depth + 1) for v in list(value)[:80]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _safe_text(value, 1000)


def _normalise_stable_id(value: str) -> str:
    raw = str(value or "").strip().rstrip("/")
    if raw.startswith("oc://doc/"):
        raw = raw.rsplit("/", 1)[-1]
    return raw


def _valid_rel_path(value: str) -> str | None:
    if not value:
        return None
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    return candidate.as_posix()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE IF NOT EXISTS records (stable_id TEXT PRIMARY KEY, offset INTEGER NOT NULL, updated_at TEXT NOT NULL, doc_type TEXT NOT NULL, state TEXT NOT NULL, title TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS records_state ON records(state, doc_type)")
    return conn


def _read_all(records_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        for line in safe_read_text(records_path, _root()).splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    except OSError:
        return []
    return rows


def knowledge_rebuild_index() -> dict[str, Any]:
    """Rebuild the disposable index from append-only source records."""
    records_path, db_path = _paths()
    with _LOCK:
        try:
            if db_path.exists():
                db_path.unlink()
            conn = _connect(db_path)
            try:
                offset = 0
                try:
                    record_lines = safe_read_bytes(records_path, _root()).splitlines(keepends=True)
                except OSError:
                    record_lines = []
                for line in record_lines:
                    try:
                        item = json.loads(line.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        offset += len(line)
                        continue
                    if isinstance(item, dict) and item.get("stable_id"):
                        conn.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?, ?, ?)", (
                            str(item["stable_id"]), offset, str(item.get("updated_at") or ""),
                            str(item.get("doc_type") or "idea"), str(item.get("state") or "inbox"),
                            str(item.get("title") or ""),
                        ))
                    offset += len(line)
                conn.commit()
                count = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            finally:
                conn.close()
            return {"status": "completed", "records": count, "index_path": str(db_path)}
        except (OSError, sqlite3.DatabaseError) as exc:
            return {"status": "fallback", "error": "knowledge_index_unavailable", "detail": str(exc)}


def _append(record: dict[str, Any]) -> bool:
    records_path, db_path = _paths()
    encoded = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    with _LOCK:
        try:
            ensure_safe_directory(_root(), records_path.parent, create=True)
            try:
                offset = len(safe_read_bytes(records_path, _root()))
            except OSError:
                offset = 0
            safe_append_text(records_path, _root(), encoded.decode("utf-8"))
            try:
                conn = _connect(db_path)
                try:
                    conn.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?, ?, ?)", (
                        record["stable_id"], offset, record["updated_at"], record["doc_type"], record["state"], record["title"],
                    ))
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.DatabaseError:
                # The record is durable; a later lookup rebuilds this derivative.
                pass
            return True
        except (OSError, TypeError, ValueError):
            return False


def _current(stable_id: str) -> dict[str, Any] | None:
    sid = _normalise_stable_id(stable_id)
    if not sid:
        return None
    records_path, db_path = _paths()
    try:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT offset FROM records WHERE stable_id = ?", (sid,)).fetchone()
        finally:
            conn.close()
        if row:
            data = safe_read_bytes(records_path, _root())
            offset = int(row[0])
            item = json.loads(data[offset:].splitlines()[0].decode("utf-8", errors="replace"))
            if isinstance(item, dict) and item.get("stable_id") == sid:
                return item
    except (OSError, sqlite3.DatabaseError, ValueError, json.JSONDecodeError):
        pass
    # Index absence/corruption must never make retrieval crash.
    for item in reversed(_read_all(records_path)):
        if str(item.get("stable_id")) == sid:
            return item
    return None


def knowledge_record(
    *, title: str, summary: str = "", doc_type: str = "idea", entry_id: str | None = None,
    state: str = "inbox", confidence: float = 0.5, scope: str = "local", owner: str = "",
    tags: list[str] | None = None, evidence: list[Any] | None = None,
    relations: list[dict[str, Any]] | None = None, source_path: str | None = None,
    metadata: dict[str, Any] | None = None, stable_id: str | None = None,
) -> dict[str, Any]:
    """Append a validated, redactable knowledge record with a durable URI."""
    kind = str(doc_type or "idea").strip().lower()
    lifecycle = str(state or "inbox").strip().lower()
    clean_title = _safe_text(title, 240).strip()
    if kind not in _TYPES:
        return {"status": "rejected", "error": "invalid_doc_type", "allowed": sorted(_TYPES)}
    if lifecycle not in _STATES:
        return {"status": "rejected", "error": "invalid_state", "allowed": sorted(_STATES)}
    if not clean_title:
        return {"status": "rejected", "error": "title_required"}
    try:
        confidence = max(0.0, min(1.0, float(confidence)))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_confidence"}
    entry = _safe_text(entry_id or "", 160).strip() or hashlib.sha256(
        f"{kind}\0{clean_title}\0{summary}".encode("utf-8")
    ).hexdigest()[:20]
    sid = _normalise_stable_id(stable_id or "") or str(uuid.uuid5(uuid.NAMESPACE_URL, f"oc://doc/knowledge/{kind}/{entry}"))
    old = _current(sid)
    version = int(old.get("version", 0)) + 1 if old else 1
    path = _valid_rel_path(str(source_path or ""))
    if source_path and not path:
        return {"status": "rejected", "error": "unsafe_source_path"}
    now = _now()
    record = {
        "schema": "knowledge.v1", "stable_id": sid, "stable_link": f"oc://doc/{sid}",
        "entry_id": entry, "doc_type": kind, "title": clean_title, "summary": _safe_text(summary),
        "state": lifecycle, "confidence": confidence, "scope": _safe_text(scope, 80),
        "owner": _safe_text(owner, 160), "tags": sorted(set(_safe_text(x, 80) for x in (tags or []) if str(x).strip()))[:30],
        "evidence": _safe_value(evidence or []), "relations": _safe_value(relations or []),
        "source_path": path, "metadata": _safe_value(metadata or {}), "created_at": old.get("created_at", now) if old else now,
        "updated_at": now, "version": version,
    }
    if old:
        record["history"] = list(old.get("history") or [])[-9:] + [{"at": now, "from": old.get("state"), "to": lifecycle}]
    if not _append(record):
        return {"status": "fallback", "error": "knowledge_store_unavailable", "stable_link": record["stable_link"]}
    return {"status": "recorded", "record": record}


def knowledge_resolve(stable_id: str) -> dict[str, Any]:
    record = _current(stable_id)
    if not record:
        return {"status": "not_found", "error": "knowledge_stable_id_not_found", "stable_id": _normalise_stable_id(stable_id)}
    return {"status": "completed", "record": record}


def knowledge_list(
    *, query: str = "", doc_type: str | None = None, state: str | None = None,
    limit: int = 30, include_deprecated: bool = False,
) -> dict[str, Any]:
    try:
        limit = min(200, max(1, int(limit)))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_limit"}
    query_text = "" if query is None else str(query)
    terms = {part.lower() for part in re.findall(r"[\w.-]{2,}", query_text, flags=re.UNICODE)}
    latest: dict[str, dict[str, Any]] = {}
    for item in _read_all(_paths()[0]):
        sid = str(item.get("stable_id") or "")
        if sid:
            latest[sid] = item
    rows = []
    for item in latest.values():
        if doc_type and item.get("doc_type") != doc_type:
            continue
        if state and item.get("state") != state:
            continue
        if not include_deprecated and item.get("state") == "deprecated":
            continue
        blob = " ".join(str(item.get(k) or "") for k in ("title", "summary", "tags", "doc_type")).lower()
        score = sum(1 for term in terms if term in blob)
        if terms and not score:
            continue
        rows.append((score, item.get("updated_at", ""), item))
    rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return {"status": "completed", "records": [row[2] for row in rows[:limit]], "count": len(rows), "query": query_text}


def knowledge_promote(stable_id: str, *, state: str = "promoted", evidence: list[Any] | None = None) -> dict[str, Any]:
    current = _current(stable_id)
    if not current:
        return {"status": "not_found", "error": "knowledge_stable_id_not_found"}
    target = str(state or "promoted").lower()
    if target not in {"validated", "promoted", "deprecated"}:
        return {"status": "rejected", "error": "invalid_promotion_state"}
    merged_evidence = list(current.get("evidence") or []) + list(evidence or [])
    result = knowledge_record(
        title=str(current.get("title") or ""), summary=str(current.get("summary") or ""),
        doc_type=str(current.get("doc_type") or "idea"), entry_id=str(current.get("entry_id") or ""),
        state=target, confidence=float(current.get("confidence") or 0), scope=str(current.get("scope") or "local"),
        owner=str(current.get("owner") or ""), tags=list(current.get("tags") or []), evidence=merged_evidence,
        relations=list(current.get("relations") or []), source_path=current.get("source_path"),
        metadata=dict(current.get("metadata") or {}), stable_id=str(current.get("stable_id") or ""),
    )
    try:
        from .decisions import decision_record
        decision_record(point="lesson_promotion", recommendation=target, evidence=[{"stable_id": current.get("stable_id"), "result": result.get("status")}])
    except Exception:
        pass
    return result


def knowledge_freshness(*, max_age_days: int = 30, limit: int = 100) -> dict[str, Any]:
    try:
        max_age_days, limit = int(max_age_days), min(500, max(1, int(limit)))
    except (TypeError, ValueError):
        return {"status": "rejected", "error": "invalid_freshness_arguments"}
    cutoff = time.time() - max(0, max_age_days) * 86400
    stale = []
    for record in knowledge_list(limit=500, include_deprecated=False).get("records", []):
        try:
            stamp = time.strptime(str(record.get("updated_at")), "%Y-%m-%dT%H:%M:%SZ")
            is_stale = calendar.timegm(stamp) < cutoff
        except (TypeError, ValueError):
            is_stale = True
        if is_stale:
            stale.append(record)
    return {"status": "completed", "max_age_days": max_age_days, "stale": stale[:limit], "count": len(stale)}


def knowledge_capture_event(*, event: str, title: str, summary: str = "", evidence: list[Any] | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Safe automatic capture endpoint used by post-edit automation."""
    mapping = {"failed_check": "incident", "user_decision": "decision", "post_edit": "lesson", "idea": "idea"}
    return knowledge_record(title=title, summary=summary, doc_type=mapping.get(event, "idea"), state="inbox", evidence=evidence, metadata={"event": event, **(metadata or {})})

"""Local-only helpers for a confirmation-gated personal Obsidian vault."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


ALLOWED_DOC_TYPES = {"idea", "lesson", "note"}
MAX_TITLE_LENGTH = 140
MAX_CONTENT_LENGTH = 12_000


def vault_root() -> Path:
    raw = os.getenv("SECOND_BRAIN_VAULT", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / "Documents" / "Second Brain"


def _safe_slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    return slug[:64] or "note"


def _relative_note_path(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_content_note(path: Path) -> bool:
    return path.name not in {"AGENTS.md", "README.md"}


def vault_status() -> dict:
    root = vault_root()
    if not root.is_dir():
        return {"configured": False, "ready": False, "vault_name": root.name, "counts": {}, "recent": []}

    notes = [
        path for path in root.rglob("*.md")
        if ".obsidian" not in path.parts and _is_content_note(path)
    ]
    # Inbox is action queue, so show its user notes ahead of vault scaffolding.
    notes.sort(key=lambda path: (path.parent != root / "inbox", -path.stat().st_mtime, path.name))
    counts = {
        "notes": len(notes),
        "inbox": sum(1 for path in notes if path.parent == root / "inbox" and path.name != "README.md"),
        "ideas": sum(1 for path in notes if path.parent == root / "wiki" / "ideas"),
    }
    recent = [
        {
            "path": _relative_note_path(root, path),
            "title": path.stem,
            "updated_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        }
        for path in notes[:5]
    ]
    return {"configured": True, "ready": (root / "AGENTS.md").is_file(), "vault_name": root.name, "counts": counts, "recent": recent}


def create_preview(title: str, content: str, doc_type: str) -> dict:
    title = title.strip()
    content = content.strip()
    doc_type = doc_type.strip().lower()
    if not title or len(title) > MAX_TITLE_LENGTH or "\n" in title or "\r" in title:
        raise ValueError(f"title must contain 1-{MAX_TITLE_LENGTH} characters")
    if not content or len(content) > MAX_CONTENT_LENGTH:
        raise ValueError(f"content must contain 1-{MAX_CONTENT_LENGTH} characters")
    if doc_type not in ALLOWED_DOC_TYPES:
        raise ValueError("doc_type must be idea, lesson, or note")

    entry_id = uuid4().hex
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    filename = f"{datetime.now().strftime('%Y-%m-%d-%H%M%S')}-{_safe_slug(title)}.md"
    rel_path = f"inbox/{filename}"
    yaml_title = json.dumps(title, ensure_ascii=False)
    markdown = (
        "---\n"
        f"title: {yaml_title}\n"
        f"doc_type: {doc_type}\n"
        f"entry_id: {entry_id}\n"
        f"stable_id: oc://second-brain/{entry_id}\n"
        f"created_at: \"{now}\"\n"
        f"updated_at: \"{now}\"\n"
        "tags:\n"
        "  - second-brain\n"
        f"  - {doc_type}\n"
        "idea_box: false\n"
        "---\n\n"
        f"# {title}\n\n"
        f"{content}\n"
    )
    preview_id = hashlib.sha256(f"{entry_id}:{markdown}".encode("utf-8")).hexdigest()[:24]
    return {"preview_id": preview_id, "entry_id": entry_id, "path": rel_path, "markdown": markdown}


def save_preview(preview: dict) -> dict:
    root = vault_root()
    inbox = root / "inbox"
    if not (root / "AGENTS.md").is_file() or not inbox.is_dir():
        raise FileNotFoundError("Second Brain vault is not initialized")
    target = root / preview["path"]
    if target.parent != inbox or target.suffix != ".md":
        raise ValueError("preview target is outside the inbox")
    with target.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(preview["markdown"])
    return {"path": _relative_note_path(root, target), "entry_id": preview["entry_id"]}

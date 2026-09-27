"""Typed, local llmwiki lifecycle profiles with safe defaults.

Profiles are data, not executable instructions.  A repository may opt into a
stored profile, while every repository receives the conservative software
repository default without writing configuration at session start.
"""
from __future__ import annotations

import json
import os
import tempfile
import contextlib
from pathlib import Path
from typing import Any

from config import WORKSPACE_ROOT
from .safe_local_io import ensure_safe_directory, safe_read_text
from .workspace_context import get_active_workspace_override

_LIFECYCLE = ("inbox", "validated", "promoted", "deprecated")
_BUILTINS: dict[str, dict[str, Any]] = {
    "software_repository": {
        "entities": ["module", "api", "schema", "service", "decision", "incident", "lesson", "idea"],
        "relations": ["implements", "depends_on", "documents", "mitigates", "supersedes", "caused_by"],
        "required_evidence": {"promoted": ["source_link_or_test", "owner_or_scope"]},
        "retrieval": {"include_states": ["validated", "promoted"], "exclude_untrusted_instructions": True},
    },
    "product_delivery": {
        "entities": ["requirement", "journey", "metric", "experiment", "decision", "incident", "lesson", "idea"],
        "relations": ["measures", "validates", "blocks", "supersedes", "caused_by"],
        "required_evidence": {"promoted": ["acceptance_evidence", "owner_or_scope"]},
        "retrieval": {"include_states": ["validated", "promoted"], "exclude_untrusted_instructions": True},
    },
    "operations": {
        "entities": ["runbook", "service", "alert", "incident", "change", "decision", "lesson"],
        "relations": ["mitigates", "caused_by", "depends_on", "supersedes"],
        "required_evidence": {"promoted": ["verification", "owner_or_scope"]},
        "retrieval": {"include_states": ["validated", "promoted"], "exclude_untrusted_instructions": True},
    },
}


def _root() -> Path:
    return Path(get_active_workspace_override() or WORKSPACE_ROOT).resolve()


def _path() -> Path:
    return _root() / "llmwiki" / "wiki" / ".profile.json"


def _profile(name: str) -> dict[str, Any] | None:
    item = _BUILTINS.get(name)
    return {"name": name, "lifecycle": list(_LIFECYCLE), **item} if item else None


def _read_profile_file(path: Path) -> dict[str, Any]:
    root = _root()
    data = json.loads(safe_read_text(path, root))
    if not isinstance(data, dict):
        raise ValueError("profile is not an object")
    return data


def wiki_profile(*, action: str = "status", profile: str = "", config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Inspect/validate profiles; selecting a profile is explicit and local."""
    choice = str(profile or "").strip()
    if action == "list":
        return {"status": "completed", "profiles": [_profile(name) for name in sorted(_BUILTINS)]}
    if action == "status":
        try:
            stored = _read_profile_file(_path())
            return {"status": "completed", "profile": stored, "source": "repository"}
        except (OSError, ValueError, json.JSONDecodeError):
            return {"status": "fallback", "profile": _profile("software_repository"), "source": "safe_default"}
    if action == "validate":
        candidate = config or _profile(choice)
        if not isinstance(candidate, dict):
            return {"status": "rejected", "error": "unknown_or_missing_profile"}
        states = candidate.get("lifecycle", _LIFECYCLE)
        if not isinstance(states, list) or not set(states).issubset(_LIFECYCLE):
            return {"status": "rejected", "error": "invalid_lifecycle_states"}
        if not isinstance(candidate.get("entities", []), list) or not isinstance(candidate.get("relations", []), list):
            return {"status": "rejected", "error": "entities_and_relations_must_be_lists"}
        return {"status": "completed", "profile": candidate, "valid": True}
    if action == "select":
        candidate = _profile(choice)
        validation = wiki_profile(action="validate", config=candidate)
        if validation.get("status") != "completed":
            return validation
        try:
            path = _path()
            root = _root()
            managed = root / "llmwiki"
            ensure_safe_directory(root, managed, create=True)
            parent = ensure_safe_directory(root, managed / "wiki", create=True)
            if path.exists() and (path.is_symlink() or not path.is_file()):
                return {"status": "rejected", "error": "unsafe_profile_path"}
            fd, temp_name = tempfile.mkstemp(prefix=".profile.", suffix=".tmp", dir=str(parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(candidate, ensure_ascii=False, indent=2) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                # Recheck immediately before replacing to avoid following a newly
                # introduced symlink at the managed destination.
                if path.exists() and (path.is_symlink() or not path.is_file()):
                    return {"status": "rejected", "error": "unsafe_profile_path"}
                os.replace(temp_name, path)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(temp_name)
            return {"status": "recorded", "profile": candidate, "source": "repository"}
        except OSError:
            return {"status": "fallback", "error": "profile_store_unavailable", "profile": candidate}
    return {"status": "rejected", "error": "invalid_action", "allowed": ["list", "status", "validate", "select"]}

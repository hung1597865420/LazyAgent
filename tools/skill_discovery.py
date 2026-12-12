"""
Dynamic local discovery of installed Claude/Codex/Gemini Skill-tool skills.

Reads each installed SKILL.md's frontmatter (name/description/aliases/tags)
from disk at call time, so ui_skill_router/hallmark_bridge can recommend a
concrete installed skill for a task without hardcoding any personal skill
name into this public module. Static, no LLM, no mutation, no network.

Treat SKILL.md content as untrusted metadata: only name/description/aliases/
tags are extracted here; the body is never read or executed by this module.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SKILL_GLOB_ROOTS = (".agents/skills", ".claude/skills", ".codex/skills")
MAX_FRONTMATTER_BYTES = 64_000
# Common words that appear in almost every UI skill description; weighted low
# so they don't make a generic skill outscore a specific one.
GENERIC_TOKENS = {"ui", "ux", "design", "page", "component", "build", "create", "web", "app", "frontend", "interface"}
# Plain English stopwords carry no topic signal and must be dropped entirely,
# not just down-weighted, or they drown out real matches with noise overlap
# (e.g. "fix a database script" vs "fix-layout-shift" matching only on "a"/"fix").
STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "to", "of", "in", "on", "at",
    "for", "with", "and", "or", "not", "no", "this", "that", "these", "those", "it", "its", "as", "by",
    "from", "into", "like", "so", "does", "do", "did", "done", "will", "would", "can", "could", "should",
    "your", "you", "our", "their", "them", "when", "how", "what", "which", "who", "use", "using", "used",
    "any", "all", "if", "then", "than", "but", "also", "just", "only", "such", "each", "other", "some",
    "i", "me", "my", "we", "us", "has", "have", "had", "about", "up", "out", "over", "under",
}
_WORD_RE = re.compile(r"[a-z0-9]+")
# Accented text (Vietnamese, etc.) splits into short ASCII fragments around
# diacritics under the ASCII-only regex above (e.g. "giống" -> "gi", "ng").
# Those fragments carry no signal and coincidentally collide with each other
# across unrelated skills, so drop anything shorter than this unless it is a
# real short acronym worth keeping.
MIN_TOKEN_LEN = 3
SHORT_TOKEN_ALLOWLIST = {"ui", "ux", "ai", "js", "ts", "3d", "db", "os", "qa"}


@dataclass(frozen=True)
class SkillManifest:
    name: str
    path: str
    description: str
    source: str  # "project" | "user"
    aliases: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


def _normalize(word: str) -> str:
    # Cheap plural strip so "dashboards"/"components" match "dashboard"/"component".
    # No real stemmer: skip short words so acronyms like "css"/"aws" survive untouched.
    if len(word) >= 5 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _tokens(text: str) -> set[str]:
    words = (_normalize(w) for w in _WORD_RE.findall((text or "").lower()))
    return {
        w for w in words
        if w not in STOPWORDS and (len(w) >= MIN_TOKEN_LEN or w in SHORT_TOKEN_ALLOWLIST)
    }


def _split_list(value: str) -> tuple[str, ...]:
    value = (value or "").strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return tuple(p.strip().strip("'\"") for p in value.split(",") if p.strip().strip("'\""))


def _parse_frontmatter(path: Path) -> dict[str, str] | None:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")[:MAX_FRONTMATTER_BYTES]
    except OSError:
        return None
    if not raw.startswith("---"):
        return None
    end = raw.find("\n---", 3)
    if end == -1:
        return None
    data: dict[str, str] = {}
    key: str | None = None
    for line in raw[3:end].splitlines():
        if not line.strip():
            continue
        if line[:1] in " \t" and key:
            data[key] = f"{data[key]} {line.strip()}"
            continue
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        key = k.strip().lower()
        data[key] = v.strip()
    return data


def discover_installed_skills(root: Path) -> dict[str, Any]:
    """Scan project + user skill directories for SKILL.md manifests. Project wins over user on name clash."""
    scanned_roots: list[str] = []
    warnings: list[str] = []
    by_name: dict[str, SkillManifest] = {}

    search_order = [(root / rel, "project") for rel in SKILL_GLOB_ROOTS]
    search_order += [(Path.home() / rel, "user") for rel in SKILL_GLOB_ROOTS]

    for base, source in search_order:
        try:
            if not base.is_dir():
                continue
            scanned_roots.append(str(base))
            for entry in sorted(base.iterdir()):
                dir_name = entry.name.strip().lower()
                if dir_name in by_name and by_name[dir_name].source == "project":
                    continue  # project install already wins for this name
                skill_md = entry / "SKILL.md"
                try:
                    if not skill_md.is_file():
                        continue
                except OSError as exc:
                    warnings.append(f"{entry}: {exc}")
                    continue
                data = _parse_frontmatter(skill_md)
                if not data:
                    warnings.append(f"{skill_md}: missing or unparsable frontmatter")
                    by_name[dir_name] = SkillManifest(name=dir_name, path=str(skill_md), description="", source=source)
                    continue
                by_name[dir_name] = SkillManifest(
                    name=(data.get("name") or dir_name).strip().lower() or dir_name,
                    path=str(skill_md),
                    description=data.get("description", ""),
                    source=source,
                    aliases=_split_list(data.get("aliases", "")),
                    tags=_split_list(data.get("tags", "")),
                )
        except OSError as exc:
            warnings.append(f"{base}: {exc}")
            continue

    return {"skills": list(by_name.values()), "scanned_roots": scanned_roots, "warnings": warnings}


def _skill_tokens(skill: SkillManifest) -> tuple[set[str], set[str]]:
    name_tokens = _tokens(skill.name)
    desc_tokens = _tokens(skill.description) | _tokens(" ".join(skill.aliases)) | _tokens(" ".join(skill.tags))
    return name_tokens, desc_tokens


def _document_frequency(skills: list[SkillManifest]) -> dict[str, int]:
    """How many installed skills mention each word. A word that shows up in a
    large share of skills (e.g. "fix", "button", "animation" across many UI
    skills) is common vocabulary, not a specific signal -- same idea as
    GENERIC_TOKENS but discovered from the actual install instead of hardcoded.
    """
    df: dict[str, int] = {}
    for skill in skills:
        name_tokens, desc_tokens = _skill_tokens(skill)
        for tok in name_tokens | desc_tokens:
            df[tok] = df.get(tok, 0) + 1
    return df


def _score_skill(
    task_tokens: set[str], skill: SkillManifest, doc_freq: dict[str, int], common_threshold: int
) -> tuple[int, list[str], int]:
    name_tokens, desc_tokens = _skill_tokens(skill)
    score = 0
    reasons: list[str] = []
    overlap = (task_tokens & name_tokens) | (task_tokens & desc_tokens)

    def is_common(tok: str) -> bool:
        return tok in GENERIC_TOKENS or doc_freq.get(tok, 0) >= common_threshold

    for tok in sorted(task_tokens & name_tokens):
        score += 2 if is_common(tok) else 8
        reasons.append(f"name:{tok}")
    for tok in sorted(task_tokens & desc_tokens):
        score += 1 if is_common(tok) else 4
        reasons.append(f"desc:{tok}")
    if not skill.description:
        score = max(0, score - 10)
    return score, reasons, len(overlap)


def recommend_installed_skills(task: str, root: Path) -> dict[str, Any]:
    """Rank installed skills against task text. Deterministic, no LLM. Falls back to generic when nothing fits."""
    inventory = discover_installed_skills(root)
    skills = inventory["skills"]
    base = {"scanned_roots": inventory["scanned_roots"], "warnings": inventory["warnings"]}
    task_tokens = _tokens(task)
    if not skills:
        return {**base, "status": "no_skills_installed", "primary": None, "supporting": []}
    if not task_tokens:
        return {**base, "status": "no_task_text", "primary": None, "supporting": []}

    doc_freq = _document_frequency(skills)
    common_threshold = max(4, len(skills) // 6)
    scored = sorted(
        ((*_score_skill(task_tokens, skill, doc_freq, common_threshold), skill) for skill in skills),
        key=lambda item: item[0],
        reverse=True,
    )
    # Require at least 2 distinct overlapping words, not just score > 0 -- one
    # coincidental shared word (e.g. "fix" in an unrelated backend task) must
    # not be reported as a confident match.
    MIN_OVERLAP = 2
    top_score, _top_reasons, top_overlap, _top_skill = scored[0]
    if top_score <= 0 or top_overlap < MIN_OVERLAP:
        return {**base, "status": "no_match", "primary": None, "supporting": []}

    def as_dict(score: int, reasons: list[str], skill: SkillManifest) -> dict[str, Any]:
        return {"name": skill.name, "path": skill.path, "source": skill.source, "score": score, "reasons": reasons[:6]}

    primary_score, primary_reasons, _primary_overlap, primary_skill = scored[0]
    supporting = [
        as_dict(score, reasons, skill)
        for score, reasons, overlap, skill in scored[1:3]
        if score > 0 and overlap >= MIN_OVERLAP and score >= primary_score * 0.4
    ]
    runner_up_score = scored[1][0] if len(scored) > 1 and scored[1][2] >= MIN_OVERLAP else 0
    needs_selection = runner_up_score > 0 and (primary_score - runner_up_score) <= max(2, primary_score * 0.15)

    return {
        **base,
        "status": "matched",
        "needs_selection": needs_selection,
        "primary": as_dict(primary_score, primary_reasons, primary_skill),
        "supporting": supporting,
    }


def shortlist_installed_skills(task: str, root: Path, limit: int = 12) -> dict[str, Any]:
    """Wider net than recommend_installed_skills: every installed skill clearing
    MIN_OVERLAP, not just the top 3. For callers that pay for real LLM judgment
    downstream (skill_council) and want the judges doing the narrowing, not a
    cheap keyword cutoff deciding membership before judging even starts.
    """
    inventory = discover_installed_skills(root)
    skills = inventory["skills"]
    base = {"scanned_roots": inventory["scanned_roots"], "warnings": inventory["warnings"]}
    task_tokens = _tokens(task)
    if not skills:
        return {**base, "status": "no_skills_installed", "candidates": []}
    if not task_tokens:
        return {**base, "status": "no_task_text", "candidates": []}

    doc_freq = _document_frequency(skills)
    common_threshold = max(4, len(skills) // 6)
    scored = sorted(
        ((*_score_skill(task_tokens, skill, doc_freq, common_threshold), skill) for skill in skills),
        key=lambda item: item[0],
        reverse=True,
    )
    MIN_OVERLAP = 2
    candidates = [
        {"name": skill.name, "path": skill.path, "source": skill.source, "score": score, "reasons": reasons[:6]}
        for score, reasons, overlap, skill in scored
        if score > 0 and overlap >= MIN_OVERLAP
    ][:limit]
    if not candidates:
        return {**base, "status": "no_match", "candidates": []}
    return {**base, "status": "matched", "candidates": candidates}


def detect_existing_automation(root: Path) -> list[dict[str, Any]]:
    """Report locally-installed automation this agent should not duplicate (e.g. an Impeccable post-edit hook)."""
    found: list[dict[str, Any]] = []
    settings_path = root / ".claude" / "settings.local.json"
    try:
        text = settings_path.read_text(encoding="utf-8", errors="replace") if settings_path.is_file() else ""
    except OSError:
        text = ""
    if "impeccable" in text.lower() and "hooks" in text.lower():
        found.append({
            "name": "impeccable",
            "kind": "hook",
            "status": "installed_only",  # config evidence only; cannot confirm it fires without invoking it
            "evidence": str(settings_path),
            "action": "do_not_duplicate_post_edit_review",
        })
    return found

"""
Distilled optional integration routing for Hallmark and Spec Kit.

This module does not vendor either project and does not execute their CLIs.
It gives Agent Harness a cheap, static decision layer that downstream agents
and goal_runner prompts can use without bypassing runtime profiles.
"""
from __future__ import annotations

import os
import json
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from runtime_flags import load_feature_flags
from .core import _get_active_workspace
from . import skill_discovery

UI_EXTS = {".html", ".css", ".scss", ".sass", ".less", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".astro"}
DOC_EXTS = {".md", ".mdx", ".txt", ".rst", ".adoc"}
FEATURE_EXTS = UI_EXTS | {".py", ".go", ".rs", ".java", ".kt", ".cs", ".php", ".rb", ".sql", ".yaml", ".yml", ".json", ".toml"}

HALLMARK_TASK_WORDS = {
    "ui", "ux", "frontend", "front-end", "landing", "website", "web page", "homepage", "screen",
    "component", "button", "modal", "card", "dashboard", "redesign", "design", "layout", "responsive",
    "accessibility", "a11y", "visual", "style", "theme", "portfolio",
}
HALLMARK_EXPLICIT_WORDS = {"hallmark", "audit", "redesign", "study"}
UI_BASELINE_WORDS = {"ui", "layout", "spacing", "typography", "polish", "cleanup", "dashboard", "component", "button", "card"}
UI_A11Y_WORDS = {"a11y", "accessibility", "aria", "keyboard", "focus", "dialog", "form", "wcag", "screen reader"}
UI_MOTION_WORDS = {"motion", "animation", "transition", "jank", "scroll", "gsap", "framer", "motion/react", "slow animation"}
UI_METADATA_WORDS = {"metadata", "seo", "title", "description", "canonical", "open graph", "og:", "twitter card", "robots", "json-ld", "favicon"}
UI_UX_ADVISOR_WORDS = {
    "ui", "ux", "design", "redesign", "layout", "screen", "component", "dashboard", "landing",
    "homepage", "user flow", "usability", "interaction", "microcopy", "visual", "responsive",
}
UI_MOTION_CRAFT_WORDS = {
    "hover", "dropdown", "tooltip", "drawer", "toast", "easing",
    "spring animation", "spring physics", "micro-interaction",
    ":active", "button press", "press feedback", "entrance animation",
}

SPECKIT_TASK_WORDS = {
    "feature", "project", "new app", "new module", "implement", "build", "spec", "specification",
    "requirements", "plan", "tasks", "roadmap", "architecture", "api", "schema", "auth", "workflow",
    "payment", "realtime", "upload", "dashboard",
}
SMALL_CHANGE_WORDS = {
    "typo", "comment", "format", "rename variable", "small fix", "quick fix", "one line", "docs only",
}

PROFILE_RANK = {
    "off": 0,
    "light": 1,
    "standard": 2,
    "balanced": 4,
    "4": 4,
    "review": 5,
    "5": 5,
    "heavy": 7,
    "7": 7,
    "max": 9,
}


def _root(root: str | os.PathLike[str] | None = None) -> Path:
    return Path(root or _get_active_workspace()).expanduser().resolve()


def _norm_files(files: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in files or []:
        if not isinstance(item, str):
            continue
        rel = item.strip().replace("\\", "/")
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _ext(path: str) -> str:
    name = _basename(path)
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _has_any(text: str, words: set[str]) -> bool:
    lower = text.lower()
    return any(word in lower for word in words)


def _profile(root: Path) -> tuple[str, int, bool]:
    flags = load_feature_flags(root)
    profile = str(flags.get("profile") or os.getenv("HARNESS_PROFILE") or "standard").strip().lower()
    rank = PROFILE_RANK.get(profile, 2)
    llm = flags.get("llm", {})
    llm_enabled = bool(llm.get("enabled")) if isinstance(llm, dict) and "enabled" in llm else rank >= 4
    return profile, rank, llm_enabled


def _path_exists(root: Path, rel: str) -> bool:
    try:
        return (root / rel).exists()
    except OSError:
        return False


def _skill_exists(root: Path, name: str) -> bool:
    skill_file = f"{name}/SKILL.md"
    candidates = [
        root / ".agents" / "skills" / skill_file,
        root / ".codex" / "skills" / skill_file,
        root / ".claude" / "skills" / skill_file,
        Path.home() / ".agents" / "skills" / skill_file,
        Path.home() / ".codex" / "skills" / skill_file,
        Path.home() / ".claude" / "skills" / skill_file,
    ]
    return any(path.is_file() for path in candidates)


def _speckit_project_state(root: Path) -> dict[str, Any]:
    skill_globs = [
        ".agents/skills/speckit-*",
        ".claude/skills/speckit-*",
        ".codex/skills/speckit-*",
        ".gemini/commands/speckit*",
        ".claude/commands/speckit*",
    ]
    installed_skills = []
    for pattern in skill_globs:
        installed_skills.extend(str(p.relative_to(root)).replace("\\", "/") for p in root.glob(pattern))
    has_specs = any(_path_exists(root, rel) for rel in ("specs", ".specify", ".speckit"))
    return {
        "cli": bool(shutil.which("specify")),
        "project_initialized": has_specs or bool(installed_skills),
        "installed_artifacts": sorted(installed_skills)[:12],
    }


def _frontend_signal(task: str, files: list[str]) -> bool:
    return bool(any(_ext(f) in UI_EXTS for f in files) or _has_any(task, HALLMARK_TASK_WORDS | HALLMARK_EXPLICIT_WORDS))


def _ui_skill_route(task: str, files: list[str], root: Path) -> dict[str, Any]:
    text = "\n".join([task or "", "\n".join(files)])
    selected: list[dict[str, Any]] = []

    def add(slug: str, reason: str, checks: list[str]) -> None:
        if any(item["slug"] == slug for item in selected):
            return
        selected.append({"slug": slug, "reason": reason, "checks": checks})

    ui_files = [f for f in files if _ext(f) in UI_EXTS]
    html_like = any(_ext(f) in {".html", ".jsx", ".tsx", ".vue", ".svelte", ".astro"} for f in files)
    css_like = any(_ext(f) in {".css", ".scss", ".sass", ".less"} for f in files)
    route_like = any(_basename(f) in {"layout.tsx", "page.tsx", "head.tsx", "metadata.ts", "index.html"} for f in files)

    if ui_files or _has_any(text, UI_UX_ADVISOR_WORDS):
        add("ui-ux-advisor", "UI/UX change needs product-design critique before code and final visual checks.", [
            "Anchor the UI to user job, audience, success metric, and trade-off.",
            "Review the primary flow, decision points, and empty/loading/error states.",
            "Critique hierarchy, information scent, microcopy, affordance, spacing, typography, and color semantics.",
        ])
    if html_like or _has_any(text, UI_A11Y_WORDS):
        add("fixing-accessibility", "Interactive HTML/component surface detected.", [
            "Accessible names for every control; icon-only buttons need aria-label.",
            "Keyboard access, visible focus, dialog focus trap/restore.",
            "Form errors link via aria-describedby and set aria-invalid.",
        ])
    if css_like or _has_any(text, UI_MOTION_WORDS):
        add("fixing-motion-performance", "CSS/motion/performance signal detected.", [
            "Animate transform/opacity by default; avoid layout props.",
            "Do not drive animation from scroll events or continuous layout reads.",
            "Avoid large blur/backdrop-filter and persistent will-change.",
        ])
    if _has_any(text, UI_MOTION_CRAFT_WORDS):
        add("motion-craft", "Micro-interaction/easing taste signal detected (emilkowalski-inspired).", [
            "Pick easing by context: ease-out entering/exiting, ease-in-out on-screen moves, ease for hover; never ease-in.",
            "Cap UI animation under ~300ms; modals/drawers/toasts up to ~500ms.",
            "Scale entrances from 0.95 not 0; set transform-origin at the trigger, not center.",
            "Give interactive elements immediate press feedback, e.g. :active { transform: scale(0.97) }.",
            "Use transitions, not keyframes, for interruptible state; never animate high-frequency or keyboard-triggered actions.",
        ])
    if route_like or _has_any(text, UI_METADATA_WORDS):
        add("fixing-metadata", "Page route or SEO/social metadata signal detected.", [
            "Keep title, description, canonical, og:url consistent.",
            "Use absolute social image URLs and stable dimensions.",
            "Avoid duplicate metadata systems and noindex only when intentional.",
        ])
    if _has_any(text, {"redesign", "visual", "brand", "landing", "homepage", "screenshot", "review ui"}):
        add("improve-ui", "Broad UI review/redesign signal detected.", [
            "Sequence the pass: clarify intent/shape, critique UX, technical audit, then final polish (impeccable-inspired staged review).",
            "Prove each finding with contract, runtime path, and one deterministic correction.",
            "Stop at the top three supported findings.",
            "Use Hallmark preflight before edits and visual_reviewer after implementation when URL exists.",
        ])
    if ui_files or _has_any(text, UI_BASELINE_WORDS):
        add("baseline-ui", "General UI surface or component work.", [
            "Fix spacing, hierarchy, typography, empty/loading/error states.",
            "Prefer existing primitives and tokens before inventing new styles.",
            "Keep icon-only buttons accessible and stable in size.",
        ])

    selected = selected[:4]
    return {
        "triggered": bool(selected),
        "selected": selected,
        "max_selected": 4,
        "installed_skill_route": skill_discovery.recommend_installed_skills(text, root),
        "existing_automation": skill_discovery.detect_existing_automation(root),
        "topics": [
            "accessibility", "motion", "systems", "visual", "interaction",
            "performance", "craft", "taste", "typography", "color", "3d",
            "product intent", "user flow", "usability", "microcopy", "easing",
        ],
        "post_code_tools": ["a11y_auditor", "visual_reviewer"],
        "visual_reviewer_gate": "Score need 0-6 (visible surface changed? judgment-heavy? regression risk?) before looping visual_reviewer; cap at 3 passes without explicit user approval.",
    }


def ui_skill_router(
    *,
    task: str | None = None,
    changed_files: list[str] | None = None,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Ibelick + emilkowalski-motion-craft compact UI skill router; static and non-mutating."""
    workspace = _root(root)
    files = _norm_files(changed_files)
    profile, _rank, llm_enabled = _profile(workspace)
    route = _ui_skill_route(task or "", files, workspace)
    return {
        "status": "completed",
        "profile": profile,
        "llm_enabled": llm_enabled,
        "task": task or "",
        "files": files,
        "ui_route": route,
        "guidance": "Load at most four small UI checklists; prefer specific checks over broad visual review.",
    }


async def rewrite_task_for_routing(
    task: str,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """LLM rewrite of a raw task (any language, typos, vague phrasing) into a short
    keyword-rich English technical brief, for feeding into ui_skill_router/hallmark_bridge/
    skill_discovery -- those only do literal English keyword overlap and cannot understand
    Vietnamese or other non-English input on their own. This is a separate, explicitly-called
    step: the static routers stay LLM-free and zero-cost for the common case (already-English
    task text), and this is only worth calling when that text is unclear or non-English.
    Falls back to returning the original text unchanged if the profile blocks LLM, the task
    is empty, or the call errors/times out -- callers should use `rewritten` either way.
    """
    workspace = _root(root)
    profile, _rank, llm_enabled = _profile(workspace)
    original = task or ""
    if not llm_enabled or not original.strip():
        return {
            "status": "skipped", "profile": profile, "llm_enabled": llm_enabled,
            "original": original, "rewritten": original,
        }
    import asyncio
    from agents import AgentRole
    from .core import _llm_analyze
    prompt = (
        "Rewrite the task request below into a short technical English brief for a "
        "keyword-based UI/code skill router. In 1-3 short lines, state: the concrete "
        "intent/action, the surface type if any (landing page, dashboard, component, "
        "API, script, etc.), and any explicit quality/style signals (accessibility, "
        "motion/animation, redesign, responsive, SEO, security...). Translate non-English "
        "text to English. Do not add requirements the user did not state, do not answer "
        "or solve the task, only restate it. Output only the rewritten brief, no preamble.\n\n"
        f"Task: {original}"
    )
    try:
        raw = await asyncio.wait_for(_llm_analyze(prompt, role=AgentRole.WORKER), timeout=20)
    except Exception as exc:
        return {
            "status": "error", "profile": profile, "llm_enabled": llm_enabled,
            "original": original, "rewritten": original, "error": str(exc),
        }
    rewritten = (raw or "").strip()
    if not rewritten or rewritten.startswith("Error from Agent:"):
        return {
            "status": "error", "profile": profile, "llm_enabled": llm_enabled,
            "original": original, "rewritten": original, "error": rewritten or "empty response",
        }
    return {
        "status": "rewritten", "profile": profile, "llm_enabled": llm_enabled,
        "original": original, "rewritten": rewritten,
    }


_COUNCIL_JUDGE_ROLES = ("REVIEWER", "TESTER", "SECURITY")


_TRIAGE_CHUNK_SIZE = 20


async def _triage_relevant_skills(task: str, skills: list[Any], client: Any) -> list[str] | None:
    """Cheap/fast model pass over the whole installed-skill inventory, returning just the
    plausibly-relevant subset by name. Keeps the 3 expensive judges from having to read every
    off-domain skill (a Swift skill, an OS-automation CLI, ...) for a web design brief.

    Chunked into sequential batches of _TRIAGE_CHUNK_SIZE: a single pass asking one model to
    classify 60-80 flat skill entries in one shot was observed silently attending to only the
    first ~15 and ignoring the rest (no error, just missing real candidates like `hallmark`).
    Chunks also run sequentially rather than in parallel: they all hit the same single
    SCANNER-role model, and firing several requests at that one deployment concurrently was
    observed to return truncated/garbled JSON under shared load -- clean when run one at a time.

    Returns None only if every chunk's call failed, so the caller can fall back to the no-LLM
    keyword shortlist instead of losing auto-discovery entirely.
    """
    if not skills:
        return []
    from agents import Agent, AgentRole
    from .core import _parse_json_object

    async def _triage_chunk(chunk: list[Any]) -> list[str] | None:
        listing = "\n".join(f"- {s.name}: {(s.description or '(no description)')[:160]}" for s in chunk)
        prompt = (
            "Task brief:\n" + task + "\n\nInstalled skills (name: description):\n" + listing + "\n\n"
            "Return the names of skills plausibly relevant to doing this task well. Drop only skills "
            "from a clearly different domain (wrong language/platform, unrelated automation, unrelated "
            "subject matter). Keep anything borderline -- a later step scores pros/cons properly. "
            'Output ONLY JSON, no prose: {"relevant": ["<exact name>", ...]}'
        )
        try:
            res = await Agent(
                AgentRole.SCANNER, client,
                system_prompt=(
                    "You triage a short skill inventory for relevance to a task brief. Be inclusive on "
                    "borderline cases; exclude only skills from a clearly different domain."
                ),
            ).run_async(prompt, "", json_mode=True)
        except Exception:
            # A raised exception (timeout, connection error, ...) is still just a failed
            # chunk, same as res.status != "success" below -- it must not crash the whole
            # triage (and with it skill_council), or the no-LLM keyword fallback never runs.
            return None
        if res.status != "success":
            return None
        parsed = _parse_json_object(res.result or "")
        valid = {s.name for s in chunk}
        return [str(n).strip() for n in (parsed.get("relevant") or []) if str(n).strip() in valid]

    chunks = [skills[i:i + _TRIAGE_CHUNK_SIZE] for i in range(0, len(skills), _TRIAGE_CHUNK_SIZE)]
    # Sequential, not gather: every chunk hits the same single SCANNER-role model
    # (unlike the 3 differently-modeled judges below), and running them concurrently
    # against one model deployment was observed to silently truncate/garble responses
    # under shared load -- clean per-chunk results, garbage when fired in parallel.
    chunk_results = [await _triage_chunk(c) for c in chunks]

    surviving_chunks = [r for r in chunk_results if r is not None]
    if not surviving_chunks:
        return None
    # Round-robin across chunks, not a straight concatenation: the caller caps the
    # final candidate count, and a lenient chunk0 alone can return ~17/20 as
    # "relevant" -- concatenating in chunk order would exhaust that cap before
    # chunk1+ (design-taste-frontend, high-end-visual-design, ...) ever got a slot.
    interleaved: list[str] = []
    i = 0
    while any(i < len(chunk) for chunk in surviving_chunks):
        for chunk in surviving_chunks:
            if i < len(chunk):
                interleaved.append(chunk[i])
        i += 1
    return list(dict.fromkeys(interleaved)) or None


async def skill_council(
    *,
    task: str,
    candidate_skills: list[str] | None = None,
    max_demos: int = 3,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Multi-model council (3 independent judges, 3 different 9Router models) that
    scores candidate UI/design skills for this task with concrete pros/cons, then
    marks the top-rated ones demo_required.

    Complements `consult` (single-model narrowing, cheaper) with a real quorum when
    the decision matters enough to want more than one opinion. Does not replace the
    mockup-before-pick rule: a skill marked demo_required still needs exactly one
    demo built, and the user still picks after seeing it (see hallmark_bridge's
    cross_skill_demo_plan).

    Omit candidate_skills to auto-discover from the WHOLE installed-skill inventory:
    a cheap LLM pass triages every installed skill for relevance (chunked, so a large
    inventory doesn't silently lose candidates), and every skill that clears triage
    gets a real score from all 3 judges -- there is no fixed top-N cutoff before
    scoring. Only max_demos caps how many of the scored skills get demo_required.
    If every triage call fails, auto-discovery falls back to a no-LLM keyword
    shortlist (capped, lower recall) instead of failing outright. Triage needs
    legible task text; for vague or non-English input either pass candidate_skills
    explicitly or call rewrite_task_for_routing first.
    """
    workspace = _root(root)
    profile, rank, llm_enabled = _profile(workspace)
    task = (task or "").strip()
    if rank <= 0 or not llm_enabled:
        return {"status": "blocked_by_profile", "profile": profile, "reason": f"profile {profile} blocks LLM council"}
    if not task:
        return {"status": "error", "error": "task is required"}

    from config import get_llm_client

    client = get_llm_client()
    inventory = skill_discovery.discover_installed_skills(workspace)
    by_name = {skill.name: skill for skill in inventory["skills"]}

    names = list(dict.fromkeys(s.strip() for s in (candidate_skills or []) if s and s.strip()))
    auto_discovered = False
    triage_status = "not_run"
    if not names:
        auto_discovered = True
        triaged = await _triage_relevant_skills(task, inventory["skills"], client)
        if triaged:
            triage_status = "triaged"
            names = triaged
        else:
            triage_status = "fallback_keyword"
            auto = skill_discovery.shortlist_installed_skills(task, workspace, limit=12)
            names = [c["name"] for c in auto.get("candidates") or []]
    if len(names) < 2:
        return {
            "status": "no_candidates",
            "candidate_skills": names,
            "auto_discovery_method": triage_status,
            "reason": (
                "Need >=2 candidate skills. Pass candidate_skills explicitly, or make the task "
                "text specific/English enough for auto-discovery to surface more than one match."
            ),
        }

    briefs = [
        {
            "name": name,
            "description": (by_name[name].description if name in by_name else "")
            or "(no description on file; judge by name alone)",
        }
        for name in names
    ]
    judge_system_prompt = (
        "You are one independent judge on a design-skill selection council. You get a product/task "
        "brief and a list of candidate UI/design skills with their own descriptions. Score EACH "
        "candidate 0 to 10 for fit to THIS brief, with 1-3 concrete pros and 1-3 concrete cons "
        "grounded in the brief, not generic praise or caution. Output ONLY JSON, no prose: "
        '{"scores": [{"name": "<exact candidate name>", "score": <int 0-10>, '
        '"pros": ["..."], "cons": ["..."]}], "top_pick": "<name>"}'
    )

    import asyncio
    from agents import Agent, AgentRole
    from .core import _parse_json_object, _result_meta

    judge_roles = [AgentRole[name] for name in _COUNCIL_JUDGE_ROLES]
    # Same chunking as _triage_relevant_skills, and for the same reason: one judge
    # asked to score 40+ candidates in a single prompt was never exercised, but the
    # triage model showed that a long flat list silently loses items past ~15-20.
    # Chunk defensively so every candidate that survived triage actually gets scored,
    # not just the first chunk's worth of them.
    brief_chunks = [briefs[i:i + _TRIAGE_CHUNK_SIZE] for i in range(0, len(briefs), _TRIAGE_CHUNK_SIZE)]

    def _chunk_brief_text(chunk: list[dict[str, Any]]) -> str:
        return "Task brief:\n" + task + "\n\nCandidate skills:\n" + "\n".join(
            f"- {b['name']}: {b['description']}" for b in chunk
        )

    async def _judge_role(role: Any) -> list[Any]:
        # Sequential across this role's own chunks: all of a role's chunks hit the
        # same single model deployment, and concurrent calls to one deployment were
        # observed (in the triage stage) to return truncated/garbled JSON under
        # shared load. The 3 roles still run in parallel below -- each is a
        # genuinely different model, which is what makes that safe.
        results: list[Any] = []
        for chunk in brief_chunks:
            try:
                res = await Agent(role, client, system_prompt=judge_system_prompt).run_async(
                    _chunk_brief_text(chunk), "", json_mode=True
                )
            except Exception as exc:
                # A raised exception on one chunk (timeout, connection error, ...) must not
                # discard the scores this role already collected from earlier chunks -- keep
                # it as a failed-chunk marker and keep going, same fix as _triage_chunk.
                res = exc
            results.append(res)
        return results

    role_chunk_results = await asyncio.gather(
        *(_judge_role(role) for role in judge_roles), return_exceptions=True
    )

    per_skill: dict[str, dict[str, Any]] = {name: {"name": name, "judges": []} for name in names}
    judges_meta: list[dict[str, Any]] = []
    judge_score_counts: dict[str, int] = {}
    for role, chunk_results in zip(judge_roles, role_chunk_results):
        if isinstance(chunk_results, BaseException):
            judges_meta.append({"role": role.value, "status": "error", "error": str(chunk_results)})
            continue
        chunk_metas = [
            {"role": role.value, "status": "error", "error": str(res)}
            if isinstance(res, BaseException) else _result_meta(res)
            for res in chunk_results
        ]
        chunks_ok = sum(1 for m in chunk_metas if m.get("status") == "success")
        model_used = next((m.get("model") for m in chunk_metas if m.get("status") == "success"), None)
        judges_meta.append({
            "role": role.value,
            "status": "success" if chunks_ok > 0 else "error",
            "model": model_used,
            "duration_ms": sum(m.get("duration_ms") or 0 for m in chunk_metas),
            "chunks_ok": chunks_ok,
            "chunks_total": len(chunk_metas),
        })
        for res, meta in zip(chunk_results, chunk_metas):
            if isinstance(res, BaseException) or res.status != "success":
                continue
            parsed = _parse_json_object(res.result or "")
            for row in parsed.get("scores") or []:
                if not isinstance(row, dict):
                    continue
                raw_name = str(row.get("name") or "").strip()
                name = raw_name if raw_name in per_skill else next(
                    (n for n in names if n.lower() == raw_name.lower()), None
                )
                if not name:
                    continue
                try:
                    score = float(row.get("score"))
                except (TypeError, ValueError):
                    continue
                if not 0 <= score <= 10:
                    continue
                per_skill[name]["judges"].append({
                    "judge_role": role.value,
                    "judge_model": meta.get("model"),
                    "score": score,
                    "pros": [str(p) for p in (row.get("pros") or [])][:3],
                    "cons": [str(c) for c in (row.get("cons") or [])][:3],
                })
                judge_score_counts[role.value] = judge_score_counts.get(role.value, 0) + 1

    ranked: list[dict[str, Any]] = []
    for name in names:
        entry = per_skill[name]
        scores = [j["score"] for j in entry["judges"]]
        entry["avg_score"] = round(sum(scores) / len(scores), 2) if scores else None
        entry["judge_count"] = len(scores)
        ranked.append(entry)
    ranked.sort(key=lambda e: e["avg_score"] if e["avg_score"] is not None else -1.0, reverse=True)

    scored_in_rank_order = [e for e in ranked if e["judge_count"] > 0]
    top_names = {e["name"] for e in scored_in_rank_order[: max(1, max_demos)]}
    for entry in ranked:
        entry["demo_required"] = entry["name"] in top_names

    all_judges_failed = all(j.get("status") != "success" for j in judges_meta)
    any_scored = bool(scored_in_rank_order)
    warnings: list[str] = []
    if all_judges_failed:
        warnings.append("all judges failed -- no scores; fall back to consult or ui_skill_router")
    elif not any_scored:
        warnings.append("judges returned no parseable/valid scores; fall back to consult or ui_skill_router")
    else:
        for m in judges_meta:
            if m.get("status") == "success" and judge_score_counts.get(m.get("role"), 0) == 0:
                warnings.append(f"judge {m.get('role')} succeeded but returned no usable scores")

    return {
        "status": "degraded" if (all_judges_failed or not any_scored) else "completed",
        "profile": profile,
        "task": task,
        "candidate_skills": names,
        "auto_discovered_candidates": auto_discovered,
        "auto_discovery_method": triage_status,
        "judges": judges_meta,
        "ranking": ranked,
        "demo_required": [e["name"] for e in ranked if e["demo_required"]],
        "rule": (
            "Build exactly ONE demo per skill in demo_required, then ask the user to pick before "
            "full build. A high score here is still only a candidate until the user has seen its "
            "actual rendered demo."
        ),
        "warnings": warnings,
    }


def _feature_signal(task: str, files: list[str]) -> bool:
    if _has_any(task, SMALL_CHANGE_WORDS):
        return False
    feature_files = [f for f in files if _ext(f) in FEATURE_EXTS]
    return bool(
        _has_any(task, SPECKIT_TASK_WORDS)
        or len(feature_files) >= 3
        or any(_basename(f) in {"spec.md", "plan.md", "tasks.md", "constitution.md"} for f in files)
    )


def _slug(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return text[:60] or "feature"


def _safe_rel_path(root: Path, rel: str) -> Path | None:
    rel = str(rel or "").strip().replace("\\", "/").strip("/")
    if not rel or "\x00" in rel:
        return None
    try:
        path = (root / rel).resolve()
        path.relative_to(root)
    except (OSError, ValueError):
        return None
    return path


def _read_file_excerpt(root: Path, rel: str, limit: int = 20_000) -> str:
    path = _safe_rel_path(root, rel)
    if not path or not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _profile_blocks_mutation(root: Path) -> tuple[bool, str]:
    profile, rank, llm_enabled = _profile(root)
    if rank <= 0:
        return True, f"profile {profile} is read-only; mutation actions are blocked"
    return False, f"profile {profile}, llm_enabled={llm_enabled}"


def _write_text_if_changed(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    old = ""
    try:
        old = path.read_text(encoding="utf-8")
    except OSError:
        pass
    if old == text:
        return "unchanged"
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return "created" if not old else "updated"


def _detect_package_json(root: Path) -> dict[str, Any]:
    text = _read_file_excerpt(root, "package.json", limit=80_000)
    if not text:
        return {}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return {"parse_error": True}
    deps = {}
    for key in ("dependencies", "devDependencies"):
        value = payload.get(key)
        if isinstance(value, dict):
            deps.update(value)
    return {
        "name": payload.get("name"),
        "scripts": sorted((payload.get("scripts") or {}).keys()) if isinstance(payload.get("scripts"), dict) else [],
        "dependencies": sorted(deps.keys())[:120],
    }


def _hallmark_preflight(root: Path, files: list[str], task: str | None) -> dict[str, Any]:
    package = _detect_package_json(root)
    dep_names = set(package.get("dependencies") or [])
    framework = "unknown"
    for name, label in (
        ("next", "nextjs"),
        ("astro", "astro"),
        ("@remix-run/react", "remix"),
        ("vue", "vue"),
        ("svelte", "svelte"),
        ("react", "react"),
    ):
        if name in dep_names:
            framework = label
            break
    motion = sorted(dep_names & {"framer-motion", "motion", "gsap", "lenis", "lottie-react", "@react-spring/web"})
    font_signals = []
    if any(dep.startswith("@fontsource/") for dep in dep_names):
        font_signals.append("@fontsource")
    if "geist" in dep_names or "next" in dep_names:
        font_signals.append("next/font-or-geist-check")
    token_files = [
        rel for rel in ("design.md", "DESIGN.md", "tokens.json", "tailwind.config.js", "tailwind.config.ts", "src/styles/global.css", "app/globals.css")
        if _path_exists(root, rel)
    ]
    scope = "component" if _has_any(task or "", {"button", "input", "modal", "card", "dropdown", "tooltip", "single component"}) else "page"
    if files and len(files) == 1 and _basename(files[0]).lower()[:1].isupper():
        scope = "component"
    return {
        "framework": framework,
        "package_name": package.get("name"),
        "scripts": package.get("scripts", []),
        "font_signals": font_signals,
        "motion_libraries": motion,
        "token_or_design_files": token_files,
        "needs_theme_bootstrap": not token_files,
        "ui_files": [f for f in files if _ext(f) in UI_EXTS],
        "recommended_scope": scope,
        "mockup_first_recommended": not token_files and scope == "page",
        "must_verify_widths": [320, 375, 414, 768],
        "component_states": ["default", "hover", "focus", "active", "disabled", "loading", "error", "success"],
    }


def _cross_skill_demo_plan(preflight: dict[str, Any], installed_skill_route: dict[str, Any]) -> dict[str, Any] | None:
    """When a greenfield page build has >=2 installed candidate design skills, force
    one-demo-per-skill comparison instead of letting a single skill (e.g. one that
    deals its own internal theme variants) fill every demo slot. Structural fix so
    this does not depend on an agent remembering it from a prior session."""
    if not preflight.get("mockup_first_recommended"):
        return None
    candidates: list[str] = []
    primary = installed_skill_route.get("primary")
    if primary and primary.get("name"):
        candidates.append(primary["name"])
    for item in installed_skill_route.get("supporting") or []:
        name = item.get("name")
        if name and name not in candidates:
            candidates.append(name)
    if len(candidates) < 2:
        return None
    return {
        "required": True,
        "candidate_skills": candidates,
        "rule": (
            "Build exactly ONE representative demo per candidate skill listed here, then ask the "
            "user to pick a direction before full build. Do not build multiple internal variants of "
            "a single skill while other candidate skills get none -- that compares one skill against "
            "itself, not against the others. If one candidate skill itself deals several internal "
            "themes/directions, pick that skill's single best-fit direction for this comparison round; "
            "only explore its other internal variants after the user has already chosen that skill."
        ),
    }


def hallmark_bridge(
    *,
    action: str = "status",
    task: str | None = None,
    files: list[str] | None = None,
    allow_mutation: bool = False,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Hallmark-compatible static bridge: status, preflight, audit_plan, write_preflight."""
    workspace = _root(root)
    action = str(action or "status").strip().lower().replace("-", "_")
    norm_files = _norm_files(files)
    route = integration_router(task=task, changed_files=norm_files, root=workspace)
    preflight = _hallmark_preflight(workspace, norm_files, task)
    installed = route["routes"]["hallmark"]["installed"]
    installed_skill_route = route["routes"]["ui_skills"]["installed_skill_route"]
    existing_automation = route["routes"]["ui_skills"]["existing_automation"]
    base = {
        "status": "completed",
        "action": action,
        "installed": installed,
        "profile": route["profile"],
        "triggered": route["routes"]["hallmark"]["triggered"],
        "route_status": route["routes"]["hallmark"]["status"],
        "preflight": preflight,
        "installed_skill_route": installed_skill_route,
        "existing_automation": existing_automation,
        "cross_skill_demo_plan": _cross_skill_demo_plan(preflight, installed_skill_route),
        "invocation_hint": "Use Hallmark skill verbs if installed: default, hallmark audit, hallmark redesign, hallmark study.",
    }
    if action == "status":
        return base
    if action == "preflight":
        return {**base, "hallmark_flow": route["routes"]["hallmark"]["distilled_rules"]}
    if action == "audit_plan":
        audit_plan = [
            "Scan existing design tokens, framework, font stack, and motion libraries before edits.",
            "Check component/page scope and preserve route/content ownership.",
            "Review WCAG, contrast, keyboard flow, form labels, focus-visible, and reduced motion.",
            "Flag AI-slop UI: fake chrome, invented metrics, generic card grids, one-note palettes, nested cards, weak mobile.",
            "After implementation, run a11y_auditor; if app URL exists, run visual_reviewer.",
        ]
        if installed_skill_route.get("status") == "matched":
            primary = installed_skill_route["primary"]
            note = f"Installed skill match: load `{primary['name']}` via the Skill tool for this task (score {primary['score']})."
            if installed_skill_route.get("needs_selection"):
                note += " Close runner-up found too; use judgment, don't assume this is the only fit."
            audit_plan.insert(0, note)
        if any(item.get("name") == "impeccable" for item in existing_automation):
            audit_plan.insert(0, "Impeccable hook is installed for this repo (post-edit/Stop review) — don't run a duplicate manual review pass for what it already covers.")
        if preflight["mockup_first_recommended"]:
            audit_plan.insert(
                1,
                "New full-page build with no design system yet: generate 2-3 distinct mockup/visual-direction "
                "options first (use an installed image-generation or design-taste skill if one is available, "
                "otherwise describe the directions in text), let the user pick one, then implement that direction.",
            )
        if preflight["needs_theme_bootstrap"]:
            audit_plan.insert(
                1,
                "No design tokens found: pick one palette (3-6 colors) + font pairing and state it once before "
                "coding; reuse everywhere instead of ad hoc per-component colors (theme-factory-inspired).",
            )
        return {
            **base,
            "audit_plan": audit_plan,
            "handoff_tools": ["a11y_auditor", "visual_reviewer"],
        }
    if action == "write_preflight":
        if not allow_mutation:
            return {**base, "status": "blocked", "reason": "allow_mutation=true is required"}
        blocked, reason = _profile_blocks_mutation(workspace)
        if blocked:
            return {**base, "status": "blocked", "reason": reason}
        path = workspace / ".hallmark" / "preflight.json"
        payload = {**preflight, "task": task or "", "updated_at": int(time.time()), "source": "agent-harness hallmark_bridge"}
        write_status = _write_text_if_changed(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return {**base, "status": write_status, "path": str(path)}
    return {"error": "invalid_argument", "detail": "action must be status, preflight, audit_plan, or write_preflight"}


def _speckit_files(root: Path) -> list[str]:
    patterns = [
        "specs/**/*.md",
        ".specify/**/*.md",
        ".speckit/**/*.md",
        ".agents/skills/speckit-*/SKILL.md",
        ".claude/commands/speckit*.md",
        ".gemini/commands/speckit*.md",
    ]
    out: list[str] = []
    for pattern in patterns:
        for path in root.glob(pattern):
            try:
                out.append(str(path.relative_to(root)).replace("\\", "/"))
            except ValueError:
                continue
    return sorted(dict.fromkeys(out))[:80]


def _speckit_template(feature: str, task: str | None) -> dict[str, str]:
    title = re.sub(r"\s+", " ", (feature or task or "feature").strip())[:100] or "feature"
    slug = _slug(title)
    spec = f"""# Feature Specification: {title}

## User Story
{task or "Describe the user-visible behavior and outcome."}

## Requirements
- [ ] Define primary user flow and success state.
- [ ] Define inputs, outputs, permissions, and error states.
- [ ] Define non-goals and out-of-scope behavior.

## Acceptance Criteria
- [ ] Main flow works end to end.
- [ ] Edge cases and failure states are handled.
- [ ] Tests or verification steps cover the behavior.
"""
    plan = f"""# Implementation Plan: {title}

## Technical Approach
- [ ] Identify touched modules and existing patterns.
- [ ] Keep changes scoped to the feature contract.
- [ ] Add migrations/API/schema changes only when required.

## Verification
- [ ] Run focused tests.
- [ ] Run Agent Harness auto_trigger after edits.
"""
    tasks = f"""# Tasks: {title}

- [ ] Read existing implementation and constraints.
- [ ] Update spec/plan if discovery changes the contract.
- [ ] Implement the smallest coherent slice.
- [ ] Add or update focused tests/checks.
- [ ] Run final harness checks and summarize.
"""
    return {f"specs/{slug}/spec.md": spec, f"specs/{slug}/plan.md": plan, f"specs/{slug}/tasks.md": tasks}


def speckit_bridge(
    *,
    action: str = "status",
    task: str | None = None,
    feature: str | None = None,
    integration: str = "codex",
    allow_mutation: bool = False,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Spec Kit bridge: status/snapshot plus guarded init/scaffold actions."""
    workspace = _root(root)
    action = str(action or "status").strip().lower().replace("-", "_")
    integration = str(integration or "codex").strip().lower()
    state = _speckit_project_state(workspace)
    route = integration_router(task=task or feature, changed_files=[], root=workspace)
    files = _speckit_files(workspace)
    base = {
        "status": "completed",
        "action": action,
        "profile": route["profile"],
        "route_status": route["routes"]["speckit"]["status"],
        "cli_available": state["cli"],
        "project_initialized": state["project_initialized"],
        "files": files,
        "supported_integrations": ["claude", "codex", "gemini", "agy"],
    }
    if action == "status":
        return base
    if action == "snapshot":
        excerpts = {rel: _read_file_excerpt(workspace, rel, limit=8_000) for rel in files[:12]}
        return {**base, "excerpts": excerpts}
    if action == "init":
        if not allow_mutation:
            return {**base, "status": "blocked", "reason": "allow_mutation=true is required"}
        blocked, reason = _profile_blocks_mutation(workspace)
        if blocked:
            return {**base, "status": "blocked", "reason": reason}
        if integration not in {"claude", "codex", "gemini", "agy"}:
            return {**base, "status": "blocked", "reason": "integration must be claude, codex, gemini, or agy"}
        if not shutil.which("specify"):
            return {**base, "status": "blocked", "reason": "specify CLI not found", "install_hint": "uv tool install specify-cli"}
        cmd = ["specify", "init", "--here", "--integration", integration]
        try:
            proc = subprocess.run(cmd, cwd=str(workspace), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {**base, "status": "error", "error": type(exc).__name__, "detail": str(exc)}
        return {
            **base,
            "status": "completed" if proc.returncode == 0 else "failed",
            "command": cmd,
            "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
            "post_files": _speckit_files(workspace),
        }
    if action == "scaffold":
        if not allow_mutation:
            return {**base, "status": "blocked", "reason": "allow_mutation=true is required"}
        blocked, reason = _profile_blocks_mutation(workspace)
        if blocked:
            return {**base, "status": "blocked", "reason": reason}
        created: dict[str, str] = {}
        for rel, text in _speckit_template(feature or task or "feature", task).items():
            path = _safe_rel_path(workspace, rel)
            if not path:
                continue
            created[rel] = _write_text_if_changed(path, text)
        return {**base, "status": "completed", "written": created, "post_files": _speckit_files(workspace)}
    return {"error": "invalid_argument", "detail": "action must be status, snapshot, init, or scaffold"}


def integration_router(
    *,
    task: str | None = None,
    changed_files: list[str] | None = None,
    diff: str | None = None,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Return static routing guidance for distilled Hallmark and Spec Kit flows."""
    workspace = _root(root)
    files = _norm_files(changed_files)
    text = "\n".join([task or "", diff or "", "\n".join(files)])
    profile, rank, llm_enabled = _profile(workspace)
    frontend = _frontend_signal(text, files)
    feature = _feature_signal(text, files)
    ui_route = _ui_skill_route(text, files, workspace)
    speckit = _speckit_project_state(workspace)
    hallmark_installed = _skill_exists(workspace, "hallmark")
    blocked = rank <= 0 or not llm_enabled

    hallmark_status = "not_triggered"
    if frontend:
        hallmark_status = "blocked_by_profile" if blocked else "route_to_agent"
    speckit_status = "not_triggered"
    if feature:
        speckit_status = "blocked_by_profile" if blocked else "route_to_spec_first"
        if not speckit["project_initialized"]:
            speckit_status = "needs_project_init" if not blocked else "blocked_by_profile"

    return {
        "status": "completed",
        "profile": profile,
        "llm_enabled": llm_enabled,
        "files": files,
        "routes": {
            "hallmark": {
                "status": hallmark_status,
                "triggered": frontend,
                "installed": hallmark_installed,
                "caller": "active coding agent or goal_runner agent prompt",
                "distilled_rules": [
                    "Run a design pre-flight before UI edits: framework, tokens, font stack, motion, spacing.",
                    "If no design tokens exist, pick one palette (3-6 colors) and font pairing before coding; do not invent per-component colors.",
                    "New full-page build with no tokens yet: generate 2-3 mockup/visual-direction options first and let the user pick before implementing.",
                    "Route component-sized tasks separately from full-page tasks.",
                    "Preserve existing routes/content ownership; redesign only the visual/interaction layer unless user approves deletions.",
                    "No invented metrics, fake UI chrome, negative letter spacing, or unverified mobile layouts.",
                    "For components, cover default, hover, focus, active, disabled, loading, error, and success states.",
                ],
            },
            "speckit": {
                "status": speckit_status,
                "triggered": feature,
                "cli_available": speckit["cli"],
                "project_initialized": speckit["project_initialized"],
                "installed_artifacts": speckit["installed_artifacts"],
                "caller": "goal_runner for direct automation; active coding agent for client-side automation",
                "recommended_slug": _slug(task or "feature"),
                "distilled_flow": [
                    "For new features/projects, create or update a lightweight specification before coding.",
                    "Then derive technical plan and task checklist; implementation follows tasks, not a loose prompt.",
                    "If Spec Kit is installed, prefer its specify/plan/tasks/implement commands or skills.",
                    "If Spec Kit is not initialized, do not mutate the repo under profile off; initialize only under an allowed profile/user-selected setup.",
                    "Harness remains responsible for profile gating, checks, lessons, FinOps, and final review.",
                ],
            },
            "ui_skills": {
                "status": "route_to_static_checks" if ui_route["triggered"] else "not_triggered",
                "triggered": ui_route["triggered"],
                "selected": ui_route["selected"],
                "max_selected": ui_route["max_selected"],
                "installed_skill_route": ui_route["installed_skill_route"],
                "existing_automation": ui_route["existing_automation"],
                "caller": "active coding agent before UI edits; auto_trigger for post-code a11y/static checks",
                "distilled_rules": [
                    "Select at most four UI skills for a task.",
                    "Prefer baseline/accessibility/motion/metadata checks before broad visual review.",
                    "Use motion-craft for interaction/easing taste; it is separate from motion-performance's jank/perf checks.",
                    "Post-code audits do not replace preflight design routing.",
                    "Score need 0-6 before looping visual_reviewer; cap at 3 passes without explicit user approval.",
                ],
            },
        },
    }


def agent_guidance_for_task(task: str | None, changed_files: list[str] | None = None, root: str | os.PathLike[str] | None = None) -> str:
    """Return a compact prompt block for goal_runner external agents."""
    route = integration_router(task=task, changed_files=changed_files, root=root)
    try:
        from .workflow import workflow_router
        workflow = workflow_router(task=task, changed_files=changed_files)
    except Exception:
        workflow = {"routes": []}
    workflow_names = [item.get("name") for item in workflow.get("routes", []) if isinstance(item, dict)]
    blocks: list[str] = []
    if "ba_discovery" in workflow_names:
        blocks.append(
            "BA discovery flow:\n"
            "- Before implementation, clarify business goal, actor/stakeholder, primary journey, success metric, acceptance criteria, and open questions.\n"
            "- Split must-have vs nice-to-have and mark out-of-scope explicitly.\n"
            "- Feed the clarified requirements into spec/planning instead of coding from a loose prompt."
        )
    if "market_research_advisor" in workflow_names:
        blocks.append(
            "Market research advisor flow:\n"
            "- Before coding feature/UI/UX work, research 3-5 comparable products, official docs, pattern galleries, or UX case studies.\n"
            "- Summarize what each source optimizes for, patterns worth borrowing, trade-offs, and anti-patterns.\n"
            "- Do not copy branding, proprietary UI, screenshots, or exact composition; translate findings into acceptance criteria and implementation guidance.\n"
            "- If runtime profile blocks LLM/web research, say so and use the static checklist as fallback."
        )
    if "ui_ux_advisor" in workflow_names:
        blocks.append(
            "UI/UX advisor flow:\n"
            "- Anchor the interface to user job, audience, success metric, and priority trade-off.\n"
            "- Check primary flow, decision points, empty/loading/error states, mobile constraints, hierarchy, microcopy, and feedback.\n"
            "- Apply findings before implementation, then verify with a11y/visual review when available."
        )
    hallmark = route["routes"]["hallmark"]
    if hallmark["triggered"]:
        blocks.append(
            "Hallmark-distilled UI flow:\n"
            "- Call hallmark_bridge(action='preflight') when available to get cached/static design signals.\n"
            "- Before UI edits, scan existing design signals and preserve tokens/fonts/routes.\n"
            "- If no tokens exist yet, pick one palette (3-6 colors) + font pairing and state it once; reuse everywhere (theme-factory-inspired).\n"
            "- New full-page build with no tokens: generate 2-3 mockup/visual-direction options first, let the user pick, then implement that one.\n"
            "- Choose component scope vs page scope; component work must include all 8 interaction states.\n"
            "- Avoid invented metrics, fake chrome, generic hero rhythm, and unverified mobile layouts.\n"
            "- If the Hallmark skill is installed, use it; otherwise apply these distilled gates directly."
        )
    ui_skills = route["routes"].get("ui_skills", {})
    if ui_skills.get("triggered"):
        selected = ", ".join(item.get("slug", "") for item in ui_skills.get("selected", []) if item.get("slug"))
        blocks.append(
            "UI Skills-distilled routing:\n"
            f"- Use at most these compact UI checklists for this task: {selected or 'baseline-ui'}.\n"
            "- Baseline covers spacing/hierarchy/typography; accessibility covers names/keyboard/focus/forms.\n"
            "- Motion covers transform/opacity, no layout thrash, no scroll-event animation; metadata covers title/canonical/OG/robots.\n"
            "- Motion-craft covers easing/duration/press-feedback taste: ease-out in/out, never ease-in, <300ms (modals/drawers up to 500ms), scale from 0.95, :active scale(0.97).\n"
            "- Run a11y_auditor after UI code; score need 0-6 before looping visual_reviewer, cap at 3 passes without explicit user approval."
        )
        installed_route = ui_skills.get("installed_skill_route") or {}
        if installed_route.get("status") == "matched" and installed_route.get("primary"):
            primary = installed_route["primary"]
            hedge = " (close runner-up exists; use judgment)" if installed_route.get("needs_selection") else ""
            blocks.append(
                "Installed-skill match (locally discovered, not hardcoded):\n"
                f"- Load the `{primary['name']}` Skill-tool skill for this task before coding{hedge}.\n"
                "- This is a best-effort keyword match against installed SKILL.md descriptions; verify it still fits before using it."
            )
        for automation in ui_skills.get("existing_automation") or []:
            if automation.get("name") == "impeccable":
                blocks.append(
                    "Existing automation detected:\n"
                    "- An Impeccable post-edit/Stop hook is installed in this repo (installed_only, not confirmed firing).\n"
                    "- Do not run a duplicate manual design review pass for what that hook already covers."
                )
    speckit = route["routes"]["speckit"]
    if speckit["triggered"]:
        if speckit["project_initialized"]:
            spec_line = "Use existing Spec Kit artifacts/commands if present before implementation."
        else:
            spec_line = "Spec Kit is not initialized here; create a minimal local spec/plan/tasks note before coding unless blocked by profile."
        blocks.append(
            "Spec Kit-distilled feature flow:\n"
            "- Call speckit_bridge(action='status' or 'snapshot') when available before feature planning.\n"
            f"- {spec_line}\n"
            "- Write/update specification, then plan, then tasks; implement against those tasks.\n"
            "- Keep Harness as the review/check/profile/lesson layer after code changes."
        )
    if not blocks:
        return ""
    return "Distilled optional integration guidance:\n\n" + "\n\n".join(blocks)

"""
Static workflow routers distilled from mattpocock/skills.

These helpers do not call LLMs and do not mutate files. They give the active
agent a cheap way to choose the right workflow before spending model budget.
"""
from __future__ import annotations

import re
from typing import Any


DEBUG_WORDS = {
    "bug", "debug", "diagnose", "crash", "exception", "traceback", "stack trace",
    "fail", "failing", "failed", "timeout", "slow", "regression", "500", "lỗi",
}
FEATURE_WORDS = {
    "feature", "build", "implement", "new module", "new api", "schema", "auth",
    "workflow", "dashboard", "payment", "upload", "realtime", "project", "múc",
    "system", "management", "catalog", "catalogue", "registry", "inventory",
    "tính năng", "chức năng", "nghiệp vụ", "luồng", "màn hình", "module mới",
    "hệ thống", "he thong", "quản lý", "quan ly", "danh mục", "danh muc",
}
CREATE_WORDS = {
    "build", "implement", "create", "develop", "scaffold", "new", "add",
    "want", "need", "múc", "làm", "xây", "xây dựng", "thêm", "dev", "phát triển", "tạo",
    "mới", "thiết kế", "thiet ke",
    "muốn", "cần",
}
BA_WORDS = {
    "business analyst", "requirement", "requirements", "stakeholder", "persona",
    "actor", "user story", "use case", "acceptance criteria", "business process",
    "business rule", "workflow mới", "feature mới", "project mới", "sản phẩm",
    "ba", "nghiệp vụ", "phân tích nghiệp vụ", "yêu cầu", "làm rõ yêu cầu",
    "yêu cầu người dùng", "tiêu chí nghiệm thu", "nghiệm thu", "luồng nghiệp vụ", "quy trình",
}
AMBIGUITY_WORDS = {"unclear", "ambiguous", "mơ hồ", "chưa rõ", "làm rõ", "scope", "phạm vi", "plan", "kế hoạch"}
REVIEW_WORDS = {"review", "audit", "check", "kiểm", "đánh giá"}
DOC_WORDS = {"doc", "docs", "documentation", "readme", "agents.md", "policy", "chú thích", "tài liệu"}
MAINTENANCE_WORDS = {"fix", "update", "cleanup", "refactor", "test", "sửa", "cập nhật", "dọn"}
ARCH_WORDS = {"architecture", "refactor", "module", "interface", "seam", "adapter", "dependency", "coupling"}
DOMAIN_WORDS = {"domain", "glossary", "adr", "context.md", "term", "terminology", "business rule"}
TDD_WORDS = {"tdd", "test-first", "red-green", "regression test", "seam test"}
UX_WORDS = {
    "ui", "ux", "frontend", "front-end", "design", "redesign", "layout", "screen",
    "component", "landing", "homepage", "dashboard", "modal", "form", "usability",
    "user flow", "interaction", "microcopy", "visual", "responsive",
}
RESEARCH_WORDS = {
    "research", "market", "competitor", "benchmark", "best practice", "pattern",
    "người ta làm", "thị trường", "đối thủ", "tham khảo", "soi", "học cách",
}
UI_ITERATION_WORDS = {"redesign", "fix", "update", "polish", "cleanup", "layout", "ui", "ux", "visual", "responsive", "sửa", "cập nhật"}
NEW_FEATURE_WORDS = {
    "new", "build", "implement", "create", "develop", "scaffold", "project", "new app", "new module", "new api",
    "múc", "xây", "xây dựng", "mới", "thiết kế", "thiet ke",
}
BA_DONE_WORDS = {"ba discovery is complete", "requirements finalized", "prd approved", "requirements approved", "move to design", "move to build", "ba xong", "đã chốt requirement"}
EXISTING_RESEARCH_WORDS = {"already-approved", "already approved", "existing research", "approved market research", "from the doc", "based on research", "research đã có", "đã research"}
UI_EXTS = {".html", ".css", ".scss", ".sass", ".less", ".jsx", ".tsx", ".vue", ".svelte", ".astro"}
CODE_EXTS = UI_EXTS | {".py", ".js", ".ts", ".go", ".rs", ".java", ".kt", ".cs", ".php", ".rb", ".sql"}
DOC_EXTS = {".md", ".mdx", ".rst", ".txt"}

AMBIGUOUS_ACRONYMS: dict[str, list[str]] = {
    "ems": [
        "Employee Management System / HR operations",
        "Energy Management System / facility energy monitoring",
        "Event Management System / event operations",
        "Equipment Maintenance System / asset maintenance",
        "Education Management System / school training operations",
        "Emergency Medical Services / dispatch and inventory",
    ],
    "crm": ["Customer relationship management", "Citizen request management", "Clinical records management"],
    "cms": ["Content management system", "Case management system", "Compliance management system"],
}

CATALOG_WORDS = {"catalog", "catalogue", "danh mục", "danh sach", "danh sách", "master data", "registry", "inventory", "kho"}
COMPANY_CONTEXT_WORDS = {
    "b2b", "b2c", "saas", "enterprise", "startup", "agency", "factory", "manufacturing",
    "school", "hospital", "logistics", "retail", "finance", "fintech", "internal tool",
    "công ty", "cong ty", "nhà máy", "nha may", "trường", "truong", "bệnh viện", "benh vien",
}
ROLE_WORDS = {
    "admin", "manager", "operator", "staff", "employee", "customer", "student", "teacher",
    "technician", "accountant", "hr", "nhân viên", "nhan vien", "quản lý", "quan ly", "kế toán", "ke toan",
}


def _detected_ambiguous_terms(text: str) -> dict[str, list[str]]:
    lower = str(text or "").lower()
    found: dict[str, list[str]] = {}
    for term, meanings in AMBIGUOUS_ACRONYMS.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", lower):
            found[term.upper()] = meanings
    return found


def _has_company_context(text: str) -> bool:
    return _has_any(text, COMPANY_CONTEXT_WORDS)


def _has_actor_context(text: str) -> bool:
    return _has_any(text, ROLE_WORDS)


def _catalog_objects(text: str) -> list[str]:
    lower = str(text or "").lower()
    objects: list[str] = []
    if _has_any(lower, CATALOG_WORDS):
        objects.extend(["category taxonomy", "search/filter facets", "item detail fields", "status/lifecycle", "import/export"])
    if "billing" in lower or "invoice" in lower:
        objects.extend(["plan", "usage metric", "invoice", "quota threshold", "workspace/customer account"])
    if "inventory" in lower or "kho" in lower:
        objects.extend(["SKU/item", "location", "stock movement", "supplier", "reorder threshold"])
    return list(dict.fromkeys(objects))[:10]


def _prioritized_questions(task: str, ambiguous: dict[str, list[str]], *, company_type: str | None, target_users: str | None) -> list[str]:
    questions: list[str] = []
    if ambiguous:
        for term, meanings in ambiguous.items():
            questions.append(f"`{term}` trong dự án này nghĩa là gì? Chọn/ghi rõ một trong: {', '.join(meanings)}.")
    if not company_type and not _has_company_context(task):
        questions.append("Công ty/sản phẩm thuộc dạng nào: SaaS B2B, nội bộ doanh nghiệp, nhà máy, trường học, bệnh viện, logistics, retail, hay ngành khác?")
    if not target_users and not _has_actor_context(task):
        questions.append("Ai dùng catalog hằng ngày: admin, operator, nhân viên nghiệp vụ, manager, customer/self-service, hay nhiều role?")
    if _has_any(task, CATALOG_WORDS):
        questions.append("Catalog quản lý đối tượng gì, và object chính có vòng đời/status nào?")
        questions.append("Nguồn dữ liệu catalog đến từ đâu: nhập tay, import CSV/Excel, đồng bộ ERP/HRM/IoT/API, hay migration từ hệ cũ?")
    questions.append("Mục tiêu thành công đo bằng gì: giảm thời gian tìm kiếm, giảm sai dữ liệu, chuẩn hóa quy trình, báo cáo, compliance, hay doanh thu?")
    return questions[:6]


def ba_discovery(
    *,
    task: str | None = None,
    changed_files: list[str] | None = None,
    company_type: str | None = None,
    target_users: str | None = None,
    business_goal: str | None = None,
    known_domain: str | None = None,
) -> dict[str, Any]:
    """Return a concrete static BA brief and clarification gate for feature work."""
    files = _norm_files(changed_files)
    text = "\n".join([task or "", company_type or "", target_users or "", business_goal or "", known_domain or "", "\n".join(files)])
    ambiguous = _detected_ambiguous_terms(text)
    blocking_ambiguous = {} if known_domain else ambiguous
    has_company = bool(company_type) or _has_company_context(text)
    has_users = bool(target_users) or _has_actor_context(text)
    questions = _prioritized_questions(task or "", blocking_ambiguous, company_type=company_type, target_users=target_users)
    must_clarify = bool(blocking_ambiguous) or not has_company or not has_users
    catalog_signal = _has_any(text, CATALOG_WORDS)

    assumptions: list[str] = []
    if not must_clarify:
        assumptions.append(f"Company context: {company_type or 'inferred from task'}")
        assumptions.append(f"Primary users: {target_users or 'inferred from task'}")
    elif catalog_signal:
        assumptions.append("Catalog feature detected, but domain/company/user role is not specific enough to research or design safely.")
    else:
        assumptions.append("Feature request detected, but business context is incomplete.")

    requirements = [
        "Define the object model and required fields before UI/API implementation.",
        "Define role permissions for create/read/update/archive/export/import.",
        "Define list, detail, search, filter, sort, pagination, bulk action, and audit history expectations.",
        "Define empty/loading/error/permission-denied states and CSV/Excel import/export rules where relevant.",
    ]
    if catalog_signal:
        requirements.extend([
            "Define duplicate detection, naming convention, taxonomy/category hierarchy, and inactive/archive behavior.",
            "Define source of truth and sync conflict rules if catalog data comes from another system.",
        ])

    if catalog_signal:
        acceptance = [
            "Given a permitted user, when they create or edit a catalog item, then required fields and duplicate rules are enforced.",
            "Given a large catalog, when a user searches/filters/sorts, then results remain understandable and performant.",
            "Given a user without permission, when they access restricted catalog actions, then actions are hidden or blocked with clear feedback.",
            "Given import/export is in scope, when CSV/Excel contains invalid rows, then the system reports row-level errors without corrupting valid data.",
        ]
        out_of_scope = [
            "multi-tenant billing/charging impact",
            "external marketplace/public catalog",
            "offline/mobile scanner workflows",
            "ERP/HRM/IoT two-way sync",
        ]
        risks = [
            "Wrong EMS interpretation leads to wrong data model and irrelevant market research.",
            "Catalogs often fail from unclear source-of-truth, duplicate handling, permissions, and import/export error states.",
            "UI can look complete while missing operational states: inactive items, audit trail, bulk edits, and failed sync rows.",
        ]
    else:
        acceptance = [
            "Given the primary user role, when they start the main flow, then the first useful action and success state are obvious.",
            "Given loading, empty, error, permission-denied, and partial-data states, when they occur, then the UI/API handles them without dead ends.",
            "Given role or permission differences, when a user accesses restricted actions, then those actions are hidden or blocked with clear feedback.",
            "Given the agreed success metric, when the feature is used, then the implementation exposes enough behavior or telemetry to verify it.",
        ]
        out_of_scope = [
            "billing/pricing impact",
            "mobile/offline behavior",
            "third-party integrations",
            "admin/reporting features not named in the prompt",
        ]
        risks = [
            "Ambiguous business context can produce a visually complete feature that solves the wrong user job.",
            "Missing state coverage can make the implementation fail in empty, error, permission, or partial-data cases.",
            "Unclear success metrics can make research and acceptance criteria too generic to guide implementation.",
        ]

    research_handoff = {
        "tool": "market_research_advisor",
        "should_run_now": not must_clarify,
        "blocked_until_questions_answered": must_clarify,
        "reason": (
            "Research needs industry/company/user context; otherwise the agent may benchmark the wrong domain or catalog market."
            if catalog_signal
            else "Research needs industry/company/user context; otherwise the agent may benchmark the wrong product category or UX pattern."
        ),
        "args": {
            "task": task or "",
            "company_type": company_type or "",
            "target_users": target_users or "",
            "known_domain": known_domain or "",
        },
    }

    return {
        "status": "needs_clarification" if must_clarify else "completed",
        "recommended_next_action": "ask_user" if must_clarify else "run_market_research_then_spec",
        "task": task or "",
        "files": files,
        "ambiguous_terms": ambiguous,
        "assumptions": assumptions,
        "blocking_questions": questions if must_clarify else [],
        "ba_brief": {
            "business_goal": business_goal or "not provided",
            "company_type": company_type or ("inferred from prompt" if has_company else "missing"),
            "target_users": target_users or ("inferred from prompt" if has_users else "missing"),
            "core_objects": _catalog_objects(text),
            "must_have_requirements": requirements,
            "acceptance_criteria": acceptance,
            "out_of_scope_to_confirm": out_of_scope,
            "risks": risks,
        },
        "research_handoff": research_handoff,
        "handoff_to_agent": [
            "Do not implement until blocking_questions are answered when status=needs_clarification.",
            "After clarification, run market_research_advisor and fold its patterns into spec_first.",
            "Then implement a thin vertical slice: object model + list/search + create/edit + permissions + one import/export path if in scope.",
        ],
    }


def market_research_advisor(
    *,
    task: str | None = None,
    company_type: str | None = None,
    target_users: str | None = None,
    known_domain: str | None = None,
    changed_files: list[str] | None = None,
) -> dict[str, Any]:
    """Return a static market-research plan and gate; it does not browse by itself."""
    files = _norm_files(changed_files)
    text = "\n".join([task or "", company_type or "", target_users or "", known_domain or "", "\n".join(files)])
    ambiguous = _detected_ambiguous_terms(text)
    blocking_ambiguous = {} if known_domain else ambiguous
    missing_context = bool(blocking_ambiguous) or not (company_type or known_domain or _has_company_context(text)) or not (target_users or _has_actor_context(text))
    if missing_context:
        return {
            "status": "needs_clarification",
            "recommended_next_action": "ask_user_before_research",
            "reason": "Market research would be low-signal without domain/company/user context.",
            "ambiguous_terms": ambiguous,
            "questions_before_research": _prioritized_questions(task or "", blocking_ambiguous, company_type=company_type, target_users=target_users)[:4],
            "do_not_do": [
                "Do not benchmark generic catalog apps if the domain/acronym is unknown.",
                "Do not copy UI from unrelated industries.",
                "Do not invent market facts without sources.",
            ],
        }

    subject = known_domain or company_type or "the specified product domain"
    target = target_users or "primary operators/admins"
    base = f"{subject} catalog management for {target}"
    return {
        "status": "completed",
        "recommended_next_action": "research_then_write_brief",
        "research_queries": [
            f"{base} product patterns",
            f"{base} SaaS admin UI examples",
            f"{base} import export duplicate management best practices",
            f"{base} permissions audit trail workflow",
            f"{base} empty loading error states UX",
        ],
        "sources_to_prioritize": [
            "official docs of comparable products",
            "public product screenshots/docs from established SaaS/admin tools",
            "pattern libraries for enterprise data tables and catalog management",
            "case studies only when they describe workflow and constraints, not just visuals",
        ],
        "brief_template": {
            "market_patterns_to_borrow": [
                "faceted search/filter chips with saved views",
                "bulk import/export with row-level validation",
                "archive/inactive state instead of destructive delete",
                "role-aware actions and audit history",
            ],
            "anti_patterns_to_avoid": [
                "single flat table with no taxonomy or ownership",
                "CSV import that fails the whole file without row diagnostics",
                "unclear duplicate merge rules",
                "beautiful dashboard that hides operational errors",
            ],
            "acceptance_criteria_updates": [
                "Research-backed list/detail/import/export states are reflected in spec.",
                "At least one comparable pattern is mapped to each critical workflow.",
                "Trade-offs are recorded before implementation starts.",
            ],
        },
        "handoff_to_agent": "Use these queries with web/official docs if profile allows research, then write a short sourced brief before spec/code.",
        "research_execution_hint": (
            "Do not write the brief from memory or assumptions. If a live web-search/fetch tool or a desktop/browser "
            "automation tool is connected this session, use it to actually open or screenshot comparable products "
            "and cite what was observed; otherwise say research could not be executed and ask before guessing."
        ),
    }


def _norm_files(files: list[str] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in files or []:
        if not isinstance(item, str):
            continue
        rel = item.strip().replace("\\", "/")
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _ext(path: str) -> str:
    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return "." + name.rsplit(".", 1)[-1] if "." in name else ""


def _has_any(text: str, words: set[str]) -> bool:
    lower = str(text or "").lower()
    for word in words:
        needle = str(word or "").strip().lower()
        if not needle:
            continue
        asciiish = bool(re.fullmatch(r"[a-z0-9_][a-z0-9_ -]*[a-z0-9_]", needle) or re.fullmatch(r"[a-z0-9_]", needle))
        if asciiish:
            pattern = r"(?<![a-z0-9])" + re.escape(needle).replace(r"\ ", r"[\s_-]+") + r"(?![a-z0-9])"
            if re.search(pattern, lower):
                return True
        elif needle in lower:
            return True
    return False


def _is_doc_file(path: str) -> bool:
    lower = str(path or "").replace("\\", "/").lower()
    return _ext(lower) in DOC_EXTS or lower.endswith(("readme.md", "agents.md", "claude.md", "gemini.md")) or "/docs/" in lower


def _is_test_file(path: str) -> bool:
    lower = str(path or "").replace("\\", "/").lower()
    name = lower.rsplit("/", 1)[-1]
    return (
        "/test/" in lower
        or "/tests/" in lower
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".test.js", ".spec.js"))
    )


def _requests_doc_only(text: str) -> bool:
    return bool(re.search(r"(?i)\b(update|add|write|fix|cập nhật|sửa|thêm)\s+(docs?|documentation|readme|agents\.md|policy|tài liệu)\b", text or ""))


def _requests_tests_only(text: str) -> bool:
    return bool(re.search(r"(?i)\b(add|write|update|fix|cập nhật|sửa|thêm)\s+[^.;:\n]{0,60}\btests?\b|\btests?\s+for\b", text or ""))


def _looks_big(files: list[str], diff: str | None, task: str | None) -> bool:
    code_files = [f for f in files if _ext(f) in CODE_EXTS]
    return len(code_files) >= 3 or len(str(diff or "")) > 12_000 or _has_any(task or "", {
        "large", "big", "nhiều file", "full", "toàn bộ", "lớn", "phức tạp", "nhiều bước", "đầy đủ",
    })


def workflow_router(
    *,
    task: str | None = None,
    changed_files: list[str] | None = None,
    diff: str | None = None,
) -> dict[str, Any]:
    """Return static workflow guidance for feature/debug/review/domain/TDD work."""
    files = _norm_files(changed_files)
    text = "\n".join([task or "", diff or "", "\n".join(files)])
    ui_files = [f for f in files if _ext(f) in UI_EXTS]
    ux_signal = bool(ui_files) or _has_any(text, UX_WORDS)
    big = _looks_big(files, diff, task)
    debug_intent = _has_any(text, DEBUG_WORDS)
    review_intent = _has_any(text, REVIEW_WORDS)
    feature_signal = _has_any(text, FEATURE_WORDS)
    create_signal = _has_any(text, CREATE_WORDS)
    ba_done = _has_any(text, BA_DONE_WORDS)
    review_only_candidate = review_intent and not create_signal
    explicit_ba_signal = _has_any(text, BA_WORDS | AMBIGUITY_WORDS) and not ba_done and not review_only_candidate
    doc_only = bool(files) and all(_is_doc_file(f) for f in files)
    test_only = bool(files) and all(_is_test_file(f) for f in files)
    doc_maintenance = (doc_only or _requests_doc_only(text)) and _has_any(text, DOC_WORDS | MAINTENANCE_WORDS) and not explicit_ba_signal
    test_maintenance = ((test_only and _has_any(text, MAINTENANCE_WORDS | TDD_WORDS)) or _requests_tests_only(text)) and not explicit_ba_signal
    explicit_repro_signal = _has_any(text, {"repro:", "reproduce", "failing", "fails", "traceback", "stack trace", "exception"})
    effective_debug_intent = debug_intent and not ((doc_maintenance or test_maintenance) and not explicit_repro_signal)
    review_only = review_only_candidate and not explicit_ba_signal
    ui_iteration = ux_signal and _has_any(text, UI_ITERATION_WORDS) and not _has_any(text, NEW_FEATURE_WORDS) and not explicit_ba_signal
    ba_blocked = effective_debug_intent or review_only or doc_maintenance or test_maintenance or ui_iteration
    planning_signal = ((feature_signal and create_signal) or big) and not ba_blocked
    ba_signal = (explicit_ba_signal or (planning_signal and not ba_done)) and not ba_blocked
    existing_research_context = _has_any(text, EXISTING_RESEARCH_WORDS) and _has_any(text, UI_ITERATION_WORDS)
    explicit_research_request = _has_any(text, RESEARCH_WORDS) and not existing_research_context
    research_signal = (
        (ux_signal and not existing_research_context)
        or planning_signal
        or explicit_ba_signal
        or explicit_research_request
    ) and not (effective_debug_intent or review_only or doc_maintenance or test_maintenance)
    routes: list[dict[str, Any]] = []

    def add(name: str, priority: str, reason: str, steps: list[str], artifacts: list[str] | None = None) -> None:
        routes.append({
            "name": name,
            "priority": priority,
            "reason": reason,
            "steps": steps,
            "artifacts": artifacts or [],
        })

    if effective_debug_intent:
        add(
            "bug_repro_guard",
            "P0",
            "Debug/bug signal detected; avoid hypothesis-first fixing.",
            [
                "Build one red-capable command: focused test, curl script, CLI fixture, or replay harness.",
                "Run it once and capture the exact failing symptom.",
                "Minimize the repro until every remaining input/config/step is load-bearing.",
                "List 3-5 falsifiable hypotheses, then instrument one variable at a time.",
                "Fix, add/keep the regression test at the public seam, rerun the original repro.",
            ],
            ["repro_command", "hypotheses", "regression_test"],
        )

    if ba_signal:
        add(
            "ba_discovery",
            "P0",
            "Feature/product/workflow work needs business analysis before spec and implementation.",
            [
                "Capture the business goal, success metric, stakeholders, actors, and primary user journeys.",
                "Separate must-have requirements from nice-to-have requests and explicitly list out-of-scope items.",
                "Write acceptance criteria as observable Given/When/Then or checklist outcomes.",
                "Name business rules, edge cases, permissions, data ownership, and non-functional constraints.",
                "Mark open questions and assumptions before handing the work to spec_first or implementation.",
            ],
            ["ba_brief", "actors", "journeys", "acceptance_criteria", "open_questions"],
        )

    if planning_signal:
        if research_signal:
            add(
                "market_research_advisor",
                "P0",
                "Feature/UI/UX work should get outside-market and competitor pattern research before coding.",
                [
                    "Research 3-5 comparable products, docs, pattern galleries, or UX case studies that solve the same user job.",
                    "Capture what they optimize for: acquisition, activation, speed, trust, accessibility, retention, admin control, or support cost.",
                    "Extract reusable patterns: IA, primary flow, empty/loading/error states, permission model, onboarding, pricing/upgrade, analytics, and microcopy.",
                    "Record trade-offs and anti-patterns; do not copy branding, screenshots, proprietary content, or exact UI composition.",
                    "Hand the main coding agent a short brief: sources checked, patterns to borrow, risks to avoid, and acceptance criteria to update.",
                ],
                ["market_scan", "competitor_patterns", "ux_research_brief", "borrow_avoid_list"],
            )

    if research_signal and not planning_signal:
        add(
            "market_research_advisor",
            "P0",
            "UI/UX work should get outside-market and competitor pattern research before coding.",
            [
                "Research 3-5 comparable products, docs, pattern galleries, or UX case studies that solve the same user job.",
                "Capture what they optimize for: activation, speed, trust, accessibility, retention, admin control, or support cost.",
                "Extract reusable patterns for flow, state coverage, hierarchy, interaction feedback, visual system, and microcopy.",
                "Record trade-offs and anti-patterns; do not copy branding, screenshots, proprietary content, or exact UI composition.",
                "Hand the main coding agent a short brief: sources checked, patterns to borrow, risks to avoid, and design acceptance criteria.",
            ],
            ["market_scan", "competitor_patterns", "ux_research_brief", "borrow_avoid_list"],
        )

    if planning_signal:
        add(
            "spec_first",
            "P1",
            "Feature or multi-file work should be shaped before implementation.",
            [
                "Write/update a compact spec: problem, user-visible solution, requirements, out-of-scope.",
                "Declare test seams before coding.",
                "If the work is larger than one context window, split into vertical tracer-bullet tickets.",
                "Use expand-contract for wide refactors that cannot land as vertical slices.",
            ],
            ["spec.md", "plan.md", "tasks.md"],
        )

    if review_intent:
        add(
            "code_review_axes",
            "P1",
            "Review request detected.",
            [
                "Separate Standards findings from Spec findings.",
                "Use documented repo standards first; apply smell baseline as judgement-call findings.",
                "Do not merge/rerank the two axes until the user decides trade-offs.",
            ],
            ["standards_report", "spec_report"],
        )

    if big:
        add(
            "wayfinder",
            "P1",
            "Large/foggy work needs decision tickets instead of one huge implementation prompt.",
            [
                "Name the destination in one or two lines.",
                "List open decisions as frontier tickets; keep unclear future areas in fog.",
                "Resolve one decision per session and record the answer once.",
                "Move ruled-out work to out-of-scope so future agents do not rediscover it.",
            ],
            ["decision_map", "frontier", "out_of_scope"],
        )

    if not (review_only or doc_maintenance or test_maintenance) and (
        _has_any(text, DOMAIN_WORDS) or _has_any(text, {"schema", "auth", "billing", "order", "customer"})
    ):
        add(
            "domain_context_guard",
            "P1",
            "Domain terms or hard-to-reverse decisions are involved.",
            [
                "Read CONTEXT.md if present; challenge conflicting terms.",
                "Create/update CONTEXT.md only for stable glossary terms, not implementation notes.",
                "Create ADR only when the decision is hard to reverse, surprising, and has real alternatives.",
                "Cross-check user statements against source code before recording domain truth.",
            ],
            ["CONTEXT.md", "docs/adr/*.md"],
        )

    if _has_any(text, ARCH_WORDS) or (_has_any(text, {"refactor", "clean architecture"}) and len(files) >= 2):
        add(
            "architecture_deepening",
            "P2",
            "Architecture/refactor signal detected.",
            [
                "Use vocabulary: module, interface, seam, adapter, depth, locality, leverage.",
                "Apply the deletion test: if deleting a module only moves complexity to callers, it is shallow.",
                "Do not introduce a seam for one adapter; two real adapters make a real seam.",
                "Prefer testing through the public interface instead of private internals.",
            ],
            ["deepening_candidates", "deletion_test"],
        )

    if _has_any(text, TDD_WORDS) or _has_any(text, {"regression", "test"}):
        add(
            "tdd_seam_guard",
            "P2",
            "Testing signal detected.",
            [
                "Write tests through public seams, not private internals.",
                "Avoid tautological assertions that recompute the implementation.",
                "Use one red-green slice at a time; refactor after the behavior is green.",
            ],
            ["test_seams", "focused_tests"],
        )

    if ux_signal and not doc_maintenance:
        add(
            "ui_ux_advisor",
            "P0",
            "UI/UX work needs a product-and-design advisor before implementation and after visual changes.",
            [
                "Anchor the change to one user job, target audience, success metric, and priority trade-off.",
                "Check the primary flow for first-time-user clarity, decision points, empty/loading/error states, and mobile constraints.",
                "Critique hierarchy, information scent, microcopy, affordance, spacing rhythm, typography, color semantics, and interaction feedback.",
                "Compare against existing product patterns before adding a new component or visual language.",
                "After implementation, pair static critique with a11y_auditor and visual_reviewer when a real URL or screenshot exists.",
            ],
            ["ux_advice", "flow_risks", "visual_craft_notes", "state_coverage"],
        )

    if ui_files:
        add(
            "ui_skill_router",
            "P0",
            "UI files changed; route through compact UI skills before broad visual review.",
            [
                "Select at most four UI checks: baseline, accessibility, motion-performance, motion-craft/easing, metadata, or visual.",
                "Run Hallmark preflight before major UI edits and a11y/visual review after implementation.",
            ],
            ["ui_skill_route"],
        )

    if not routes:
        add(
            "simple_static_work",
            "P0",
            "No heavyweight workflow signal detected.",
            [
                "Keep scope tight.",
                "Use local static checks and focused tests only when they match the change.",
            ],
            [],
        )

    return {
        "status": "completed",
        "task": task or "",
        "files": files,
        "routes": routes,
        "recommended": routes[0]["name"],
        "profile_note": "Static router only; respects harness profile and does not call LLM.",
    }


def bug_repro_guard(
    *,
    task: str | None = None,
    error_log: str | None = None,
    changed_files: list[str] | None = None,
    commands: list[str] | None = None,
    test_output: str | None = None,
    diff: str | None = None,
) -> dict[str, Any]:
    """Check whether a debug task has a red-capable feedback loop."""
    files = _norm_files(changed_files)
    text = "\n".join([task or "", error_log or "", test_output or "", diff or "", "\n".join(files)])
    debug_signal = _has_any(text, DEBUG_WORDS)
    command_text = "\n".join(str(c or "") for c in commands or [])
    repro_patterns = (
        r"(?i)\b(pytest|npm test|pnpm test|yarn test|go test|cargo test|mvn test|gradle test)\b",
        r"(?i)\b(curl|httpie|playwright|puppeteer|vitest|jest|pytest)\b",
        r"(?i)\b(repro|regression|failing test|red-capable)\b",
    )
    has_command = bool(command_text.strip() and any(re.search(p, command_text) for p in repro_patterns))
    has_red_output = bool(re.search(r"(?i)\b(fail|failed|failure|assert|exception|traceback|500|red)\b", test_output or ""))
    if not debug_signal:
        verdict = "not_applicable"
    elif has_command and has_red_output:
        verdict = "ready_to_debug"
    elif has_command:
        verdict = "needs_red_output"
    else:
        verdict = "needs_repro"
    return {
        "status": "completed",
        "verdict": verdict,
        "debug_signal": debug_signal,
        "has_repro_command": has_command,
        "has_red_output": has_red_output,
        "required_before_fix": [
            "Name one command that exercises the user's exact symptom.",
            "Make the command deterministic or raise the reproduction rate for flaky bugs.",
            "Capture output showing the symptom before applying the fix.",
            "Turn the minimized repro into a regression test when a correct public seam exists.",
        ],
        "hypothesis_template": [
            "If <cause A> is true, then <probe/change> will make the symptom disappear or change.",
            "If <cause B> is true, then <specific observation> should appear at <boundary>.",
            "If <cause C> is true, then old config/data/version should pass while current fails.",
        ],
        "debug_log_prefix": "[DEBUG-harness]",
    }

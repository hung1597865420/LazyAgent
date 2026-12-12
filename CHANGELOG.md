# Changelog

All notable project changes should be recorded here before public releases.

## 0.2.0 - 2026-09-28

- Added a Knowledge Fabric: stable `oc://doc/<id>` records, explainable
  context bundles, evaluation receipts, approvals, coverage, decision, and
  skills ledgers.
- Added durable llmwiki manifests, heading-aware Unicode-safe chunking, and
  aggregated content/document/folder search with structured fallbacks.
- Hardened local context, ledger, profile, and manifest I/O against symlink
  and reparse-point path swaps; unsafe state now falls back without crashing.
- Added LazyAgent public branding, launch playbook, issue templates, and pull request template.
- Added dark corporate LazyAgent logo/social preview SVG assets and a 60-second demo script.
- Added public Codex plugin marketplace and one-command local MCP/plugin setup.
- Expanded static-first automation, task provenance, evidence graphs, skill evaluations, and context routing.
- Pinned MCP 1.27.2 to keep the FastMCP server API stable in CI.

## Unreleased

## 0.3.0 - 2026-12-12

- Added `skill_council`: a 3-judge 9Router quorum (reviewer/tester/security, 3 distinct models)
  that scores UI/design-skill candidates for a task with concrete pros/cons and marks the
  top-rated ones `demo_required`. Complements `consult` (single-model, cheaper) when a skill pick
  is worth a real quorum; does not replace the mockup-before-pick rule.
- `skill_council` auto-discovery (when `candidate_skills` is omitted) triages the WHOLE installed
  skill inventory via a cheap/fast model pass, chunked into batches of 20 and run sequentially per
  chunk -- concurrent calls to the same model deployment were observed to return truncated/garbled
  JSON, and a single pass over a 60-80 skill inventory was observed to silently attend to only the
  first ~15-20. Chunks are round-robin interleaved before scoring so one lenient chunk can't crowd
  out the rest. Falls back to a no-LLM keyword shortlist (`shortlist_installed_skills`) only if
  every triage chunk fails.
- The 3 judges now chunk and score EVERY skill that survives triage, the same way, instead of a
  fixed top-20 cut before scoring -- only `max_demos` still caps how many scored skills get
  `demo_required`. Both the triage and judge stages now fail soft per chunk (a raised exception,
  e.g. a timeout, is treated like a failed call) instead of crashing the whole `skill_council` call.
- Added `cross_skill_demo_plan` to `hallmark_bridge`'s preflight/audit_plan output, forbidding one
  skill from filling every demo slot when several candidate skills are in play for the same task.

- Added `motion-craft` (emilkowalski-inspired) to `ui_skill_router` for interaction/easing taste,
  distinct from `fixing-motion-performance`'s jank/perf checks.
- Added `needs_theme_bootstrap` to `hallmark_bridge` preflight/audit_plan (theme-factory-inspired):
  prompts picking one palette+font pairing before coding when no design tokens exist.
- Sequenced `improve-ui` as shape→critique→audit→polish (impeccable-inspired, no vendored CLI) and
  added a need-score/loop-budget gate before recommending `visual_reviewer`.
- Fixed `ui_skill_router` dropping `motion-craft` under multi-signal tasks (e.g. a page route plus
  hover/dropdown/easing wording): reordered it ahead of `fixing-metadata`/`improve-ui` and bumped
  `max_selected` from 3 to 4.
- Added `mockup_first_recommended` to `hallmark_bridge` preflight/audit_plan: for a new full-page
  build with no design tokens yet, recommends generating 2-3 mockup/visual-direction options and
  letting the user pick before full implementation.
- Added `research_execution_hint` to `market_research_advisor`: requires actually using a connected
  web/desktop-automation tool to observe comparable products instead of writing the brief from
  memory or assumption.
- Removed Gemini from default 9Router model routing (Gemini currently unusable for this deployment):
  `manager`/`synthesizer` now default to `ag/claude-sonnet-5-5` (decision/orchestration-fit, not
  cost-driven), `scanner`/`worker` to `cc/claude-haiku-5-5` (genuinely light/mechanical roles),
  `code_b` to `cx/gpt-5.6-sol`. Updated `.env`, `.env.example`, `config.py` defaults,
  `DEFAULT_SPARE_MODELS`/`DEFAULT_EXTRA_DEPLOYMENTS`, and `HARNESS_ASK_CODEBASE_MODEL_CHAIN` to
  match. Verified against the live 9Router model list with `validate_model_aliases` (all
  configured aliases and spares resolve).

## 0.1.0 - 2026-07-20

- Reworked runtime profile policy for Claude, Codex, Gemini/Antigravity and
  other agents from a shared rule source.
- Added public-safe setup defaults with profile `off`.
- Added Hallmark, Spec Kit, UI skill, workflow, and bug reproduction routing.
- Added lesson quality gates, prompt-injection sanitization, and global lesson
  fallback validation.
- Removed router quota/costguard behavior; kept `router_quota_status` as a
  deprecated compatibility shim.
- Added public documentation: security policy, contributing guide, code of
  conduct, and changelog.
- Added MIT license and GitHub release metadata for public launch.

## Release Process

1. Run `python smoke_test.py`.
2. Confirm `harness.features.json` is not staged with a local high-cost profile.
3. Confirm staged diff contains no secrets.
4. Tag the commit, then create a GitHub release from the changelog summary.

## File map
- README.md — Deep technical guide for install, architecture, automation, memory, multi-agent setup, and tools.
- mcp_server.py — MCP server registry and tool dispatch for all exposed harness tools.
- agents.py — 12-agent 9Router model orchestration, retries, timeouts, FinOps logging.
- config.py — Environment variables, model defaults, 9Router clients, workspace root.
- runtime_flags.py — Repo/project runtime feature flag reader for background automation toggles.
- harness.features.json — Local control file for Auto-Pilot, Auto-Watch, and optional LLM enrichment.
- harness.install.json — Static setup manifest for dry-run install profiles and agent target checks.
- harness-toggle.bat — Windows profile switcher for harness.features.json and Auto-Watch processes.
- tools/ — Modular tool implementations for review, security, testing, devops, wiki, analysis, quality.
- tools/goal.py — Prompt-only goal autopilot state machine and alignment check.
- tools/integrations.py — Static Hallmark/Spec Kit/UI Skills router plus guarded `hallmark_bridge` (now also returns `cross_skill_demo_plan`, forbidding one skill from filling every demo slot), `speckit_bridge`, `ui_skill_router` tools, the `rewrite_task_for_routing` LLM query-rewrite tool, and `skill_council` (3-judge 9Router quorum; auto-discovery triages the WHOLE installed-skill inventory via a chunked LLM pass, then all 3 judges score EVERY triage survivor, chunked the same way -- no fixed top-N cutoff before scoring; only `max_demos` caps how many scored skills get `demo_required`).
- tools/skill_discovery.py — Scans installed Claude Code Skill-tool manifests (project then user-global `.agents/skills`/`.claude/skills`/`.codex/skills`) and ranks them against a task via deterministic token overlap; `recommend_installed_skills` (top-3, feeds `ui_skill_router`/`integration_router`/`hallmark_bridge`) vs `shortlist_installed_skills` (wider, no-LLM fallback used only when `skill_council`'s LLM triage fails outright). `skill_council`'s real auto-discovery path (in integrations.py) is an LLM triage over the whole inventory, chunked + run sequentially (same single SCANNER model per chunk -- concurrent chunks were observed to silently garble output) and round-robin interleaved across chunks (a single pass over 60-80 skills was observed to silently attend to only the first ~15); every triage survivor then goes to all 3 judges, chunked the same way, with no further cutoff before scoring (live-verified: 39-candidate run scored 39/39, 37 by all 3 judges).
- tools/lifecycle.py — Static `tool_lifecycle` phase map (`TOOL_PHASE`, built from `LIFECYCLE_PHASES`) and `preflight_trigger`; every registered MCP tool must appear in some phase's `tools` list here.
- tools/workflow.py — Static Matt-skills workflow router and bug repro guard for debug/spec/domain/review/TDD/architecture flows.
- tools/scope_guard.py — Static scope-creep diff classifier for dependency/config/API rename/large-hunk drift.
- tools/office_bridge.py — Optional OfficeCLI bridge for read/validate/dump Office docs with guarded mutation actions.
- tools/runner.py — Direct prompt runner that drives goal, agent CLI, checks, supervisor, and final gate.
- tools/ops.py — Harness ops tools for doctor, install manifest, adapter parity, MCP inventory, context budget, ledger, profiles, and patch safety.
- tools/prod.py — Production readiness gate that aggregates final checks into a hard deploy verdict.
- tools/gap_tools.py — Static-first production gap tools with 9Router enrichment in max mode.
- tools/knowledge.py — Append-only Knowledge Fabric, stable record IDs, and rebuildable index.
- tools/context_fabric.py / routing.py — Explainable three-layer context, lossless compaction, and deterministic abstaining routing.
- tools/evals.py / approvals.py / coverage.py — Local reliability, approval-drift, skill golden/negative evaluations, and evidence ledgers.
- tools/skills_registry.py / decisions.py / worktrees.py / control_plane.py — Skill lock/update governance, shadow decisions, approval-gated experiments, and local status.
- tools/task_packets.py / evidence_graph.py / change_packs.py — Portable task/provenance receipts, explainable evidence paths, and non-deploying production change packs.
- tools/second_brain.py — Local personal Obsidian vault status plus preview/confirmation-gated inbox saves.
- install.ps1 — Windows installer: dependencies, MCP registration, global Claude config, smoke test.
- install-codex-plugin.ps1 — One-command Codex plugin + MCP setup from this repository checkout.
- CODEX_PLUGIN.md — Public Windows install and update steps for the LazyAgent Codex plugin.
- .agents/plugins/marketplace.json — Repo marketplace exposing `lazyagent` for Codex.
- plugins/lazyagent/ — Portable and Codex-compatible LazyAgent plugin metadata and skill.
- merge_settings.py — Global Claude/Gemini/Codex instruction merge with RULES_VERSION stamp.
- smoke_test.py — Offline smoke checks for MCP registry and support tools.
- llmwiki_tool.py — Local/global llmwiki ingest, query, and lint.
- auto_watch.py — File watcher that triggers Auto-Pilot outside model calls.
- server.py — FastAPI backend with SSE task runner and local dashboard routes.
- jarvis.html — Jarvis-style local control dashboard with explicit Harness handoff.
- scripts/start-jarvis.ps1 — Idempotent loopback Jarvis server launcher; used by user logon task.
- test_jarvis.py — Status redaction and manual-approval boundary test.

## Architecture
Claude/Codex/Gemini MCP client -> mcp_server.py -> tools/* + agents.py -> 9Router Proxy / static analyzers.
Goal flow: prompt -> goal_runner or goal_autopilot(init) -> .harness_goal_state.json -> agent/check/supervisor loop.
Jarvis flow: /jarvis -> local status summary -> browser-local draft -> explicit existing task runner handoff.
Prod flow: release/prod prompt -> prod_readiness_gate -> final auto/security/review/release/provenance checks -> hard verdict.
Knowledge flow: post-edit checks -> task/provenance receipt + local JSONL records -> rebuildable indexes/graphs -> explainable search/timeline/detail context bundles.

## Constraints / Gotchas
- `.env` contains secrets and must not be committed.
- MCP is registered with `--scope user`; `WORKSPACE_ROOT=` should usually stay empty so runtime project detection works.
- Some clients lazy-load MCP tools, so a tool may not appear until capability discovery/search.
- `.harness_goal_state.json` is local runtime state for one active workspace goal.
- Restart MCP clients after adding tools; cached sessions will not see new schemas.
- MCP server lazy-merges global rules on `list_tools`/first tool call, but existing client sessions may still need restart.
- Gap tools keep `mode=safe` offline for smoke, but `mode=max` uses 9Router enrichment by default.
- JSONL is the source of truth for new local knowledge/governance ledgers; SQLite is rebuildable.
- Worktree creation, writes, deploys, deletes, merges, and global config changes require explicit approval.
- Router recommendations are static and may abstain; they never invoke LLMs or bypass a tool's individual safety gate.

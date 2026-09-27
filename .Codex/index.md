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
- tools/integrations.py — Static Hallmark/Spec Kit/UI Skills router plus guarded `hallmark_bridge`, `speckit_bridge`, and `ui_skill_router` tools.
- tools/workflow.py — Static Matt-skills workflow router and bug repro guard for debug/spec/domain/review/TDD/architecture flows.
- tools/scope_guard.py — Static scope-creep diff classifier for dependency/config/API rename/large-hunk drift.
- tools/office_bridge.py — Optional OfficeCLI bridge for read/validate/dump Office docs with guarded mutation actions.
- tools/runner.py — Direct prompt runner that drives goal, agent CLI, checks, supervisor, and final gate.
- tools/ops.py — Harness ops tools for doctor, install manifest, adapter parity, MCP inventory, context budget, ledger, profiles, and patch safety.
- tools/prod.py — Production readiness gate that aggregates final checks into a hard deploy verdict.
- tools/gap_tools.py — Static-first production gap tools with 9Router enrichment in max mode.
- tools/knowledge.py — Append-only Knowledge Fabric, stable record IDs, and rebuildable index.
- tools/context_fabric.py — Explainable static-first context bundle selection.
- tools/evals.py / approvals.py / coverage.py — Local reliability, approval-drift, and evidence ledgers.
- tools/skills_registry.py / decisions.py / worktrees.py / control_plane.py — Governance, shadow decisions, opt-in fan-out, and local status.
- install.ps1 — Windows installer: dependencies, MCP registration, global Claude config, smoke test.
- merge_settings.py — Global Claude/Gemini/Codex instruction merge with RULES_VERSION stamp.
- smoke_test.py — Offline smoke checks for MCP registry and support tools.
- llmwiki_tool.py — Local/global llmwiki ingest, query, and lint.
- auto_watch.py — File watcher that triggers Auto-Pilot outside model calls.

## Architecture
Claude/Codex/Gemini MCP client -> mcp_server.py -> tools/* + agents.py -> 9Router Proxy / static analyzers.
Goal flow: prompt -> goal_runner or goal_autopilot(init) -> .harness_goal_state.json -> agent/check/supervisor loop.
Prod flow: release/prod prompt -> prod_readiness_gate -> final auto/security/review/release/provenance checks -> hard verdict.
Knowledge flow: post-edit checks -> local JSONL records -> rebuildable SQLite index -> explainable context bundles.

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

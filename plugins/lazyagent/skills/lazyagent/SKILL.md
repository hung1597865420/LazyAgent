---
name: lazyagent
description: Use installed LazyAgent MCP workflows from Codex without duplicating the harness server or changing runtime profile.
---

# LazyAgent for Codex

Use for harness setup, profile-aware checks, code review, context lookup, lessons, and goal workflows.

## Runtime rule

Before a harness call, read the global runtime profile with `policy_profile` or `%USERPROFILE%\.agent-harness\harness.features.json`. The profile is authoritative. Never change it unless the user asks in the current prompt.

## Workflow

1. For a feature, call `workflow_router` before code. For a broad codebase question, call `ask_codebase` before reading many files.
2. After a meaningful edit batch, call `auto_trigger` with `mode="safe"` unless the active profile or current user request explicitly allows `max`.
3. Before completion, run one final `auto_trigger` or one `panel_review` for the whole batch.
4. Use `goal_runner` only when the user asks the harness to drive a multi-step task end to end.

## Setup and recovery

This plugin is a Codex surface for the existing LazyAgent MCP server. It does not bundle or fork `mcp_server.py`.

If `mcp__agent_harness__*` tools are missing, only when the user asks for setup, run from the harness repository:

```powershell
python merge_settings.py
```

Then restart Codex. Do not create a second MCP server entry, copy tool schemas into agent rules, or enable watchers by default.

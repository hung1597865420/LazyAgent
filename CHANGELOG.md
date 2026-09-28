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

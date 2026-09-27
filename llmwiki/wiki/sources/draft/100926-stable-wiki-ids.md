---
type: draft
title: Stable wiki document IDs and manifest retrieval
status: proposed
timestamp: 2026-09-10
---

# Stable Wiki Document IDs And Manifest Retrieval

**Type:** draft
**Status:** proposed
**Tags:** llmwiki, stable-id, search, lesson-memory
**Proposed:** 2026-09-10

## What

Finish durable `oc://doc/<stable_id>` references for wiki and lesson entries, expose a manifest-first context path, and keep retrieval usable when an index does not exist.

## Affected Code And Risk

| Area | Current state | Risk |
|---|---|---|
| `llmwiki_tool.py` | Has path/content-hash IDs, manifest, markdown chunks, and keyword aggregation; URI is `lazyagent://wiki/...`. | Existing stable links must remain resolvable or migrate cleanly. |
| `tools/swarm.py` | Builds local direct-search context before erroring without `files` or `index_md`. | Manifest fallback must stay bounded and preserve file:line evidence. |
| `tools/core.py` | Persists local/global lesson JSONL and injects lesson context. | Added metadata must not change dedupe, redaction, or promotion rules. |
| `mcp_server.py`, `tools/wiki.py`, `support_tools.py`, `tools/__init__.py` | Expose wiki APIs. | Schema/docs must match implementation. |
| `smoke_test.py` | Covers current wiki manifest/search behavior. | Must prove rename resolve, fallback shape, Unicode chunking, aggregation, and lesson metadata. |

Existing behavior at risk: old `lazyagent://wiki/...` references, manifest write safety, ask_codebase request latency, and stable lesson deduplication.

## Alternatives

1. Keep `lazyagent://wiki/...` only. Smallest diff, but does not meet requested shared document URI contract.
2. Assign IDs from path only. No registry, but IDs break on moves.
3. Use persisted IDs plus content-hash move recovery. Chosen: preserves IDs across rename/move when content remains unchanged; ordinary edits retain ID through current path registry.

## Plan

- [ ] Define `oc://doc/<stable_id>` as canonical URI and accept legacy wiki URIs in resolver.
- [ ] Extend wiki and lesson records with stable IDs plus required manifest metadata; use manifest in ask_codebase local fallback.
- [ ] Return structured index-missing fallback and run bounded local/manifest search instead of crashing or returning empty context.
- [ ] Keep heading-aware Unicode-safe chunks near 1500 characters with 200-character overlap; rank content, document, and folder aggregates.
- [ ] Add `doc_type`, `entry_id`, `entry_date`, and `idea_box` metadata for lesson/idea records; add smoke checks and docs.

## Agent Task Assignment

| Task | Agent (CLI) | Lý do chọn | Status |
|---|---|---|---|
| URI contract and resolver compatibility | Codex CLI | Shared Python API and migration boundary. | pending |
| Manifest and ask_codebase fallback | Codex CLI | Requires exact local retrieval and evidence behavior. | pending |
| Chunk/search and metadata | Codex CLI | Same module contracts; one batch avoids schema drift. | pending |
| Smoke checks and docs | Codex CLI | Tests must match exposed MCP schemas. | pending |

**Sequence diagram:** [100926-stable-wiki-ids-seq.html](../../../html/100926-stable-wiki-ids-seq.html)

## Success Criteria

- Wiki and lesson records expose `oc://doc/<stable_id>`; resolver maps ID to current path after rename/move.
- Manifest items contain `rel_path`, `abs_path`, `description`, `stable_id`, and `updated_at`.
- Missing vector/index path returns machine-readable fallback and ask_codebase searches manifest/local files within a fixed bound.
- Markdown chunks retain heading path and Unicode text, target 1500 characters with 200-character overlap.
- Search supports `content`, `doc`, and `folder` aggregation without unstable ordering.
- Lesson/idea records retain independent metadata without weakening sanitization, dedupe, or promotion.

## Files

| File | Action |
|---|---|
| `llmwiki_tool.py` | modify |
| `tools/swarm.py` | modify |
| `tools/core.py` | modify |
| `tools/wiki.py` | modify if exports change |
| `mcp_server.py` | modify if schema/docs change |
| `support_tools.py` | modify if compatibility exports change |
| `tools/__init__.py` | modify if package exports change |
| `smoke_test.py` | modify |
| `README.md` | modify |

## Origin

- **Draft:** `wiki/sources/draft/100926-stable-wiki-ids.md`
- **Sequence diagram:** `wiki/html/100926-stable-wiki-ids-seq.html`

# 270926-stable-ingest-safety

**Type:** draft
**Status:** proposed
**Tags:** safe-change, stable-id, llmwiki, lesson-resolver, security
**Proposed:** 2026-09-27

## What

Harden llmwiki raw-file handling and make the lesson stable-ID index refresh when JSONL content changes without a size change.

## Output

- Raw seed and ingest paths reject symlinks and files resolving outside their managed directory.
- Stale `.processing` claims older than five minutes return to the raw queue without overwriting a newer raw file.
- Bootstrap uses the manifest lock to prevent concurrent seed runs from duplicating raw documents.
- Lesson index tracks JSONL size and nanosecond mtime; a stale offset falls back to a JSONL scan instead of returning a false miss.
- Smoke coverage protects symlink rejection, stale claim recovery, and same-size JSONL replacement.
- Claude hook output suppression is disabled only for the profile context and post-edit profile reminder hooks.
- Managed bootstrap now fails with a structured error if its workspace path cannot be validated; it does not crash on a missing or inaccessible parent.
- Nested `raw/processed` and `raw/failed` destinations validate every directory component before creating it, so a symlinked subfolder cannot redirect archived documents.
- Ingest rejects prompt-control text, unsafe Windows filenames, duplicate generated filenames, and malformed agent output into `raw/failed`; it preserves existing processed/failed artifacts with a unique suffix.
- Local/global search and lint retain scope boundaries, support Unicode query tokens, cap oversized queries, and return structured input errors.

## Files

| File | Action |
|------|--------|
| `llmwiki_tool.py` | modified |
| `tools/core.py` | modified |
| `smoke_test.py` | modified |
| `~/.claude/settings.json` | modified outside repository |

## Notes

- Invoked via: `/source-command-review`, then impact-check and safe-change workflow.
- Full smoke passes all feature tests before the final bootstrap/archive hardening; the final delta is covered by compile and focused guard checks.

## Origin

- **Draft:** `wiki/sources/draft/270926-stable-ingest-safety.md`
- **Commit:** _(filled by verify-before-commit)_
- **Date promoted:** _(filled by verify-before-commit)_

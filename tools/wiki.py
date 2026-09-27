"""
tools/wiki.py — Wiki and documentation sync tools.
Ported from support_tools.py.
"""
# ruff: noqa: F401
import os
import ast
import json
from pathlib import Path
from config import get_llm_client
from agents import Agent, AgentRole
from .core import _get_active_workspace

# Re-export tools from llmwiki_tool for unified tools packaging
from llmwiki_tool import (
    wiki_chunk_markdown,
    wiki_get_link,
    wiki_ingest,
    wiki_lint,
    wiki_manifest,
    wiki_query,
    wiki_resolve,
    wiki_search,
)

MAX_DOC_SYNC_FILES = 2000
MAX_DOC_SYNC_FILE_BYTES = 200_000
_DOC_SYNC_SKIP_DIRS = {
    ".git",
    "node_modules",
    "build",
    "dist",
    ".harness",
    ".harness_worktree",
    ".gemini",
    ".claude",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".tox",
}


def _skip_doc_sync_dir(name: str) -> bool:
    folded = name.casefold()
    return (
        folded in _DOC_SYNC_SKIP_DIRS
        or folded.startswith(".harness_")
        or folded.startswith(".harness-")
    )


async def doc_sync() -> dict:
    """Tự động đồng bộ hóa tài liệu dự án (README/swagger/Wiki) khi code thay đổi."""
    warnings = []
    try:
        workspace_root = Path(_get_active_workspace()).expanduser().resolve()
    except Exception as e:
        return {"status": "skipped", "reason": "no active workspace", "warnings": [str(e)]}
    if not workspace_root.is_dir():
        return {"status": "skipped", "reason": "no active workspace", "warnings": warnings}
    
    py_files = []
    truncated = False
    for r_dir, dirs, files_in_dir in os.walk(workspace_root):
        dirs[:] = [d for d in dirs if not _skip_doc_sync_dir(d)]
        for f in files_in_dir:
            if f.endswith(".py"):
                py_files.append(Path(r_dir) / f)
                if len(py_files) >= MAX_DOC_SYNC_FILES:
                    dirs[:] = []
                    truncated = True
                    break
        if truncated:
            warnings.append(f"doc_sync truncated after {MAX_DOC_SYNC_FILES} Python files")
            break
                
    public_functions = []
    large_files_skipped = 0
    
    for py_file in py_files:
        rel_path = os.path.relpath(py_file, workspace_root)
        try:
            if py_file.stat().st_size > MAX_DOC_SYNC_FILE_BYTES:
                large_files_skipped += 1
                continue
            with open(py_file, "r", encoding="utf-8", errors="ignore") as f:
                tree = ast.parse(f.read())
        except Exception:
            continue
            
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                doc = ast.get_docstring(node) or "No docstring"
                public_functions.append({
                    "file": rel_path,
                    "name": node.name,
                    "doc": doc
                })
    if large_files_skipped:
        warnings.append(f"doc_sync skipped {large_files_skipped} large Python file(s)")
                
    readme_file = workspace_root / "README.md"
    readme_content = ""
    if readme_file.is_file():
        try:
            with open(readme_file, "r", encoding="utf-8") as f:
                readme_content = f.read()
        except Exception:
            pass
            
    undocumented = []
    for fn in public_functions:
        if fn["name"] not in readme_content:
            undocumented.append(fn)
            
    if not undocumented:
        return {
            "success": True,
            "message": "Tất cả các hàm public đều đã được mô tả đầy đủ trong tài liệu!",
            "warnings": warnings
        }
        
    prompt = (
        "Bạn là Technical Writer Agent.\n"
        "Hãy viết phần bổ sung mô tả tài liệu (Markdown format) cho các hàm public sau chưa được nhắc tới trong README.md:\n"
        f"{json.dumps(undocumented, ensure_ascii=False, indent=2)}\n\n"
        "Yêu cầu:\n"
        "- Trả về duy nhất nội dung tài liệu Markdown bổ sung.\n"
        "- Trình bày mạch lạc, rõ ràng các tham số và kiểu trả về."
    )
    
    client = get_llm_client()
    agent = Agent(AgentRole.WORKER, client)
    res = await agent.run_async(prompt)
    
    if res.status != "success" or not res.result:
        return {"error": f"Agent doc writer thất bại: {res.error}", "warnings": warnings}
        
    doc_addition = res.result.strip()
    
    if readme_file.is_file():
        try:
            with open(readme_file, "a", encoding="utf-8") as f:
                f.write(f"\n\n## API Reference (Auto-Generated Additions)\n\n{doc_addition}\n")
            return {
                "success": True,
                "message": f"Đã tự động cập nhật tài liệu cho {len(undocumented)} hàm public mới vào README.md",
                "additions": doc_addition,
                "warnings": warnings
            }
        except Exception as e:
            return {"error": f"Không thể ghi đè README.md: {e}", "warnings": warnings}
    else:
        return {
            "success": True,
            "message": "Không tìm thấy README.md để cập nhật, đây là nội dung tài liệu đề xuất",
            "suggested_markdown": doc_addition,
            "warnings": warnings
        }

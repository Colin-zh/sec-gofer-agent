"""编辑文件工具：edit(path, old_text, new_text)。"""

from __future__ import annotations

from pathlib import Path

from sec.tools.tool import tool


@tool(read_only=False, destructive=True, idempotent=False, open_world=False)
def edit(path: str, old_text: str, new_text: str) -> str:
    """把文件中的 old_text 精确替换为 new_text（old_text 必须唯一出现）。"""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    count = text.count(old_text)
    if count == 0:
        raise ValueError(f"old_text not found in {path!r}")
    if count > 1:
        raise ValueError(f"old_text is not unique ({count} occurrences) in {path!r}")
    p.write_text(text.replace(old_text, new_text), encoding="utf-8")
    return f"edited {path}"

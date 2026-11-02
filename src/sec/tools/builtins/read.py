"""读文件工具：read(path, offset, limit)。"""

from __future__ import annotations

from sec.tools.tool import tool


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def read(path: str, offset: int = 1, limit: int = 2000) -> str:
    """读文件内容。offset 为起始行号（1-indexed），limit 为最大行数。"""
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    start = offset - 1
    return "".join(lines[start : start + limit])

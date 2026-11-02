"""列目录工具：ls(path, limit)。"""

from __future__ import annotations

import os

from sec.tools.tool import tool


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def ls(path: str = ".", limit: int = 500) -> str:
    """列目录条目（按名排序），返回最多 limit 条。"""
    entries = sorted(os.listdir(path))
    return "\n".join(entries[:limit])

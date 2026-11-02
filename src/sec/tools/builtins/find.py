"""查找文件工具：find(pattern, path, limit)。"""

from __future__ import annotations

import glob
import os

from sec.tools.tool import tool


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def find(pattern: str, path: str = ".", limit: int = 1000) -> str:
    """按 glob 模式查找文件（如 '*.py'、'**/*.json'），返回最多 limit 条路径。"""
    matches = glob.glob(os.path.join(path, pattern), recursive=True)
    return "\n".join(matches[:limit])

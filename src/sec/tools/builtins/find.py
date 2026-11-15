"""查找文件工具：find(pattern, path, limit)。"""

from __future__ import annotations

import glob
import os
import pathlib

from sec.tools.tool import tool

#: 和 `grep` 同一份跳过清单（依赖/构建/缓存目录里找文件没意义，只会淹没有效结果）
_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
    ".next",
    ".turbo",
    "target",
    "vendor",
}


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def find(pattern: str, path: str = ".", limit: int = 1000) -> str:
    """按 glob 模式查找文件（如 '*.py'、'**/*.json'），返回最多 limit 条路径。"""
    matches = glob.glob(os.path.join(path, pattern), recursive=True)
    # 过滤掉依赖/构建目录里的命中（`**/*.json` 会扫进 `.venv` 的几万个文件）
    matches = [
        m for m in matches if not any(part in _SKIP_DIRS for part in pathlib.PurePath(m).parts)
    ]
    return "\n".join(matches[:limit])

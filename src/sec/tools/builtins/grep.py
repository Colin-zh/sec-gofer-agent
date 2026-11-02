"""内容搜索工具：grep(pattern, ...)。"""

from __future__ import annotations

import fnmatch
import os
import re

from sec.tools.tool import tool


@tool(read_only=True, destructive=False, idempotent=True, open_world=False)
def grep(
    pattern: str,
    path: str = ".",
    include: str = "",
    ignore_case: bool = False,
    literal: bool = False,
    context: int = 0,
    max_matches: int = 100,
) -> str:
    """在 path 下递归搜索 pattern（正则或字面量）。

    include 按 glob 过滤文件名（如 '*.py'）；ignore_case 大小写不敏感；
    literal 按字面量匹配；context 为匹配行前后各显示的行数。
    """
    flags = re.IGNORECASE if ignore_case else 0
    regex = re.compile(re.escape(pattern) if literal else pattern, flags)

    results: list[str] = []
    count = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            if include and not fnmatch.fnmatch(name, include):
                continue
            filepath = os.path.join(root, name)
            try:
                with open(filepath, encoding="utf-8") as f:
                    lines = f.readlines()
            except (OSError, UnicodeDecodeError):
                continue
            for i, line in enumerate(lines):
                if not regex.search(line):
                    continue
                if count >= max_matches:
                    return "\n".join(results)
                start = max(0, i - context)
                end = min(len(lines), i + context + 1)
                results.append(f"{filepath}:{i + 1}:\n" + "".join(lines[start:end]))
                count += 1
    return "\n".join(results)

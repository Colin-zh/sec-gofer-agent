"""写文件工具：write(path, content)。"""

from __future__ import annotations

from pathlib import Path

from sec.tools.tool import tool


@tool(read_only=False, destructive=True, idempotent=True, open_world=False)
def write(path: str, content: str) -> str:
    """写内容到文件，自动创建父目录。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"wrote {len(content)} chars to {path}"

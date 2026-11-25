"""把 messages / 回复 / 思维链渲染成 trace 文本（provider 共用）。

抽出来的原因：openai 与 anthropic 两个 provider 都要把「发给模型的东西」写成
`ModelCallRecord.input` / `.output` / `.reasoning`，之前只有 openai 有一份实现，
anthropic 干脆什么都没报——于是用 anthropic 时轨迹里看不到 IO，轨迹类指标全瞎。
"""

from __future__ import annotations

import typing as t

__all__ = ["io_text"]


def io_text(value: t.Any, limit: int | None = None) -> str:
    """messages / reply / thinking → 可读文本（`limit=None` 时**全量不截断**）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        # Message / content block：取 text 字段，拼成 "[role]\n正文"
        parts: list[str] = []
        for item in value if isinstance(value, (list, tuple)) else [value]:
            role = getattr(item, "role", "")
            content = getattr(item, "content", item)
            chunks: list[str] = []
            for block in content if isinstance(content, (list, tuple)) else [content]:
                text = getattr(block, "text", None)
                if text is None and isinstance(block, str):
                    text = block
                if text:
                    chunks.append(str(text))
                elif getattr(block, "type", "") == "tool_use":
                    chunks.append(f"<tool_use {getattr(block, 'name', '')}>")
            body = "\n".join(chunks)
            parts.append(f"[{role or '?'}]\n{body}" if role else body)
        text = "\n\n".join(parts)
    if limit is None or len(text) <= limit:
        return text
    return f"{text[:limit]}…（共 {len(text)} 字）"

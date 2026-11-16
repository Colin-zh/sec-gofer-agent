"""文本工具：切分（knowledge / episodic）与截断（会话预览 / 工具摘要）。

放在 `utils` 是有意的：`storage` 也要用 `clip_preview`，而 `storage` **不能**
依赖 `session`（`session.session` 反过来 import 了 `storage.session_store`，
会成环）。截断这种纯字符串操作本就该在最底层。
"""

from __future__ import annotations

import re

_SENTENCE_ENDS = "。．.！!？?；;…"

PREVIEW_CHARS = 40
"""会话预览 / 工具参数摘要的默认截断长度。"""


def display_name(name: str, preview: str, *, fallback: str = "新对话") -> str:
    """会话的展示名：显式 `name` > 首条用户消息预览 > 默认名。

    **不用 id 前缀**：UUIDv7 前 8 位是毫秒时间戳，同一秒创建的几个会话会显示成
    一模一样的 `01a1c940`——比没有名字更糟（看起来像 bug）。

    放在 `utils` 而不是 `session`：`storage` 要用它（`SessionSummary.display_name`），
    而 `storage` 不能 import `sec.session.*`（`session/__init__` 又反过来依赖
    `storage.session_store` → 成环）。
    """
    return name or preview or fallback


def clip_preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    """折叠所有空白 + 截断（超长补 `…`）。

    会话列表的预览、工具结果的一行摘要、日志里的参数都走它 ——
    三处各写一遍「`" ".join(text.split())[:N]`」迟早有一处忘了折叠换行。
    """
    collapsed = " ".join(str(text).split())
    return collapsed if len(collapsed) <= limit else f"{collapsed[:limit]}…"


def camel_to_snake(name: str) -> str:
    """将 CamelCase 转为 snake_case。eg: HaiThere -> hai_there"""
    pattern = re.compile(r"(?<!^)(?=[A-Z])")
    return pattern.sub("_", name).lower()


def split_text(text: str, chunk_size: int) -> list[str]:
    """段落 + 句子级切分。

    按 ``\\n\\n`` 切段落，段落内按句尾符号（。．. ！! ？? ；; …）切句子，
    句子聚合到 chunk_size（不碎片化，也不切断句子）；超长单句（无句号的代码/日志）
    按字符硬切兑底。
    """
    if not text:
        return []
    chunks: list[str] = []
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        current = ""
        for sentence in _split_sentences(paragraph):
            if len(sentence) > chunk_size:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.extend(
                    sentence[i : i + chunk_size] for i in range(0, len(sentence), chunk_size)
                )
                continue
            if current and len(current) + len(sentence) > chunk_size:
                chunks.append(current)
                current = sentence
            else:
                current += sentence
        if current:
            chunks.append(current)
    return chunks


def _split_sentences(paragraph: str) -> list[str]:
    """按句尾符号切句子（保留句尾符号）。"""
    sentences: list[str] = []
    start = 0
    for i, ch in enumerate(paragraph):
        if ch in _SENTENCE_ENDS:
            sentences.append(paragraph[start : i + 1])
            start = i + 1
    if start < len(paragraph):
        sentences.append(paragraph[start:])
    return sentences

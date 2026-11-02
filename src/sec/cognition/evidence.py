"""证据引用：统一 memory/knowledge 的证据（source_kind 区分来源）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """统一证据引用（source_kind 区分来源：semantic/episodic/knowledge）。

    原文片段留在来源存储（按权限读取），这里只存引用 + 摘要，不复制全文。
    """

    source_kind: Literal["semantic", "episodic", "knowledge"]
    source_id: str  # 记忆/知识的存储 id
    content: str  # 证据文本（摘要）
    score: float  # 相似度
    source_version: str | None = None  # 知识版本（knowledge 时）
    locator: str | None = None  # 定位（knowledge 时：section/page/offset）

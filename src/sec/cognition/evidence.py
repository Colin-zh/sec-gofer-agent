"""证据引用：统一 memory/knowledge 的证据（source_kind 区分来源）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:  # 解循环：memory 包在初始化时会反向导入本模块（见 memory/api.py）
    from sec.cognition.memory.episodic import EpisodicHit
    from sec.cognition.memory.semantic import MemoryHit

EvidenceStatus = Literal["ok", "empty", "failed"]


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


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """检索聚合出的证据分组。"""

    status: EvidenceStatus  # ok=命中 / empty=没命中 / failed=失败
    knowledge: tuple[EvidenceRef, ...] = ()  # 知识库证据（文档/制度，权威来源）
    semantic_memories: tuple[MemoryHit, ...] = ()  # 语义记忆证据
    episodic_records: tuple[EpisodicHit, ...] = ()  # 情景记录证据
    refs: tuple[EvidenceRef, ...] = ()  # 全部引用（按分数，调试/审计用）

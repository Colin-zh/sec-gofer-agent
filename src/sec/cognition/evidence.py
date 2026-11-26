"""证据引用：统一 memory/knowledge 的证据（source_kind 区分来源）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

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
    source_id: str  # 记忆/知识的**存储 id**（chunk 级，不是文档级）
    content: str  # 证据文本（摘要）
    score: float  # 相似度
    source_version: str | None = None  # 知识版本（knowledge 时）
    locator: str | None = None  # 定位（knowledge 时：section/page/offset）
    source: str = ""
    """**文档级来源**，用于「同一来源的多个 chunk 合并」：
    knowledge → `document_id`；semantic → `scope`；episodic → `session_id`。
    与 `source_id`（chunk 级存储 id）不是一回事。"""


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """检索聚合出的证据分组。"""

    status: EvidenceStatus  # ok=命中 / empty=没命中 / failed=失败
    knowledge: tuple[EvidenceRef, ...] = ()  # 知识库证据（文档/制度，权威来源）
    semantic_memories: tuple[MemoryHit, ...] = ()  # 语义记忆证据
    episodic_records: tuple[EpisodicHit, ...] = ()  # 情景记录证据
    refs: tuple[EvidenceRef, ...] = ()  # 全部引用（按分数，调试/审计用）


DEFAULT_SOURCE_WEIGHTS: dict[str, float] = {
    # 知识库是权威来源（制度 > 个人偏好）；可被 Cognition 的 source_weights 覆盖
    "knowledge": 1.5,
}


def rerank_by_source(hits: list[Any], weights: dict[str, float] | None = None) -> list[Any]:
    """按来源加权重排：`score × weight`，降序。

    `weights` 为空时原样返回（单源场景不做无谓排序）。
    """
    table = DEFAULT_SOURCE_WEIGHTS if weights is None else weights
    if not table:
        return hits
    return sorted(hits, key=lambda h: h.score * table.get(h.source_kind, 1.0), reverse=True)


def entry_from_hit(hit: Any) -> Any:
    """SearchHit → MemoryEntry（semantic 源的元数据反序列化）。"""
    from sec.cognition.memory.semantic import MemoryEntry

    m = hit.metadata
    return MemoryEntry(
        content=hit.content,
        type=m.get("type", "fact"),
        source=m.get("source", "user"),
        event_id=m.get("event_id"),
        confidence=m.get("confidence", "high"),
        subject=m.get("subject"),
        scope=m.get("scope", "default"),
        expires_at=m.get("expires_at"),
        supersedes=tuple(json.loads(m.get("supersedes", "[]"))),
    )


def record_from_hit(hit: Any) -> Any:
    """SearchHit → EpisodicRecord（episodic 源的元数据反序列化）。"""
    from sec.cognition.memory.episodic import EpisodicRecord

    m = hit.metadata
    return EpisodicRecord(
        session_id=m.get("session_id", ""),
        entry_id=m.get("entry_id", ""),
        text=hit.content,
        kind=m.get("kind", "message"),
        source=m.get("source", "user"),
        scope=m.get("scope", "default"),
        chunk_index=m.get("chunk_index", 0),
        expires_at=m.get("expires_at"),
    )


def _document_source(hit: Any) -> str:
    """文档级来源：知识→`document_id`，事实记忆→`scope`，情景→`session_id`。

    用于评测侧「同源 chunk 合并」（deepeval 的 `RetrievedContextData.source`）；
    取不到就返回空串，由调用方决定退化成「每条独立」。
    """
    meta = getattr(hit, "metadata", None) or {}
    if hit.source_kind == "knowledge":
        return str(meta.get("document_id") or "")
    if hit.source_kind == "episodic":
        return f"session:{meta.get('session_id')}" if meta.get("session_id") else ""
    return f"memory:{meta.get('scope')}" if meta.get("scope") else ""


def to_bundle(hits: list[Any]) -> EvidenceBundle:
    """把跨源融合的 SearchHit 转成分组证据（knowledge 单独一组，不混进记忆）。"""
    from sec.cognition.memory.episodic import EpisodicHit
    from sec.cognition.memory.semantic import MemoryHit

    semantic_memories = tuple(
        MemoryHit(id=h.id, entry=entry_from_hit(h), score=h.score)
        for h in hits
        if h.source_kind == "semantic"
    )
    episodic_records = tuple(
        EpisodicHit(id=h.id, record=record_from_hit(h), score=h.score)
        for h in hits
        if h.source_kind == "episodic"
    )
    refs = tuple(
        EvidenceRef(
            source_kind=h.source_kind,
            source_id=h.id,
            content=h.content,
            score=h.score,
            source_version=h.metadata.get("document_version"),
            locator=h.metadata.get("locator"),
            source=_document_source(h),
        )
        for h in hits
    )
    return EvidenceBundle(
        status="ok",
        knowledge=tuple(r for r in refs if r.source_kind == "knowledge"),
        semantic_memories=semantic_memories,
        episodic_records=episodic_records,
        refs=refs,
    )

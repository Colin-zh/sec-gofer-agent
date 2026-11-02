"""记忆检索：并行检索多层 + 聚合为证据。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from sec.cognition.episodic import EpisodicHit, EpisodicStore
from sec.cognition.evidence import EvidenceRef
from sec.cognition.semantic import MemoryHit, SemanticStore

EvidenceStatus = Literal["ok", "empty", "failed"]


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """检索聚合出的证据分组。"""

    status: EvidenceStatus  # ok=命中 / empty=没命中 / failed=失败
    semantic_memories: tuple[MemoryHit, ...] = ()  # 语义记忆证据
    episodic_records: tuple[EpisodicHit, ...] = ()  # 情景记录证据
    refs: tuple[EvidenceRef, ...] = ()  # 统一证据引用（source_kind 区分记忆/知识）


class Retriever:
    """并行检索 semantic + episodic，失败互不影响（单层降级）。"""

    def __init__(self, semantic: SemanticStore, episodic: EpisodicStore) -> None:
        self._semantic = semantic
        self._episodic = episodic

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        *,
        scope: str | None = None,
    ) -> EvidenceBundle:
        semantic_result, episodic_result = await asyncio.gather(
            self._semantic.search(query, top_k=top_k, scope=scope),
            self._episodic.search(query, top_k=top_k, scope=scope),
            return_exceptions=True,
        )
        semantic_memories = () if isinstance(semantic_result, BaseException) else semantic_result
        episodic_records = () if isinstance(episodic_result, BaseException) else episodic_result
        if not semantic_memories and not episodic_records:
            return EvidenceBundle(status="empty")
        refs = _to_refs(semantic_memories, episodic_records)
        return EvidenceBundle(
            status="ok",
            semantic_memories=tuple(semantic_memories),
            episodic_records=tuple(episodic_records),
            refs=refs,
        )


def _to_refs(
    semantic_memories: tuple[MemoryHit, ...],
    episodic_records: tuple[EpisodicHit, ...],
) -> tuple[EvidenceRef, ...]:
    """把分层命中统一成证据引用（source_kind 区分 semantic/episodic）。"""
    refs = [
        EvidenceRef(
            source_kind="semantic",
            source_id=h.id,
            content=h.entry.content,
            score=h.score,
        )
        for h in semantic_memories
    ]
    refs.extend(
        EvidenceRef(
            source_kind="episodic",
            source_id=h.id,
            content=h.record.text,
            score=h.score,
        )
        for h in episodic_records
    )
    return tuple(refs)

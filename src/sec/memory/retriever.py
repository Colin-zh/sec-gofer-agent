"""记忆检索：并行检索多层 + 聚合为证据。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from sec.memory.episodic import EpisodicHit, EpisodicStore
from sec.memory.semantic import MemoryHit, SemanticStore

EvidenceStatus = Literal["ok", "empty", "failed"]


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """检索聚合出的证据分组。"""

    status: EvidenceStatus  # ok=命中 / empty=没命中 / failed=失败
    semantic_memories: tuple[MemoryHit, ...] = ()  # 语义记忆证据
    episodic_records: tuple[EpisodicHit, ...] = ()  # 情景记录证据


class Retriever:
    """并行检索 semantic + episodic，失败互不影响（单层降级）。"""

    def __init__(self, semantic: SemanticStore, episodic: EpisodicStore) -> None:
        self._semantic = semantic
        self._episodic = episodic

    async def retrieve(self, query: str, top_k: int = 5) -> EvidenceBundle:
        semantic_result, episodic_result = await asyncio.gather(
            self._semantic.search(query, top_k=top_k),
            self._episodic.search(query, top_k=top_k),
            return_exceptions=True,
        )
        semantic_memories = () if isinstance(semantic_result, BaseException) else semantic_result
        episodic_records = () if isinstance(episodic_result, BaseException) else episodic_result
        if not semantic_memories and not episodic_records:
            return EvidenceBundle(status="empty")
        return EvidenceBundle(
            status="ok",
            semantic_memories=tuple(semantic_memories),
            episodic_records=tuple(episodic_records),
        )

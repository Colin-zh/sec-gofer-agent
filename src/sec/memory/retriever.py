"""记忆检索：并行检索多层 + 聚合。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from sec.memory.episodic import EpisodicHit, EpisodicStore
from sec.memory.semantic import MemoryHit, SemanticStore

MemoryRetrievalStatus = Literal["ok", "empty", "failed"]


@dataclass(frozen=True, slots=True)
class MemoryRetrievalResult:
    """检索聚合结果。"""

    status: MemoryRetrievalStatus  # ok=命中 / empty=没命中 / failed=失败
    memories: tuple[MemoryHit, ...] = ()
    episodes: tuple[EpisodicHit, ...] = ()


class MemoryRetriever:
    """并行检索 semantic + episodic，失败互不影响（单层降级）。"""

    def __init__(self, semantic: SemanticStore, episodic: EpisodicStore) -> None:
        self._semantic = semantic
        self._episodic = episodic

    async def retrieve(self, query: str, top_k: int = 5) -> MemoryRetrievalResult:
        memories_result, episodes_result = await asyncio.gather(
            self._semantic.search(query, top_k=top_k),
            self._episodic.search(query, top_k=top_k),
            return_exceptions=True,
        )
        memories = () if isinstance(memories_result, BaseException) else memories_result
        episodes = () if isinstance(episodes_result, BaseException) else episodes_result
        if not memories and not episodes:
            return MemoryRetrievalResult(status="empty")
        return MemoryRetrievalResult(
            status="ok", memories=tuple(memories), episodes=tuple(episodes)
        )
